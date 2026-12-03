"""知识库相关的 Pydantic 请求/响应模型（模块 2 契约层）。"""
from datetime import datetime

from pydantic import BaseModel, Field


class KBCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="知识库名称（唯一）")
    description: str = Field(default="", max_length=500)


class KBUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class KBOut(BaseModel):
    id: int
    name: str
    description: str
    embedding_model: str
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class KBDeleteResult(BaseModel):
    """删除结果：成功或失败清单（含失败记录 id，供前端引导重试）。"""
    success: bool
    message: str
    failure_ids: list[int] = []
