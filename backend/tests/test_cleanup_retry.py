"""P1 删除一致性与重试测试（约束 2 的验收）。

模拟失败方式：monkeypatch 向 vector_store 注入异常，验证：
1. 失败时 DB 记录保留、deletion_failures 登记 pending、返回 207；
2. 恢复后重试幂等成功，三个存储层无残留；
3. 不触碰真实 Chroma 数据（conftest 将 DATA_DIR 指向临时目录）。
"""
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.infra import vector_store
from app.models.chunk import Chunk


def _create_kb_with_doc(client: TestClient) -> tuple[dict, dict, Path]:
    """建库+传文档。返回 (kb, doc_api响应, 磁盘路径)。

    磁盘路径从 DB 读取（API 响应刻意不暴露服务器路径）。
    """
    name = f"清理测试库-{uuid.uuid4().hex[:8]}"
    kb = client.post("/api/kbs", json={"name": name}).json()
    doc = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("doc.txt", "删除一致性测试内容" * 5, "text/plain")},
    ).json()
    from app.database import SessionLocal
    from app.models.document import Document

    db = SessionLocal()
    try:
        path = Path(db.get(Document, doc["id"]).file_path)
    finally:
        db.close()
    return kb, doc, path


def _insert_fake_chunk(kb_id: int, doc_id: int, vector_id: str) -> None:
    """直接插入 chunk 行以触发 chroma 清理分支（P1 尚无真实向量写入）。"""
    db = SessionLocal()
    try:
        db.add(Chunk(
            document_id=doc_id,
            kb_id=kb_id,
            chunk_index=0,
            content="测试块",
            token_count=3,
            page_number=None,
            vector_id=vector_id,
        ))
        db.commit()
    finally:
        db.close()


def test_document_delete_failure_keeps_record_and_retries(client: TestClient, monkeypatch):
    """场景：chroma 清理失败 → 207 + DB 保留 + pending 记录 → 重试成功 → 无残留。"""
    kb, doc, doc_path = _create_kb_with_doc(client)
    _insert_fake_chunk(kb["id"], doc["id"], f"fake-vec-{uuid.uuid4().hex[:8]}")
    assert doc_path.exists()

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟 Chroma 故障")

    monkeypatch.setattr(vector_store, "delete_vectors", _boom)

    resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
    assert resp.status_code == 207
    body = resp.json()
    assert body["success"] is False
    assert len(body["failure_ids"]) >= 1

    # 失败记录已登记为 pending，包含阶段与原因
    failures = client.get("/api/deletion-failures").json()
    target_failure = next(f for f in failures if f["id"] == body["failure_ids"][0])
    assert target_failure["status"] == "pending"
    assert target_failure["target"] == "chroma"
    assert "模拟 Chroma 故障" in target_failure["error_message"]

    # DB 记录与磁盘文件必须保留（可重试的前提）
    assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 200
    assert doc_path.exists()

    # ---- 恢复后重试：幂等成功，三层全部清理 ----
    monkeypatch.undo()
    retry = client.post(f"/api/deletion-failures/{body['failure_ids'][0]}/retry")
    assert retry.status_code == 200
    assert retry.json()["success"] is True

    assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 404
    assert not doc_path.exists()
    resolved = client.get("/api/deletion-failures?status=resolved").json()
    assert any(f["id"] == body["failure_ids"][0] for f in resolved)


def test_document_disk_failure_then_retry(client: TestClient, monkeypatch):
    """场景：磁盘清理失败（文件被占用）→ 登记 disk 阶段失败 → 重试成功。"""
    kb, doc, doc_path = _create_kb_with_doc(client)
    assert doc_path.exists()

    real_unlink = Path.unlink

    def _busy_unlink(self, *args, **kwargs):
        if self == doc_path:
            raise PermissionError("模拟文件被占用")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _busy_unlink)

    resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
    assert resp.status_code == 207
    failure_id = resp.json()["failure_ids"][0]
    assert doc_path.exists()  # 文件仍在

    failures = client.get("/api/deletion-failures").json()
    assert any(f["id"] == failure_id and f["target"] == "disk" for f in failures)

    monkeypatch.undo()
    retry = client.post(f"/api/deletion-failures/{failure_id}/retry")
    assert retry.status_code == 200
    assert not doc_path.exists()


def test_kb_delete_collection_failure_then_retry(client: TestClient, monkeypatch):
    """场景：KB 删除时 collection 清理失败 → 207 + KB 保留 → 重试 → 全部清理。"""
    kb, _doc, _path = _create_kb_with_doc(client)
    kb_id = kb["id"]
    assert vector_store.collection_exists(kb_id)

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟 collection 删除故障")

    monkeypatch.setattr(vector_store, "delete_collection", _boom)

    resp = client.delete(f"/api/kbs/{kb_id}")
    assert resp.status_code == 207
    failure_ids = resp.json()["failure_ids"]

    # KB 与文档记录保留
    assert client.get(f"/api/kbs/{kb_id}").status_code == 200

    monkeypatch.undo()
    retry = client.post(f"/api/deletion-failures/{failure_ids[0]}/retry")
    assert retry.status_code == 200
    assert client.get(f"/api/kbs/{kb_id}").status_code == 404
    assert not vector_store.collection_exists(kb_id)
    # 该 KB 的文档也应被级联清理
    docs = client.get(f"/api/kbs/{kb_id}/documents")
    assert docs.status_code == 404


def test_retry_unknown_failure_404(client: TestClient):
    resp = client.post("/api/deletion-failures/999999/retry")
    assert resp.status_code == 404
    assert resp.json()["code"] == "FAILURE_NOT_FOUND"


def test_retry_resolved_failure_is_noop(client: TestClient):
    """重复重试已 resolved 的记录必须安全（幂等，不报错不损坏数据）。"""
    kb, doc, doc_path = _create_kb_with_doc(client)
    # 正常删除成功不产生 pending 记录；手工构造一条已 resolved 记录验证幂等
    from app.database import SessionLocal
    from app.models.deletion_failure import DeletionFailure

    db = SessionLocal()
    try:
        f = DeletionFailure(
            resource_type="document", resource_id=doc["id"], kb_id=kb["id"],
            target="disk", target_desc=str(doc_path),
            error_message="历史失败", status="resolved",
        )
        db.add(f)
        db.commit()
        fid = f.id
    finally:
        db.close()

    resp = client.post(f"/api/deletion-failures/{fid}/retry")
    assert resp.status_code == 200
    assert "已解决" in resp.json()["message"]
