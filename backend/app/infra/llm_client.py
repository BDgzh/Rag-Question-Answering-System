"""LLM 调用模块（模块 10）：OpenAI SDK 兼容接口接入 DashScope qwen-plus。

与 Embedding 模块分开封装（不同用途、不同模型）。密钥读取沿用 P0 约束：
系统环境变量 DASHSCOPE_API_KEY > 项目 .env > 默认空；任何日志不输出密钥。
"""
import logging
import time

from openai import OpenAI

from app.config import settings

logger = logging.getLogger(__name__)

MAX_RETRIES = 2  # 额外重试次数（共 3 次尝试），指数退避 1s/2s

_client: OpenAI | None = None


def get_client() -> OpenAI:
    """懒加载 OpenAI 兼容客户端（base_url 指向 DashScope）。"""
    global _client
    if _client is None:
        if not settings.api_key_configured:
            raise RuntimeError(
                "DASHSCOPE_API_KEY 未配置，无法调用 LLM API。"
                "请设置系统环境变量或在 backend/.env 中填写。"
            )
        _client = OpenAI(
            api_key=settings.DASHSCOPE_API_KEY,
            base_url=settings.DASHSCOPE_BASE_URL,
            timeout=60.0,  # 请求超时：问答生成 60s 上限
        )
        logger.info("LLM 客户端已初始化: model=%s", settings.LLM_MODEL)
    return _client


def chat(messages: list[dict], temperature: float | None = None) -> str:
    """调用 LLM 生成回答。带重试；最终失败抛 RuntimeError（调用方转统一错误）。

    参数 messages 为 OpenAI 兼容格式 [{"role","content"}]。
    """
    client = get_client()
    temp = settings.LLM_TEMPERATURE if temperature is None else temperature
    last_error: Exception | None = None

    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=messages,
                temperature=temp,
            )
            content = resp.choices[0].message.content
            if not content:
                raise RuntimeError("LLM 返回空内容")
            logger.info(
                "LLM 调用成功: model=%s prompt_msgs=%d answer_len=%d",
                settings.LLM_MODEL, len(messages), len(content),
            )
            return content
        except Exception as e:  # noqa: BLE001 统一重试（网络/超时/限流）
            last_error = e
            if attempt < MAX_RETRIES:
                wait = 2 ** attempt
                logger.warning("LLM 调用失败(第 %d 次)，%ds 后重试: %s", attempt + 1, wait, type(e).__name__)
                time.sleep(wait)

    raise RuntimeError(f"LLM API 调用失败（已重试 {MAX_RETRIES} 次）: {last_error}") from last_error
