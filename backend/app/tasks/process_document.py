"""文档处理后台流水线（P2 核心）：解析 → 清洗 → 切分 → Embedding → Chroma 入库。

状态机：pending → processing → ready | failed。
防重复设计（幂等）：写入前先按旧 chunks.vector_id 清理 Chroma 旧向量并删除旧 chunk 行，
因此上传触发、失败重跑、reprocess 任意场景重复执行都不会产生重复 Chunk/向量。

并发防护（P5）：进程内文档级互斥锁。状态检查存在竞态窗口（两线程同时读到
ready/pending），仅靠状态机无法完全防重；锁保证同一文档的处理在进程内串行。
已知边界：多进程部署（uvicorn --workers N）时锁不跨进程，需改用 DB 行锁/唯一约束。

会话管理：BackgroundTasks 与请求线程不共享 Session，本模块自建独立 Session。
"""
import logging
import threading

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.infra import vector_store
from app.infra.chunking import new_vector_id, split_text
from app.infra.cleaning import clean_text
from app.infra.embedding import embed_texts
from app.infra.parsers import parse_document
from app.models.chunk import Chunk
from app.models.document import Document
from app.services.document_service import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_PROCESSING,
    STATUS_READY,
)

logger = logging.getLogger(__name__)

# 进程内文档级互斥锁（key=doc_id）。单进程部署下保证同一文档的处理串行。
_doc_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _get_doc_lock(doc_id: int) -> threading.Lock:
    """取（或创建）文档级锁。锁数量与历史文档数同阶，量级可忽略。"""
    with _locks_guard:
        if doc_id not in _doc_locks:
            _doc_locks[doc_id] = threading.Lock()
        return _doc_locks[doc_id]


def _set_status(db: Session, doc: Document, status: str, error_message: str = "") -> None:
    """状态流转辅助：统一入口，便于日志追踪。"""
    doc.status = status
    doc.error_message = error_message
    db.commit()
    logger.info("文档 %s 状态: %s %s", doc.id, status, error_message or "")


def _cleanup_previous_vectors(db: Session, doc: Document) -> None:
    """清理该文档的旧向量与旧 Chunk 行（重处理/防重复的关键步骤）。

    幂等：无旧数据时为空操作。失败向上抛出（宁可 failed 也不留重复数据）。
    """
    old_chunks = db.query(Chunk).filter(Chunk.document_id == doc.id).all()
    if old_chunks:
        vector_ids = [c.vector_id for c in old_chunks]
        vector_store.delete_vectors(doc.kb_id, vector_ids)
        for c in old_chunks:
            db.delete(c)
        db.commit()
        logger.info("文档 %s 已清理旧数据: %d chunks / %d vectors", doc.id, len(old_chunks), len(vector_ids))


def process_document(doc_id: int) -> None:
    """流水线入口（BackgroundTasks 调用）。所有异常就地消化 → status=failed。

    注意：接收 doc_id 而非 ORM 对象，避免跨线程/跨会话传递 detached 实例。
    并发：文档级锁非阻塞获取，获取失败说明同文档正在处理，直接跳过重复触发。
    """
    lock = _get_doc_lock(doc_id)
    if not lock.acquire(blocking=False):
        logger.warning("文档 %s 正在处理中（进程内锁占用），跳过重复触发", doc_id)
        return
    try:
        db = SessionLocal()
        try:
            doc = db.get(Document, doc_id)
            if doc is None:
                logger.error("流水线收到不存在的文档 id=%d（可能已被删除），跳过", doc_id)
                return

            # 幂等防护：只处理 pending（首次）或 failed/ready（显式重跑）；processing 说明已在跑
            if doc.status not in (STATUS_PENDING, STATUS_FAILED, STATUS_READY):
                logger.warning("文档 %s 状态为 %s，跳过重复处理", doc.id, doc.status)
                return

            _set_status(db, doc, STATUS_PROCESSING)

            try:
                _run_pipeline(db, doc)
                _set_status(db, doc, STATUS_READY)
            except Exception as e:  # noqa: BLE001 任一步失败：记录原因，保留现场可重跑
                db.rollback()
                logger.exception("文档 %s 处理失败", doc.id)
                _set_status(db, doc, STATUS_FAILED, error_message=str(e)[:500])
        finally:
            db.close()
    finally:
        lock.release()


