"""P0 配置与数据库测试。"""
from app.config import settings
from app.database import Base, engine
from sqlalchemy import inspect, text


def test_config_loads():
    assert settings.APP_NAME == "RAG Knowledge Base"
    assert settings.LLM_MODEL
    assert settings.EMBEDDING_MODEL
    assert settings.EMBEDDING_DIM > 0
    # 约束 1：配置对象只暴露布尔状态，不存在任何会打印密钥的方法
    assert settings.api_key_configured in (True, False)


def test_database_tables_created(client):
    """应用启动（lifespan）后，5 张业务表必须存在。"""
    expected = {
        "knowledge_bases",
        "documents",
        "chunks",
        "conversations",
        "messages",
    }
    inspector = inspect(engine)
    actual = set(inspector.get_table_names())
    missing = expected - actual
    assert not missing, f"缺少数据表: {missing}"


def test_database_write_read(client):
    """SQLite 可写入可读取（最小连接验证）。"""
    from app.database import SessionLocal
    from app.models.knowledge_base import KnowledgeBase

    db = SessionLocal()
    try:
        kb = KnowledgeBase(name="__p0_smoke_test__", description="P0 建表验证")
        db.add(kb)
        db.commit()
        db.refresh(kb)
        assert kb.id is not None
        # 清理测试数据，不留残留
        db.delete(kb)
        db.commit()
        count = db.execute(
            text("SELECT COUNT(*) FROM knowledge_bases WHERE name='__p0_smoke_test__'")
        ).scalar()
        assert count == 0
    finally:
        db.close()
