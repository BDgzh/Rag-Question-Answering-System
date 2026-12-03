"""对话管理服务（模块 12）：会话/消息持久化、历史窗口裁剪、归属校验。

不负责：检索、Prompt 组装、LLM 调用（在 qa_service 编排）。
安全约定：会话绑定 kb_id，跨知识库访问一律按"不存在"处理（404，防资源枚举）。
"""
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import AppException
from app.models.conversation import Conversation
from app.models.message import Message


def get_conversation_or_404(db: Session, kb_id: int, conversation_id: int) -> Conversation:
    """取会话并校验归属：id 不存在或不属于该知识库 → 404（防跨库访问）。"""
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.kb_id != kb_id:
        raise AppException("CONVERSATION_NOT_FOUND", "会话不存在", http_status=404)
    return conv


def create_conversation(db: Session, kb_id: int, title: str) -> Conversation:
    """新建会话（标题默认取问题前 20 字）。"""
    conv = Conversation(kb_id=kb_id, title=(title or "新对话")[:20])
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def list_conversations(db: Session, kb_id: int) -> list[Conversation]:
    """指定知识库的会话列表（按更新时间倒序，最近活跃在前）。"""
    return (
        db.query(Conversation)
        .filter(Conversation.kb_id == kb_id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )


def add_message(db: Session, conversation_id: int, role: str, content: str, sources: list | None = None) -> Message:
    """追加消息（role: user / assistant）。assistant 消息带 sources 快照。"""
    msg = Message(conversation_id=conversation_id, role=role, content=content, sources=sources)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def get_history(db: Session, conversation_id: int, window: int | None = None) -> list[Message]:
    """取会话历史消息，按时间正序，裁剪到最近 window 条（默认 HISTORY_WINDOW）。

    窗口裁剪避免上下文无限增长：只保留最近 N 条，但顺序仍为时间正序。
    """
    limit = window if window is not None else settings.HISTORY_WINDOW
    rows = (
        db.query(Message)
        .filter(Message.conversation_id == conversation_id)
        .order_by(Message.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()  # 时间正序
    return rows


def list_messages(db: Session, kb_id: int, conversation_id: int) -> list[Message]:
    """会话全部消息（按时间正序，含 sources）。调用前先做归属校验。"""
    get_conversation_or_404(db, kb_id, conversation_id)
    return db.query(Message).filter(Message.conversation_id == conversation_id).order_by(Message.id).all()