def _run_pipeline(db: Session, doc: Document) -> None:
    """实际处理步骤。调用方保证异常捕获与状态回写。"""

    # ① 防重复：先清理旧数据（重跑场景）
    _cleanup_previous_vectors(db, doc)

    # ② 解析：按类型分发，得到页级文本
    pages = parse_document(doc.file_path, doc.file_type)

    # ③ 清洗：规范空白、保留段落结构
    cleaned = [(page_no, clean_text(text)) for page_no, text in pages]
    total_chars = sum(len(t) for _, t in cleaned)
    if total_chars == 0:
        raise ValueError(
            "文档解析后无有效文本内容（可能是扫描件/空文档），无法建立索引"
        )

    # ④⑤ 页拼接 + 递归切分（跨页自然合并，chunk 带页码）
    chunk_datas = split_text(cleaned, settings_chunk_size(), settings_chunk_overlap())
    if not chunk_datas:
        raise ValueError("文本切分结果为空，无法建立索引")
    logger.info("文档 %s 切分完成: %d chunks", doc.id, len(chunk_datas))

    # ⑦ 批量 Embedding（失败抛 RuntimeError → failed）
    vectors = embed_texts([cd.content for cd in chunk_datas])

    # ⑧⑨ Chroma 写入 + chunks 落库（同一事务语义：先向量后 DB 行，失败则抛出进入 failed）
    vector_ids = [new_vector_id() for _ in chunk_datas]
    vector_store.add_vectors(
        kb_id=doc.kb_id,
        ids=vector_ids,
        embeddings=vectors,
        documents=[cd.content for cd in chunk_datas],
        metadatas=[
            {
                "document_id": doc.id,
                "document_name": doc.filename,
                "page_number": cd.page_number if cd.page_number is not None else 0,
                "chunk_index": cd.chunk_index,
            }
            for cd in chunk_datas
        ],
    )
    try:
        for cd, vid in zip(chunk_datas, vector_ids, strict=True):
            db.add(
                Chunk(
                    document_id=doc.id,
                    kb_id=doc.kb_id,
                    chunk_index=cd.chunk_index,
                    content=cd.content,
                    token_count=len(cd.content),  # 粗估：中文字符≈token 数量级
                    page_number=cd.page_number,
                    vector_id=vid,
                )
            )
        doc.chunk_count = len(chunk_datas)
        db.commit()
    except Exception:
        db.rollback()
        # 补偿：DB 落库失败时回滚刚写入的向量，防止「向量有、DB 行无」的不一致
        vector_store.delete_vectors(doc.kb_id, vector_ids)
        raise

    logger.info("文档 %s 入库完成: %d chunks → collection %s", doc.id, len(chunk_datas), vector_store.collection_name(doc.kb_id))


def settings_chunk_size() -> int:
    from app.config import settings
    return settings.CHUNK_SIZE


def settings_chunk_overlap() -> int:
    from app.config import settings
    return settings.CHUNK_OVERLAP


def recover_stale_processing() -> int:
    """启动恢复（约束 4）：服务重启会中断 BackgroundTasks，遗留 processing 必须处理。

    将所有 processing 文档标记为 failed（附明确原因），可通过 reprocess 接口重跑。
    返回恢复的文档数量。
    """
    db = SessionLocal()
    recovered = 0
    try:
        stale = db.query(Document).filter(Document.status == STATUS_PROCESSING).all()
        for doc in stale:
            doc.status = STATUS_FAILED
            doc.error_message = "服务重启导致处理中断，请重新处理"
            recovered += 1
            logger.warning("文档 %s 遗留 processing 状态，已标记 failed", doc.id)
        if stale:
            db.commit()
    finally:
        db.close()
    return recovered
