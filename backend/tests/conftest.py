"""pytest 全局配置：测试使用独立的临时 SQLite，不污染真实 data/app.db。"""
import os
import tempfile
from pathlib import Path

import pytest

# 必须在导入 app 模块之前设置，保证 config/database 使用测试目录
_TMP_DIR = Path(tempfile.mkdtemp(prefix="rag_kb_test_"))
os.environ["DATA_DIR"] = str(_TMP_DIR)
os.environ["LOG_LEVEL"] = "WARNING"


@pytest.fixture()
def client():
    """FastAPI TestClient：随应用启动执行 lifespan（建表）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
