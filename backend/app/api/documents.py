"""文档 API 路由（模块 2）。

删除语义：200=完全成功；207=部分成功（残留已登记失败记录，可重试）。
P2：上传后通过 BackgroundTasks 触发处理流水线；新增 reprocess 重跑接口。
"""
from fastapi import APIRouter, BackgroundTasks, Depends, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.document import DocumentDeleteResult, DocumentOut
from app.services import document_service, kb_service
from app.tasks.process_document import process_document

router = APIRouter(prefix="/api/kbs/{kb_id}/documents", tags=["documents"])


@router.post("", response_model=DocumentOut, status_code=201)
def upload_document(
    kb_id: int,
    file: UploadFile,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """上传文档：立即返回 pending，处理流水线在后台执行。"""
    kb_service.get_kb_or_404(db, kb_id)  # 归属校验
    doc = document_service.upload_document(db, kb_id, file)
    # 响应返回后后台执行流水线；传 id 而非 ORM 对象（避免跨会话 detached 实例）
    background_tasks.add_task(process_document, doc.id)
    return DocumentOut.model_validate(doc).model_dump()


@router.post("/{doc_id}/reprocess", response_model=DocumentOut)
def reprocess_document(
    kb_id: int,
    doc_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """重新处理文档（failed 恢复、ready 重建索引均可）。

    流水线自带防重复：写入前清理旧向量与旧 Chunk，重跑不会产生重复数据。
    """
    kb_service.get_kb_or_404(db, kb_id)
    doc = document_service.get_document_or_404(db, kb_id, doc_id)
    if doc.status == "processing":
        return JSONResponse(
            status_code=409,
            content={"code": "DOCUMENT_PROCESSING", "message": "文档正在处理中，无需重复触发"},
        )
    doc.status = "pending"
    doc.error_message = ""
    db.commit()
    background_tasks.add_task(process_document, doc.id)
    return DocumentOut.model_validate(doc).model_dump()


@router.get("", response_model=list[DocumentOut])
def list_documents(kb_id: int, db: Session = Depends(get_db)):
    kb_service.get_kb_or_404(db, kb_id)
    docs = document_service.list_documents(db, kb_id)
    return [DocumentOut.model_validate(d).model_dump() for d in docs]


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(kb_id: int, doc_id: int, db: Session = Depends(get_db)):
    kb_service.get_kb_or_404(db, kb_id)
    doc = document_service.get_document_or_404(db, kb_id, doc_id)
    return DocumentOut.model_validate(doc).model_dump()


@router.delete("/{doc_id}", response_model=DocumentDeleteResult)
def delete_document(kb_id: int, doc_id: int, db: Session = Depends(get_db)):
    kb_service.get_kb_or_404(db, kb_id)
    ok, failure_ids = document_service.delete_document(db, kb_id, doc_id)
    if ok:
        return JSONResponse(
            status_code=200,
            content=DocumentDeleteResult(success=True, message="文档已删除").model_dump(),
        )
    return JSONResponse(
        status_code=207,
        content=DocumentDeleteResult(
            success=False,
            message="删除未完全完成：部分存储清理失败，已登记失败记录，可通过重试接口恢复",
            failure_ids=failure_ids,
        ).model_dump(),
    )
