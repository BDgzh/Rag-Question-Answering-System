"""删除一致性流水线（约束 2 的核心实现）。

设计原则：
1. 删除顺序：外部存储（Chroma） → 磁盘文件 → SQLite。先删 DB 会丢失定位残留
   所需的标识（file_path / collection 名 / vector_id），因此 DB 永远最后删。
2. 先快照：删除前读取全部资源标识；失败时凭快照写 deletion_failures（pending），
   保证"数据库已删但残留无记录"的情况不可能出现。
3. 幂等：所有清理操作对"资源不存在"返回成功。因此重试 = 用同一快照重跑流水线，
   安全无副作用。
4. 外部清理失败 → 中止（DB 记录保留、可重试）；全部成功 → 删 DB 记录。
"""
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.chunk import Chunk
from app.models.deletion_failure import DeletionFailure
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase

logger = logging.getLogger(__name__)


def _record_failure(
    db: Session,
    resource_type: str,
    resource_id: int,
    kb_id: int | None,
    target: str,
    target_desc: str,
    error: Exception,
) -> DeletionFailure:
    """登记一条 pending 删除失败记录（幂等来源：同资源同阶段不产生多条活跃记录）。"""
    existing = (
        db.query(DeletionFailure)
        .filter(
            DeletionFailure.resource_type == resource_type,
            DeletionFailure.resource_id == resource_id,
            DeletionFailure.target == target,
            DeletionFailure.status == "pending",
        )
        .first()
    )
    if existing:
        existing.retry_count += 1
        existing.error_message = str(error)[:2000]
        failure = existing
    else:
        failure = DeletionFailure(
            resource_type=resource_type,
            resource_id=resource_id,
            kb_id=kb_id,
            target=target,
            target_desc=target_desc,
            error_message=str(error)[:2000],
            retry_count=0,
            status="pending",
        )
        db.add(failure)
    db.commit()
    logger.error(
        "删除失败已登记: %s#%s target=%s retry=%s err=%s",
        resource_type, resource_id, target, failure.retry_count, error,
    )
    return failure


def _mark_resolved(db: Session, resource_type: str, resource_id: int) -> None:
    """资源清理完成后，将其全部 pending 失败记录标记为 resolved（审计保留）。"""
    db.query(DeletionFailure).filter(
        DeletionFailure.resource_type == resource_type,
        DeletionFailure.resource_id == resource_id,
        DeletionFailure.status == "pending",
    ).update({"status": "resolved"})
    db.commit()


def _cleanup_document_stores(
    db: Session, doc: Document, kb_id: int
) -> None:
    """清理单个文档的外部资源（Chroma 向量 + 磁盘文件）。失败抛出异常。"""
    # 阶段 1：Chroma 向量（P1 阶段尚无向量写入，此处按 vector_id 删除，幂等）
    vector_ids = [c.vector_id for c in db.query(Chunk).filter(Chunk.document_id == doc.id).all()]
    if vector_ids:
        from app.infra import vector_store

        try:
            vector_store.delete_vectors(kb_id, vector_ids)
        except Exception as e:  # noqa: BLE001 统一转删除失败记录
            _record_failure(db, "document", doc.id, kb_id, "chroma", vector_store.collection_name(kb_id), e)
            raise

    # 阶段 2：磁盘文件（missing_ok=True 幂等）
    try:
        path = Path(doc.file_path)
        if path.exists():
            path.unlink()
    except Exception as e:  # noqa: BLE001
        _record_failure(db, "document", doc.id, kb_id, "disk", doc.file_path, e)
        raise


def delete_document(db: Session, doc: Document) -> bool:
    """文档删除流水线。返回 True=完全成功；False=失败（失败已登记，DB 记录保留）。

    调用方：documents API 删除接口、KB 删除流水线。
    """
    kb_id = doc.kb_id
    try:
        _cleanup_document_stores(db, doc, kb_id)
    except Exception:
        db.rollback()
        return False

    # 阶段 3：SQLite（最后删；失败同样登记，重试时前两步幂等空跑）
    try:
        db.delete(doc)
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        _record_failure(db, "document", doc.id, kb_id, "sqlite", f"documents.id={doc.id}", e)
        return False

    _mark_resolved(db, "document", doc.id)
    logger.info("文档删除完成: id=%s kb=%s", doc.id, kb_id)
    return True


def delete_knowledge_base(db: Session, kb: KnowledgeBase) -> bool:
    """知识库删除流水线：逐文档清理 → 删 collection → 删 KB 行。

    返回 True=完全成功；False=失败（失败已登记，KB 记录保留）。
    """
    kb_id = kb.id
    # 先快照：所有文档（含文件路径），避免边删边查导致遗漏
    documents = db.query(Document).filter(Document.kb_id == kb_id).all()

    # 阶段 1：逐文档走文档流水线（幂等）
    for doc in documents:
        if not delete_document(db, doc):
            logger.error("KB 删除中止: 文档 %s 清理失败，KB 记录保留", doc.id)
            return False

    # 阶段 2：删 Chroma collection（幂等：不存在视为成功）
    try:
        from app.infra.vector_store import collection_name, delete_collection

        delete_collection(kb_id)
    except Exception as e:  # noqa: BLE001
        _record_failure(db, "kb", kb_id, kb_id, "chroma", collection_name(kb_id), e)
        return False

    # 阶段 3：删 KB 行（级联清空 documents/conversations，此时其外部资源已清理）
    try:
        db.delete(kb)
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        _record_failure(db, "kb", kb_id, kb_id, "sqlite", f"knowledge_bases.id={kb_id}", e)
        return False

    _mark_resolved(db, "kb", kb_id)
    logger.info("知识库删除完成: id=%s", kb_id)
    return True


def retry_deletion(db: Session, failure: DeletionFailure) -> bool:
    """按失败记录重跑删除流水线（幂等，安全重试的入口）。

    根据资源类型重新加载资源并执行完整流水线；资源行可能已不存在
    （例如 DB 已删但外部残留——理论上本设计不会出现，防御性处理：
    仅清理外部层）。
    """
    failure.retry_count += 1

    if failure.resource_type == "document":
        doc = db.get(Document, failure.resource_id)
        if doc is None:
            # DB 行已不在：按失败阶段（target）分发，只清理对应存储层残留
            try:
                if failure.target == "disk":
                    Path(failure.target_desc).unlink(missing_ok=True)
                elif failure.target == "chroma":
                    # 防御分支：本流水线保证 DB 最后删除，正常不会出现
                    # "chroma 残留 + DB 已删"。保持 pending 交由人工处理，
                    # 绝不无条件标记 resolved 掩盖残留。
                    logger.error(
                        "异常状态: 文档 %s DB 行不存在但 chroma 清理仍失败，保持 pending",
                        failure.resource_id,
                    )
                    db.commit()
                    return False
                _mark_resolved(db, "document", failure.resource_id)
                return True
            except Exception:  # noqa: BLE001
                db.commit()
                return False
        return delete_document(db, doc)

    # kb 类型
    kb = db.get(KnowledgeBase, failure.resource_id)
    if kb is None:
        # DB 行已不在：按失败阶段分发，只清理 chroma 残留（幂等）
        try:
            if failure.target == "chroma":
                from app.infra.vector_store import delete_collection

                delete_collection(failure.resource_id)
            # target=sqlite 且 KB 行已不存在：无需处理
            _mark_resolved(db, "kb", failure.resource_id)
            return True
        except Exception:  # noqa: BLE001
            db.commit()
            return False
    return delete_knowledge_base(db, kb)
