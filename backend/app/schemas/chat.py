"""问答与对话相关的请求/响应模型。"""
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.search import SearchHit


class ChatRequest(BaseModel):
    """POST /api/kbs/{kb_id}/chat 请求体。"""

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="用户问题（去除首尾空白后不得为空）",
    )
    conversation_id: int | None = Field(
        default=None,
        description="会话 id；缺省自动新建会话（多轮对话第一步）",
    )
    top_k: int | None = Field(default=None, ge=1, le=50, description="检索条数，缺省用服务端 TOP_K")


class ChatResponse(BaseModel):
    """问答响应。sources 永远来自真实检索结果（与模型输出无关）。"""

    answer: str
    sources: list[SearchHit]
    conversation_id: int
    message_id: int
    evidence_used: bool
    took_ms: float


class ConversationOut(BaseModel):
    """会话摘要。"""

    model_config = {"from_attributes": True}

    id: int
    kb_id: int
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    """消息（assistant 消息含 sources 快照，原文档删除后仍可回放）。"""

    model_config = {"from_attributes": True}

    id: int
    conversation_id: int
    role: str
    content: str
    sources: list[SearchHit] | None
    created_at: datetime
