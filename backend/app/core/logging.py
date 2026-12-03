"""日志模块（模块 14 之一）。

- 同时输出到控制台和文件（data/logs/app.log）
- 统一格式：时间 | 级别 | 模块 | 消息
- 使用说明：各模块通过 logging.getLogger(__name__) 获取自己的 logger，
  本模块只负责初始化全局 handler。
"""
import logging
import sys

from app.config import settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def setup_logging() -> None:
    """初始化根 logger：控制台 + 滚动文件输出。重复调用安全（幂等）。"""
    root = logging.getLogger()
    if root.handlers:  # 已初始化过则跳过（uvicorn reload 场景会二次调用）
        return

    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    root.setLevel(level)
    formatter = logging.Formatter(_LOG_FORMAT)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = logging.FileHandler(
        settings.logs_dir / "app.log", encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
