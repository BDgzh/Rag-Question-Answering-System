"""检索服务（模块 9）。

职责：问题向量化 → Chroma Top-K 检索 → 分数换算 → 来源信息组装。
不负责：LLM 调用（P4）、Prompt 组装。

分数定义（P3 约束，重要）：
- distance：Chroma 原始返回，含义由 collection 的距离空间决定。
- similarity：与 distance 分开定义，只在数学关系成立时换算：
    cosine → similarity = 1 - distance        （精确：cosine distance ≡ 1 − cos sim）
    ip     → similarity = 1 - distance        （Chroma 的 ip distance 定义即 1 − 内积）
    l2     → similarity = 1 / (1 + distance)  （单调有界换算，仅供排序参考，
                                                不是余弦相似度，响应中会明确标注）
    未知   → similarity = None，仅返回原始 distance
"""
import logging
import time

from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import AppException
from app.infra import vector_store
from app.infra.embedding import embed_query
from app.models.chunk import Chunk

logger = logging.getLogger(__name__)

# 各距离空间到 similarity 的换算说明（随响应返回，接口自解释）
_SPACE_NOTES = {
    "cosine": "cosine distance = 1 - cosine_similarity; similarity = 1 - distance, 范围约 [0, 1]",
    "ip": "inner-product distance = 1 - inner_product; similarity = 1 - distance",
    "l2": "欧氏距离; similarity = 1/(1+distance) 为单调有界换算, 仅表示相对接近程度, 不是余弦相似度",
}


def _distance_to_similarity(space: str, distance: float) -> float | None:
    """按实际距离空间换算 similarity。未知空间返回 None（不臆造换算）。"""
    if space == "cosine" or space == "ip":
        return 1.0 - distance
    if space == "l2":
        return 1.0 / (1.0 + distance)
    return None


def search(db: Session, kb_id: int, query: str, top_k: int | None = None) -> dict:
    """Top-K 向量检索主入口。

    返回 dict（SearchResponse 结构）：query/kb_id/top_k/distance_space/
    similarity_note/embedding_model/results[]/took_ms。
    """
    started = time.perf_counter()
    k = top_k if top_k is not None else settings.TOP_K

    # ① 读取 collection 实际距离空间（换算依据，不预设）
    space = vector_store.get_distance_space(kb_id)

    # ② 问题向量化：与文档共用同一模型/维度（约束 3）
    #    P5：转为 AppException 明确分类（502），避免与存储层故障混为 INTERNAL_ERROR
    try:
        query_embedding = embed_query(query)
    except AppException:
        raise
    except Exception as e:  # noqa: BLE001 Embedding API 超时/断网/密钥等
        logger.error("问题向量化失败: kb=%s err=%s", kb_id, e)
        raise AppException(
            "EMBEDDING_FAILED",
            "问题向量化失败，请稍后重试或检查模型 API 配置",
            http_status=502,
        ) from e

    # ③ Chroma Top-K 检索（空 collection / 无结果 → 空列表）
    raw = vector_store.query_vectors(kb_id, query_embedding, k)

    # ④ 组装结果：distance/similarity 分开；chunk_id 通过 vector_id 反查 chunks 表
    vector_ids = raw["ids"][0]
    chunk_map: dict[str, Chunk] = {}
    if vector_ids:
        rows = db.query(Chunk).filter(Chunk.vector_id.in_(vector_ids)).all()
        chunk_map = {r.vector_id: r for r in rows}

    results = []
    for vid, distance, content, meta in zip(
        raw["ids"][0], raw["distances"][0], raw["documents"][0], raw["metadatas"][0], strict=True
    ):
        chunk = chunk_map.get(vid)
        sim = _distance_to_similarity(space, float(distance))
        results.append(
            {
                "vector_id": vid,
                "chunk_id": chunk.id if chunk else None,
                "document_id": meta.get("document_id"),
                "document_name": meta.get("document_name"),
                "page_number": meta.get("page_number"),
                "chunk_index": meta.get("chunk_index"),
                "content": content,
                "distance": round(float(distance), 6),
                "similarity": round(sim, 6) if sim is not None else None,
            }
        )

    took_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info("检索完成: kb=%s query_len=%d top_k=%d hits=%d took=%.1fms", kb_id, len(query), k, len(results), took_ms)
    return {
        "query": query,
        "kb_id": kb_id,
        "top_k": k,
        "distance_space": space,
        "similarity_note": _SPACE_NOTES.get(space),
        "embedding_model": settings.EMBEDDING_MODEL,
        "results": results,
        "took_ms": took_ms,
    }
