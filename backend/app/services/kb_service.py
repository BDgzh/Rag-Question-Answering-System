"""知识库管理服务（模块 3）。

职责：KB CRUD 业务规则（重名校验、collection 生命周期联动、删除流水线编排）。
不负责：文档处理细节、向量写入。

错误约定：业务错误统一抛 AppException（由全局异常处理器转为 {"code","message"}）。
"""
import logging

from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import AppException
from app.infra import vector_store
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.services import cleanup

logger = logging.getLogger(__name__)


def list_kbs(db: Session) -> list[dict]:
    """知识库列表（含文档数统计）。"""
    kbs = db.query(KnowledgeBase).order_by(KnowledgeBase.id).all()
    return [
        {
            "id": kb.id,
            "name": kb.name,
            "description": kb.description,
            "embedding_model": kb.embedding_model,
            "document_count": _document_count(db, kb.id),
            "created_at": kb.created_at,
            "updated_at": kb.updated_at,
        }
        for kb in kbs
    ]


def _document_count(db: Session, kb_id: int) -> int:
    """统计知识库下的文档数（供列表与详情复用）。"""
    return db.query(Document).filter(Document.kb_id == kb_id).count()


def get_kb_or_404(db: Session, kb_id: int) -> KnowledgeBase:
    """按 id 取知识库，不存在抛 404。所有 kb 子资源接口都经此校验归属。"""
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise AppException("KB_NOT_FOUND", "知识库不存在", http_status=404)
    return kb


def create_kb(db: Session, name: str, description: str) -> KnowledgeBase:
    """创建知识库：重名校验 → 建记录 → 建 Chroma collection。

    约束 3：记录建库时的 embedding_model，保证库内向量模型可追溯。
    """
    if db.query(KnowledgeBase).filter(KnowledgeBase.name == name).first():
        raise AppException("KB_NAME_EXISTS", f"知识库名称已存在: {name}", http_status=409)

    kb = KnowledgeBase(
        name=name,
        description=description,
        embedding_model=settings.EMBEDDING_MODEL,
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)

    # collection 生命周期联动（幂等；失败则回滚 KB 记录保持一致）
    try:
        vector_store.create_collection(kb.id)
    except Exception as e:
        db.delete(kb)
        db.commit()
        logger.exception("创建 collection 失败，知识库创建回滚: %s", e)
        raise AppException("VECTOR_STORE_INIT_FAILED", "向量库初始化失败，知识库未创建", http_status=500)

    logger.info("知识库已创建: id=%s name=%s", kb.id, kb.name)
    return kb


def update_kb(db: Session, kb_id: int, name: str | None, description: str | None) -> KnowledgeBase:
    """修改知识库信息（重名校验排除自身）。collection 名固定为 kb_{id}，不受改名影响。"""
    kb = get_kb_or_404(db, kb_id)

    if name is not None and name != kb.name:
        dup = db.query(KnowledgeBase).filter(KnowledgeBase.name == name).first()
        if dup:
            raise AppException("KB_NAME_EXISTS", f"知识库名称已存在: {name}", http_status=409)
        kb.name = name
    if description is not None:
        kb.description = description
    db.commit()
    db.refresh(kb)
    logger.info("知识库已修改: id=%s", kb_id)
    return kb


def delete_kb(db: Session, kb_id: int) -> tuple[bool, list[int]]:
    """删除知识库（走 cleanup 一致性流水线）。

    返回 (是否完全成功, 失败记录 id 列表)。失败时 KB 与文档记录均保留，可重试。
    """
    kb = get_kb_or_404(db, kb_id)
    ok = cleanup.delete_knowledge_base(db, kb)

    failure_ids = _pending_failure_ids(db, kb_id=kb_id)
    if not ok:
        logger.warning("知识库 %s 删除未完全成功，失败记录: %s", kb_id, failure_ids)
    return ok, failure_ids


def _pending_failure_ids(db: Session, kb_id: int | None = None,
                         document_id: int | None = None) -> list[int]:
    """查询当前作用域内全部 pending 删除失败记录的 id（按 kb 精确过滤）。"""
    from sqlalchemy import or_

    from app.models.deletion_failure import DeletionFailure

    q = db.query(DeletionFailure).filter(DeletionFailure.status == "pending")
    if kb_id is not None:
        # kb 级失败（resource_type=kb）与该 kb 下文档级失败
        q = q.filter(
            or_(
                (DeletionFailure.resource_type == "kb") & (DeletionFailure.resource_id == kb_id),
                (DeletionFailure.resource_type == "document") & (DeletionFailure.kb_id == kb_id),
            )
        )
    if document_id is not None:
        # 文档级失败：resource_type=document 且 resource_id=文档 id
        q = q.filter(
            (DeletionFailure.resource_type == "document")
            & (DeletionFailure.resource_id == document_id)
        )
    return [f.id for f in q.all()]
