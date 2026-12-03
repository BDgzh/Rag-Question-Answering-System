"""SQLAlchemy 数据库基础设施。

- engine / SessionLocal：全局唯一
- get_db：FastAPI 依赖，为每个请求提供会话，用完自动关闭
- init_db：建表（P0 阶段直接 create_all；引入迁移工具 Alembic 前提下此方式够用）
"""
import logging

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)

engine = create_engine(
    settings.database_url,
    # SQLite 单文件库：check_same_thread=False 允许多线程访问（FastAPI 线程池场景必需）
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _):
    """SQLite 默认关闭外键约束，必须显式开启，FK 的 ON DELETE CASCADE 才生效。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    # 并发稳定性（P5）：WAL 允许读写并行，busy_timeout 让写锁竞争时等待而非立即报错
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """所有 ORM 模型的声明基类。"""


def get_db():
    """FastAPI 依赖：yield 一个数据库会话，请求结束后关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """导入全部模型后建表。必须在 models 包导入之后调用。"""
    from app.models import (  # noqa: F401
        knowledge_base,
        document,
        chunk,
        conversation,
        message,
        deletion_failure,
    )

    Base.metadata.create_all(bind=engine)
    logger.info("数据库建表完成: %s", settings.database_url)
