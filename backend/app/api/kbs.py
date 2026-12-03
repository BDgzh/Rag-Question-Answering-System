"""知识库 API 路由（模块 2）。只做校验与调用 Service，不含业务规则。

删除语义：200=完全成功；207=部分成功（外部存储有残留，失败记录已登记，可重试）。
"""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.kb import KBCreate, KBDeleteResult, KBOut, KBUpdate
from app.services import kb_service

router = APIRouter(prefix="/api/kbs", tags=["knowledge-bases"])


def _kb_to_out(kb, document_count: int) -> dict:
    """ORM 对象转响应字典（统一出口，避免路由间重复）。"""
    return {
        "id": kb.id,
        "name": kb.name,
        "description": kb.description,
        "embedding_model": kb.embedding_model,
        "document_count": document_count,
        "created_at": kb.created_at,
        "updated_at": kb.updated_at,
    }


@router.get("", response_model=list[KBOut])
def list_kbs(db: Session = Depends(get_db)):
    return kb_service.list_kbs(db)


@router.post("", response_model=KBOut, status_code=201)
def create_kb(body: KBCreate, db: Session = Depends(get_db)):
    kb = kb_service.create_kb(db, body.name, body.description)
    return _kb_to_out(kb, document_count=0)


@router.get("/{kb_id}", response_model=KBOut)
def get_kb(kb_id: int, db: Session = Depends(get_db)):
    kb = kb_service.get_kb_or_404(db, kb_id)
    return _kb_to_out(kb, kb_service._document_count(db, kb.id))


@router.put("/{kb_id}", response_model=KBOut)
def update_kb(kb_id: int, body: KBUpdate, db: Session = Depends(get_db)):
    kb = kb_service.update_kb(db, kb_id, body.name, body.description)
    return _kb_to_out(kb, kb_service._document_count(db, kb.id))


@router.delete("/{kb_id}", response_model=KBDeleteResult)
def delete_kb(kb_id: int, db: Session = Depends(get_db)):
    ok, failure_ids = kb_service.delete_kb(db, kb_id)
    if ok:
        return JSONResponse(
            status_code=200,
            content=KBDeleteResult(success=True, message="知识库已删除").model_dump(),
        )
    return JSONResponse(
        status_code=207,
        content=KBDeleteResult(
            success=False,
            message="删除未完全完成：部分存储清理失败，已登记失败记录，可通过重试接口恢复",
            failure_ids=failure_ids,
        ).model_dump(),
    )
