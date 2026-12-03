"""Embedding 模块（模块 7）：OpenAI SDK 兼容接口接入 DashScope text-embedding-v4。

约束 3 的落地：文档 Chunk 与用户问题都通过本模块向量化，
使用同一配置（EMBEDDING_MODEL / EMBEDDING_DIM），保证向量空间一致。
未来更换模型时必须重新生成全部已有向量（collection metadata 记录了模型名，可据此对账）。

密钥读取优先级（约束 1）：系统环境变量 DASHSCOPE_API_KEY > 项目 .env > 默认空。
"""
import logging
import time

from openai import OpenAI

from app.config import settings

logger = logging.getLogger(__name__)

# DashScope 兼容接口单次请求的文本条数上限（text-embedding-v4）
MAX_BATCH_SIZE = 10
# API 失败重试次数（指数退避：1s, 2s）
MAX_RETRIES = 2

_client: OpenAI | None = None


def get_client() -> OpenAI:
    """懒加载 OpenAI 兼容客户端（base_url 指向 DashScope）。"""
    global _client
    if _client is None:
        if not settings.api_key_configured:
            raise RuntimeError(
                "DASHSCOPE_API_KEY 未配置，无法调用 Embedding API。"
                "请设置系统环境变量或在 backend/.env 中填写。"
            )
        _client = OpenAI(
            api_key=settings.DASHSCOPE_API_KEY,
            base_url=settings.DASHSCOPE_BASE_URL,
            timeout=60.0,
        )
        logger.info("Embedding 客户端已初始化: model=%s dim=%s", settings.EMBEDDING_MODEL, settings.EMBEDDING_DIM)
    return _client


def embed_batch(texts: list[str]) -> list[list[float]]:
    """单批向量化（≤10 条）。带重试；最终失败抛 RuntimeError（由流水线标记 failed）。"""
    client = get_client()
    last_error: Exception | None = None

    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = client.embeddings.create(
                model=settings.EMBEDDING_MODEL,
                input=texts,
                dimensions=settings.EMBEDDING_DIM,
            )
            # 按 index 排序还原顺序（API 可能乱序返回）
            data = sorted(resp.data, key=lambda d: d.index)
            vectors = [d.embedding for d in data]
            if len(vectors) != len(texts):
                raise RuntimeError(f"Embedding 返回数量不符: 期望 {len(texts)} 实得 {len(vectors)}")
            # 维度校验：与配置一致，防止模型/参数漂移破坏向量空间一致性
            dim = len(vectors[0])
            if dim != settings.EMBEDDING_DIM:
                raise RuntimeError(f"Embedding 维度不符: 期望 {settings.EMBEDDING_DIM} 实得 {dim}")
            return vectors
        except Exception as e:  # noqa: BLE001 统一重试
            last_error = e
            if attempt < MAX_RETRIES:
                wait = 2 ** attempt
                logger.warning("Embedding 调用失败(第 %d 次)，%ds 后重试: %s", attempt + 1, wait, e)
                time.sleep(wait)

    raise RuntimeError(f"Embedding API 调用失败（已重试 {MAX_RETRIES} 次）: {last_error}") from last_error


def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化入口：自动分批（每批 ≤10 条），保持顺序。

    输入 texts 顺序与输出 vectors 顺序一一对应。
    """
    if not texts:
        return []
    vectors: list[list[float]] = []
    for i in range(0, len(texts), MAX_BATCH_SIZE):
        batch = texts[i:i + MAX_BATCH_SIZE]
        logger.info("Embedding 批次 %d/%d (%d 条)", i // MAX_BATCH_SIZE + 1,
                    (len(texts) - 1) // MAX_BATCH_SIZE + 1, len(batch))
        vectors.extend(embed_batch(batch))
    return vectors


def embed_query(text: str) -> list[float]:
    """问题向量化（P3 检索使用）。与文档共用同一模型与维度（约束 3）。"""
    return embed_texts([text])[0]
