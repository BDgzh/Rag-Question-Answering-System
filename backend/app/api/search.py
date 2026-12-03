"""检索调试 API（P3）：POST /api/kbs/{kb_id}/search。

返回 Chroma 原始 distance 与按实际距离空间换算的 similarity（两者分开定义），
供检索质量调参与 P4 问答使用。
"""
import logging

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.database import get_db
from app.schemas.search import SearchRequest, SearchResponse
from app.services import kb_service, retrieval

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kbs", tags=["search"])


@router.post("/{kb_id}/search", response_model=SearchResponse)
def search(kb_id: int, body: SearchRequest, db: Session = Depends(get_db)):
    """Top-K 向量检索调试接口。

    - query 去除首尾空白后不得为空（422 由 Pydantic 保证，纯空白由下方校验）。
    - top_k 可选（1~50），缺省用服务端 TOP_K 配置。
    - 空知识库返回空 results 而非错误。
    """
    kb_service.get_kb_or_404(db, kb_id)

    query = body.query.strip()
    if not query:
        raise AppException("EMPTY_QUERY", "检索内容不能为空", http_status=422)

    try:
        result = retrieval.search(db, kb_id, query, top_k=body.top_k)
    except AppException:
        raise  # 已分类错误（如 EMBEDDING_FAILED 502）直接透传
    except Exception as e:  # noqa: BLE001 存储层故障（Chroma 不可用等）
        logger.error("检索失败: kb=%s err=%s", kb_id, e)
        raise AppException(
            "RETRIEVAL_FAILED",
            "检索失败，请稍后重试或检查向量库状态",
            http_status=502,
        ) from e
    return SearchResponse(**result)
