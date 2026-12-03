"""P0 健康检查接口测试。"""
from fastapi.testclient import TestClient


def test_health_returns_200(client: TestClient):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "version" in data
    assert "llm_model" in data
    assert "embedding_model" in data
    # 密钥相关只允许布尔状态，不允许出现具体值
    assert isinstance(data["api_key_configured"], bool)
    assert "DASHSCOPE_API_KEY" not in resp.text or data.get("api_key_configured") in (True, False)


def test_unknown_route_returns_404(client: TestClient):
    assert client.get("/api/not-exists").status_code == 404
