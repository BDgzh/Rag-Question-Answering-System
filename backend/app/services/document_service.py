"""文档管理服务（模块 4）。

职责：上传校验与落盘、文档查询、状态字段管理、删除流水线调用。
不负责：解析/切分/Embedding（P2）。

错误约定：业务错误统一抛 AppException（全局处理器转为 {"code","message"}）。
"""
import logging
import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import AppException
from app.models.document import Document
from app.services import cleanup

logger = logging.getLogger(__name__)

# 状态机取值（P1 只到 pending；processing/ready/failed 由 P2 流水线驱动）
STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_READY = "ready"
STATUS_FAILED = "failed"


def validate_upload(kb_id: int, file: UploadFile) -> tuple[str, bytes, str]:
    """上传校验：扩展名白名单、非空、大小上限、魔数。

    返回 (磁盘保存路径, 文件内容, 原始文件名)。校验不通过抛 AppException。
    """
    filename = file.filename or ""
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in settings.allowed_extensions:
        raise AppException(
            "UNSUPPORTED_FILE_TYPE",
            f"不支持的文件格式: .{ext}，允许: {sorted(settings.allowed_extensions)}",
            http_status=400,
        )

    content = file.file.read()
    if len(content) == 0:
        raise AppException("EMPTY_FILE", "文件内容为空", http_status=400)
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if len(content) > max_bytes:
        raise AppException(
            "FILE_TOO_LARGE",
            f"文件超过大小限制 {settings.MAX_UPLOAD_SIZE_MB}MB",
            http_status=413,
        )

    # 轻量魔数校验：提前拦截损坏/伪装文件（完整解析在 P2）
    if ext == "pdf" and not content.startswith(b"%PDF-"):
        raise AppException("INVALID_FILE_CONTENT", "文件不是有效的 PDF", http_status=400)
    if ext == "docx" and not content.startswith(b"PK"):
        raise AppException("INVALID_FILE_CONTENT", "文件不是有效的 DOCX", http_status=400)

    target_dir = settings.uploads_dir / str(kb_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    # 磁盘文件名用 uuid 避免重名/特殊字符/路径穿越问题，原始文件名记录在 DB
    target = target_dir / f"{uuid.uuid4().hex}.{ext}"
    return str(target), content, filename


def upload_document(db: Session, kb_id: int, file: UploadFile) -> Document:
    """上传文档：校验 → 落盘 → 建记录（status=pending，等待 P2 处理）。

    落盘与建库的补偿关系：DB 插入失败时删除已落盘文件，避免孤儿文件。
    """
    target, content, filename = validate_upload(kb_id, file)
    Path(target).write_bytes(content)

    try:
        doc = Document(
            kb_id=kb_id,
            filename=filename or "unnamed",
            file_path=target,
            file_type=Path(target).suffix.lower().lstrip("."),
            file_size=len(content),
            status=STATUS_PENDING,
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
    except Exception as e:
        db.rollback()
        Path(target).unlink(missing_ok=True)  # 补偿：不留下无记录的孤儿文件
        logger.exception("文档记录入库失败，已回滚磁盘文件: %s", e)
        raise AppException("UPLOAD_FAILED", "文档保存失败，请重试", http_status=500)

    logger.info(
        "文档已上传: id=%s kb=%s file=%s (%d bytes)",
        doc.id, kb_id, doc.filename, doc.file_size,
    )
    return doc


def list_documents(db: Session, kb_id: int) -> list[Document]:
    """指定知识库的文档列表（调用方已校验 KB 存在）。"""
    return db.query(Document).filter(Document.kb_id == kb_id).order_by(Document.id).all()


def get_document_or_404(db: Session, kb_id: int, doc_id: int) -> Document:
    """取指定知识库下的文档；跨库或不存在的 id 一律 404（防跨库访问）。"""
    doc = db.get(Document, doc_id)
    if doc is None or doc.kb_id != kb_id:
        raise AppException("DOCUMENT_NOT_FOUND", "文档不存在", http_status=404)
    return doc


def delete_document(db: Session, kb_id: int, doc_id: int) -> tuple[bool, list[int]]:
    """删除文档（走 cleanup 一致性流水线）。

    返回 (是否完全成功, 失败记录 id 列表)。失败时文档记录保留，可重试。
    """
    doc = get_document_or_404(db, kb_id, doc_id)
    ok = cleanup.delete_document(db, doc)

    failure_ids = []
    if not ok:
        from app.services.kb_service import _pending_failure_ids

        failure_ids = _pending_failure_ids(db, kb_id=kb_id, document_id=doc_id)
        logger.warning("文档 %s 删除未完全成功，失败记录: %s", doc_id, failure_ids)
    return ok, failure_ids
