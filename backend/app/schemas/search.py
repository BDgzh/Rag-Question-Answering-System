"""检索接口的请求/响应模型。"""
from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    """POST /api/kbs/{kb_id}/search 请求体。"""

    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="用户问题（去除首尾空白后不得为空）",
    )
    top_k: int | None = Field(
        default=None,
        ge=1,
        le=50,
        description="返回的最大结果数，缺省使用服务端配置 TOP_K",
    )


class SearchHit(BaseModel):
    """单条检索结果：来源信息完整，distance 与 similarity 分开定义。"""

    vector_id: str
    chunk_id: int | None
    document_id: int | None
    document_name: str | None
    page_number: int | None
    chunk_index: int | None
    content: str
    distance: float
    similarity: float | None


class SearchResponse(BaseModel):
    """检索响应。distance_space 与 similarity_note 解释分数含义。"""

    query: str
    kb_id: int
    top_k: int
    distance_space: str
    similarity_note: str | None
    embedding_model: str
    results: list[SearchHit]
    took_ms: float
