"""删除失败记录的响应模型。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DeletionFailureOut(BaseModel):
    # from_attributes：允许直接从 ORM 对象（DeletionFailure）转换
    model_config = ConfigDict(from_attributes=True)

    id: int
    resource_type: str
    resource_id: int
    kb_id: int | None
    target: str
    target_desc: str
    error_message: str
    retry_count: int
    status: str
    created_at: datetime
    updated_at: datetime
