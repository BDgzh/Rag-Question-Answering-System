"""问答与会话 API 路由（P4）。

会话归属通过路径强制绑定：/api/kbs/{kb_id}/conversations/...，跨知识库访问一律 404。
"""
import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.database import get_db
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ConversationOut,
    MessageOut,
)
from app.services import conversation_service, kb_service, qa_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kbs", tags=["chat"])


@router.post("/{kb_id}/chat", response_model=ChatResponse)
def chat(kb_id: int, body: ChatRequest, db: Session = Depends(get_db)):
    """RAG 问答：检索 → Prompt 组装 → Qwen 生成 → 持久化。

    - conversation_id 缺省自动新建会话；
    - 检索为空时不调用 LLM，固定回复（绝不编造）；
    - sources 永远来自真实检索结果。
    """
    kb_service.get_kb_or_404(db, kb_id)

    question = body.question.strip()
    if not question:
        raise AppException("EMPTY_QUESTION", "问题内容不能为空", http_status=422)

    result = qa_service.chat(
        db,
        kb_id,
        question,
        conversation_id=body.conversation_id,
        top_k=body.top_k,
    )
    return ChatResponse(**result)


@router.get("/{kb_id}/conversations", response_model=list[ConversationOut])
def list_conversations(kb_id: int, db: Session = Depends(get_db)):
    """指定知识库的会话列表（最近活跃在前）。"""
    kb_service.get_kb_or_404(db, kb_id)
    return [ConversationOut.model_validate(c).model_dump() for c in conversation_service.list_conversations(db, kb_id)]


@router.get("/{kb_id}/conversations/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(kb_id: int, conversation_id: int, db: Session = Depends(get_db)):
    """会话全部消息（按时间正序，含 sources 快照）。跨库访问返回 404。"""
    kb_service.get_kb_or_404(db, kb_id)
    rows = conversation_service.list_messages(db, kb_id, conversation_id)
    return [MessageOut.model_validate(m).model_dump() for m in rows]
