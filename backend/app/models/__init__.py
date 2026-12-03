"""ORM 模型注册入口：导入本包即注册全部模型类（relationship 字符串解析与 create_all 依赖）。"""
from app.models.chunk import Chunk
from app.models.conversation import Conversation
from app.models.deletion_failure import DeletionFailure
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.models.message import Message

__all__ = [
    "Chunk",
    "Conversation",
    "DeletionFailure",
    "Document",
    "KnowledgeBase",
    "Message",
]
