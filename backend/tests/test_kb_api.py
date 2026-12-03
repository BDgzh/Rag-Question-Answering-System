"""P1 知识库 API 接口测试（正常流程 / 重名 / 404 / collection 生命周期）。"""
import uuid

from fastapi.testclient import TestClient


def _unique_name() -> str:
    return f"测试库-{uuid.uuid4().hex[:8]}"


def test_create_and_get_kb(client: TestClient):
    name = _unique_name()
    resp = client.post("/api/kbs", json={"name": name, "description": "P1 测试"})
    assert resp.status_code == 201
    kb = resp.json()
    assert kb["name"] == name
    assert kb["embedding_model"]  # 约束 3：建库记录 Embedding 模型
    assert kb["document_count"] == 0

    detail = client.get(f"/api/kbs/{kb['id']}")
    assert detail.status_code == 200
    assert detail.json()["name"] == name


def test_create_duplicate_name_409(client: TestClient):
    name = _unique_name()
    assert client.post("/api/kbs", json={"name": name}).status_code == 201
    resp = client.post("/api/kbs", json={"name": name})
    assert resp.status_code == 409
    assert resp.json()["code"] == "KB_NAME_EXISTS"


def test_create_empty_name_422(client: TestClient):
    assert client.post("/api/kbs", json={"name": ""}).status_code == 422


def test_kb_not_found_404(client: TestClient):
    resp = client.get("/api/kbs/999999")
    assert resp.status_code == 404
    assert resp.json()["code"] == "KB_NOT_FOUND"


def test_update_kb(client: TestClient):
    kb = client.post("/api/kbs", json={"name": _unique_name()}).json()
    resp = client.put(
        f"/api/kbs/{kb['id']}", json={"name": _unique_name(), "description": "已修改"}
    )
    assert resp.status_code == 200
    assert resp.json()["description"] == "已修改"


def test_update_kb_duplicate_name_409(client: TestClient):
    name_a, name_b = _unique_name(), _unique_name()
    client.post("/api/kbs", json={"name": name_a})
    kb_b = client.post("/api/kbs", json={"name": name_b}).json()
    resp = client.put(f"/api/kbs/{kb_b['id']}", json={"name": name_a})
    assert resp.status_code == 409


def test_list_kbs_contains_created(client: TestClient):
    name = _unique_name()
    kb = client.post("/api/kbs", json={"name": name}).json()
    names = [k["name"] for k in client.get("/api/kbs").json()]
    assert name in names
    assert any(k["id"] == kb["id"] for k in client.get("/api/kbs").json())


def test_delete_kb_and_collection_lifecycle(client: TestClient):
    """创建知识库应建立 collection，删除后必须随之消失（隔离与一致性）。"""
    from app.infra import vector_store

    kb = client.post("/api/kbs", json={"name": _unique_name()}).json()
    kb_id = kb["id"]
    assert vector_store.collection_exists(kb_id)

    resp = client.delete(f"/api/kbs/{kb_id}")
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    assert not vector_store.collection_exists(kb_id)
    assert client.get(f"/api/kbs/{kb_id}").status_code == 404


def test_delete_kb_not_found_404(client: TestClient):
    resp = client.delete("/api/kbs/999999")
    assert resp.status_code == 404
