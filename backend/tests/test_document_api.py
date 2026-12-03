"""P1 文档 API 接口测试（上传校验 / 列表 / 详情 / 删除 / 跨库防护）。"""
import uuid
from pathlib import Path

from fastapi.testclient import TestClient


def _create_kb(client: TestClient) -> dict:
    name = f"文档测试库-{uuid.uuid4().hex[:8]}"
    resp = client.post("/api/kbs", json={"name": name})
    assert resp.status_code == 201
    return resp.json()


def _get_doc_path(doc_id: int) -> Path:
    """从 DB 读取磁盘路径（API 响应刻意不暴露服务器路径）。"""
    from app.database import SessionLocal
    from app.models.document import Document

    db = SessionLocal()
    try:
        return Path(db.get(Document, doc_id).file_path)
    finally:
        db.close()


def test_upload_txt_ok(client: TestClient):
    kb = _create_kb(client)
    resp = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("notes.txt", "这是测试文档内容" * 10, "text/plain")},
    )
    assert resp.status_code == 201
    doc = resp.json()
    assert doc["status"] == "pending"  # P1 状态停在 pending，P2 流水线驱动
    assert doc["file_type"] == "txt"
    assert doc["file_size"] > 0
    # 文件真实落盘（路径从 DB 读取，API 不暴露服务器路径）
    assert _get_doc_path(doc["id"]).exists()


def test_upload_pdf_and_docx_ok(client: TestClient):
    kb = _create_kb(client)
    pdf = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("a.pdf", b"%PDF-1.4\nminimal", "application/pdf")},
    )
    assert pdf.status_code == 201
    docx = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("b.docx", b"PK\x03\x04fake-zip-content", "application/zip")},
    )
    assert docx.status_code == 201


def test_upload_unsupported_type_400(client: TestClient):
    kb = _create_kb(client)
    resp = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "UNSUPPORTED_FILE_TYPE"


def test_upload_empty_file_400(client: TestClient):
    kb = _create_kb(client)
    resp = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "EMPTY_FILE"


def test_upload_fake_pdf_400(client: TestClient):
    """扩展名伪装：.pdf 内容无 %PDF 头 → 拒绝。"""
    kb = _create_kb(client)
    resp = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("fake.pdf", b"not a pdf at all", "application/pdf")},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_FILE_CONTENT"


def test_upload_oversize_413(client: TestClient, monkeypatch):
    from app.config import settings

    kb = _create_kb(client)
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 0)
    resp = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("big.txt", b"x" * 1024, "text/plain")},
    )
    assert resp.status_code == 413
    assert resp.json()["code"] == "FILE_TOO_LARGE"


def test_upload_to_unknown_kb_404(client: TestClient):
    resp = client.post(
        "/api/kbs/999999/documents",
        files={"file": ("a.txt", b"content", "text/plain")},
    )
    assert resp.status_code == 404


def test_document_list_and_detail(client: TestClient):
    kb = _create_kb(client)
    client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("n1.txt", "内容一" * 5, "text/plain")},
    )
    client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("n2.txt", "内容二" * 5, "text/plain")},
    )
    docs = client.get(f"/api/kbs/{kb['id']}/documents").json()
    assert len(docs) == 2
    detail = client.get(f"/api/kbs/{kb['id']}/documents/{docs[0]['id']}")
    assert detail.status_code == 200


def test_cross_kb_access_404(client: TestClient):
    """文档必须归属于所在知识库：跨库访问一律 404（数据隔离）。"""
    kb_a, kb_b = _create_kb(client), _create_kb(client)
    doc = client.post(
        f"/api/kbs/{kb_a['id']}/documents",
        files={"file": ("a.txt", "内容", "text/plain")},
    ).json()
    resp = client.get(f"/api/kbs/{kb_b['id']}/documents/{doc['id']}")
    assert resp.status_code == 404


def test_delete_document_removes_file(client: TestClient):
    kb = _create_kb(client)
    doc = client.post(
        f"/api/kbs/{kb['id']}/documents",
        files={"file": ("del.txt", "待删除内容" * 3, "text/plain")},
    ).json()
    path = _get_doc_path(doc["id"])
    assert path.exists()

    resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    assert not path.exists()  # 磁盘文件同步清理
    assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 404


def test_delete_document_not_found_404(client: TestClient):
    kb = _create_kb(client)
    resp = client.delete(f"/api/kbs/{kb['id']}/documents/999999")
    assert resp.status_code == 404
