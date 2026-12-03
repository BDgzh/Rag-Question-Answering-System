"""删除失败记录表（约束 2 的核心）。

删除流水线覆盖 SQLite / 磁盘 / Chroma 三个存储层。任一外部清理步骤失败时，
凭删除前快照在此表登记 pending 记录（失败阶段、资源标识、错误原因），
数据库记录保留不动，等待幂等重试；全部清理成功后标记 resolved 留作审计。
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DeletionFailure(Base):
    __tablename__ = "deletion_failures"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 资源类型：kb（整个知识库）/ document（单个文档）
    resource_type: Mapped[str] = mapped_column(String(20), index=True)
    # 失败时目标资源的主键
    resource_id: Mapped[int] = mapped_column(Integer, index=True)
    kb_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="SET NULL"), nullable=True
    )
    # 失败的存储层：chroma / disk / sqlite
    target: Mapped[str] = mapped_column(String(20))
    # 资源标识描述：磁盘文件绝对路径 或 collection 名（快照，DB 删除后仍可定位残留）
    target_desc: Mapped[str] = mapped_column(String(500), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    # pending=待重试；resolved=已通过重试全部清理（保留作审计）
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
