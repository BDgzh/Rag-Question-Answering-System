"""文本块表。是关系库与向量库的桥梁：vector_id 对应 Chroma 中的向量 ID。"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    # 冗余 kb_id：便于按知识库统计/批量清理，避免多表 join
    kb_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    # 来源信息：PDF 页码（TXT/DOCX 无页码时为 None）
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Chroma 中对应向量的 ID，删除/对账时的唯一锚点
    vector_id: Mapped[str] = mapped_column(String(64), index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )

    document = relationship("Document", back_populates="chunks")
