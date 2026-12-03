"""向量存储封装（模块 8，P1 范围）。

P1 范围：collection 生命周期（创建/存在检查/删除）、按 vector_id 删除向量。
P2 将扩展：向量写入 add / 相似检索 query。

封装目的：隔离 Chroma 细节，未来替换 Qdrant 时只需改写本模块。
设计约定：
- 每个知识库一个 collection，命名 kb_{kb_id}，实现知识库间数据隔离。
- collection metadata 记录 embedding_model/dim（约束 3：向量与模型绑定的可追溯）。
- 所有删除操作幂等：资源不存在视为成功，保证失败重试安全。
"""
import logging

import chromadb
from chromadb.api import ClientAPI

from app.config import settings

logger = logging.getLogger(__name__)

_client: ClientAPI | None = None


def get_client() -> ClientAPI:
    """懒加载全局 Chroma 持久化客户端（本地磁盘，无需 Docker）。"""
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(path=str(settings.chroma_dir))
        logger.info("Chroma 客户端已初始化: %s", settings.chroma_dir)
    return _client


def collection_name(kb_id: int) -> str:
    """知识库对应的 collection 命名规则：kb_{id}。"""
    return f"kb_{kb_id}"


def create_collection(kb_id: int):
    """创建知识库 collection（已存在时直接返回，幂等）。

    metadata 记录建库时的 Embedding 模型与维度（约束 3）。
    距离空间显式指定 cosine：文本语义检索标准做法，且 distance 与
    cosine similarity 存在精确换算关系 similarity = 1 - distance（P3 检索依赖）。
    """
    col = get_client().get_or_create_collection(
        name=collection_name(kb_id),
        metadata={
            "kb_id": kb_id,
            "embedding_model": settings.EMBEDDING_MODEL,
            "embedding_dim": settings.EMBEDDING_DIM,
        },
        configuration={"hnsw": {"space": "cosine"}},
    )
    logger.info("Chroma collection 就绪: %s (space=cosine)", collection_name(kb_id))
    return col


def get_distance_space(kb_id: int) -> str:
    """读取 collection 实际使用的距离空间（'cosine' | 'l2' | 'ip'）。

    分数换算必须以实际 space 为准（P3 约束：不允许不加区分地 1-distance）。
    collection 不存在返回 'cosine'（新库统一为 cosine）。
    """
    if not collection_exists(kb_id):
        return "cosine"
    col = get_client().get_collection(name=collection_name(kb_id))
    return (col.configuration or {}).get("hnsw", {}).get("space", "cosine")


def collection_exists(kb_id: int) -> bool:
    """检查知识库 collection 是否存在。"""
    name = collection_name(kb_id)
    return name in [c.name for c in get_client().list_collections()]


def delete_collection(kb_id: int) -> None:
    """删除知识库 collection。不存在时视为成功（幂等，支持安全重试）。"""
    name = collection_name(kb_id)
    if not collection_exists(kb_id):
        logger.info("collection %s 不存在，视为已删除", name)
        return
    get_client().delete_collection(name=name)
    logger.info("Chroma collection 已删除: %s", name)


def delete_vectors(kb_id: int, vector_ids: list[str]) -> None:
    """按向量 ID 精确删除（文档级清理）。

    ID 不存在时 Chroma 静默跳过，天然幂等；列表为空直接返回。
    collection 不存在说明向量从未写入，同样视为成功。
    """
    if not vector_ids:
        return
    if not collection_exists(kb_id):
        logger.info("collection %s 不存在，向量视为已删除", collection_name(kb_id))
        return
    get_client().get_collection(name=collection_name(kb_id)).delete(ids=vector_ids)
    logger.info("collection %s 删除 %d 个向量", collection_name(kb_id), len(vector_ids))


def add_vectors(
    kb_id: int,
    ids: list[str],
    embeddings: list[list[float]],
    documents: list[str],
    metadatas: list[dict],
) -> None:
    """向量写入（P2）。document 为 chunk 原文（Chroma 用于检索返回），metadata 至少含
    document_id / page_number / chunk_index。collection 必须已存在（建 KB 时创建）。
    """
    if not ids:
        return
    col = get_client().get_collection(name=collection_name(kb_id))
    col.add(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)
    logger.info("collection %s 写入 %d 个向量", collection_name(kb_id), len(ids))


def query_vectors(kb_id: int, query_embedding: list[float], top_k: int) -> dict:
    """向量检索（P3）：返回 Chroma 原始查询结果（ids/distances/documents/metadatas）。

    - 空 collection 直接返回空结果（避免对空索引执行查询）。
    - 只查当前 kb 的 collection —— 知识库隔离由 collection 边界保证。
    """
    if not collection_exists(kb_id) or count_vectors(kb_id) == 0:
        return {"ids": [[]], "distances": [[]], "documents": [[]], "metadatas": [[]]}
    col = get_client().get_collection(name=collection_name(kb_id))
    result = col.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
        include=["documents", "metadatas", "distances"],
    )
    logger.info("collection %s 检索: top_k=%d 命中=%d", collection_name(kb_id), top_k, len(result["ids"][0]))
    return result


def count_vectors(kb_id: int) -> int:
    """collection 内向量总数（测试与对账用）。collection 不存在返回 0。"""
    if not collection_exists(kb_id):
        return 0
    return get_client().get_collection(name=collection_name(kb_id)).count()


def list_collections() -> list[str]:
    """列出全部 collection 名（测试与对账用）。"""
    return [c.name for c in get_client().list_collections()]
