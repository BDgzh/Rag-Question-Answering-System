"""FastAPI 应用入口（P0 骨架）。

职责：创建应用、初始化日志/数据库/异常处理器、挂载健康检查路由。
不包含任何业务逻辑。
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import models  # noqa: F401  确保所有 ORM 模型在 create_all 前被注册
from app.api import chat, deletion_failures, documents, kbs, search
from app.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时建表，关闭时清理。"""
    setup_logging()
    from app.database import init_db

    init_db()
    logger.info(
        "应用启动: %s v%s | 密钥已配置: %s | LLM=%s Embedding=%s(dim=%s)",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.api_key_configured,
        settings.LLM_MODEL,
        settings.EMBEDDING_MODEL,
        settings.EMBEDDING_DIM,
    )
    # 约束 4：启动恢复——BackgroundTasks 不持久，重启时遗留 processing 必须标记 failed
    from app.tasks.process_document import recover_stale_processing

    recovered = recover_stale_processing()
    if recovered:
        logger.warning("启动恢复: %d 个遗留 processing 文档已标记 failed", recovered)
    yield
    logger.info("应用关闭")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )
    register_exception_handlers(app)

    # P1：知识库 / 文档 / 删除失败记录路由
    app.include_router(kbs.router)
    app.include_router(documents.router)
    app.include_router(deletion_failures.router)
    app.include_router(search.router)
    app.include_router(chat.router)

    @app.get("/api/health")
    def health() -> dict:
        """健康检查：报告服务状态、版本与关键配置状态（不泄露密钥）。"""
        return {
            "status": "ok",
            "version": settings.APP_VERSION,
            "api_key_configured": settings.api_key_configured,
            "llm_model": settings.LLM_MODEL,
            "embedding_model": settings.EMBEDDING_MODEL,
        }

    return app


app = create_app()
