"""文档相关的 Pydantic 请求/响应模型。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentOut(BaseModel):
    # from_attributes：允许直接从 ORM 对象（Document）转换
    model_config = ConfigDict(from_attributes=True)

    id: int
    kb_id: int
    filename: str
    file_type: str
    file_size: int
    status: str
    chunk_count: int
    error_message: str
    created_at: datetime
    updated_at: datetime


class DocumentDeleteResult(BaseModel):
    success: bool
    message: str
    failure_ids: list[int] = []
