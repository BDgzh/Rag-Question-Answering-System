"""P5 数据一致性测试：跨存储（SQLite / 磁盘 / Chroma）孤儿数据审计。

四类验证（P5 计划 S3）：
1. 完整生命周期后无孤儿数据（chunk 行 ↔ Chroma 向量 ↔ 磁盘文件 ↔ DB 行）
2. 多文档场景重处理：目标文档重建、其他文档不受影响、总数正确
3. SQLite 阶段删除失败：登记失败记录 → 恢复后重试成功
4. 服务重启：数据持久化不丢、遗留 processing 状态被合理恢复
"""
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.filterwarnings("ignore")


def _create_kb(client) -> dict:
    resp = client.post("/api/kbs", json={"name": f"P5一致性-{uuid.uuid4().hex[:8]}"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _upload_and_wait(client, kb_id: int, filename: str, text: str) -> dict:
    import time

    resp = client.post(f"/api/kbs/{kb_id}/documents",
                       files={"file": (filename, text.encode("utf-8"), "text/plain")})
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    for _ in range(600):
        doc = client.get(f"/api/kbs/{kb_id}/documents/{doc_id}").json()
        if doc["status"] in ("ready", "failed"):
            break
        time.sleep(0.25)
    assert doc["status"] == "ready", doc["error_message"]
    return doc


def _audit_kb(kb_id: int) -> dict:
    """单库一致性审计：返回 {chunks, vectors, orphan_db_chunks, orphan_vectors, file_issues}。"""
    from app.database import SessionLocal
    from app.infra import vector_store
    from app.models.chunk import Chunk
    from app.models.document import Document

    issues: dict = {"orphan_db_chunks": [], "orphan_vectors": [], "file_issues": []}
    db = SessionLocal()
    try:
        chunk_rows = db.query(Chunk).filter(Chunk.kb_id == kb_id).all()
        docs = db.query(Document).filter(Document.kb_id == kb_id).all()
    finally:
        db.close()

    db_ids = [c.vector_id for c in chunk_rows]
    if vector_store.collection_exists(kb_id):
        col = vector_store.get_client().get_collection(vector_store.collection_name(kb_id))
        vec_ids = col.get(include=[]).get("ids", [])
        issues["vectors"] = len(vec_ids)
        issues["orphan_db_chunks"] = [v for v in db_ids if v not in set(vec_ids)]        # DB 有、Chroma 无
        issues["orphan_vectors"] = [v for v in vec_ids if v not in set(db_ids)]          # Chroma 有、DB 无
    else:
        issues["vectors"] = 0
        issues["orphan_db_chunks"] = list(db_ids)

    issues["chunks"] = len(chunk_rows)
    # 磁盘文件 ↔ DB 行
    for d in docs:
        if not Path(d.file_path).exists():
            issues["file_issues"].append(f"doc {d.id} 文件缺失: {d.file_path}")
    return issues


class TestNoOrphanData:
    """完整生命周期审计：上传 → 删除部分文档 → 无孤儿。"""

    def test_full_lifecycle_audit(self, client):
        kb = _create_kb(client)
        kb_id = kb["id"]
        doc_a = _upload_and_wait(client, kb_id, "a.txt", "。".join(f"文档A第{i}条一致性内容" for i in range(30)))
        doc_b = _upload_and_wait(client, kb_id, "b.txt", "。".join(f"文档B第{i}条一致性内容" for i in range(30)))
        assert doc_a["chunk_count"] > 0 and doc_b["chunk_count"] > 0

        # 取文档 A 的磁盘路径（API 响应刻意不暴露 file_path，从 DB 读）
        from app.database import SessionLocal
        from app.models.document import Document

        db = SessionLocal()
        try:
            doc_a_path = Path(db.get(Document, doc_a["id"]).file_path)
        finally:
            db.close()

        # 删除文档 A → 全库审计
        resp = client.delete(f"/api/kbs/{kb_id}/documents/{doc_a['id']}")
        assert resp.status_code == 200, resp.text

        audit = _audit_kb(kb_id)
        assert audit["chunks"] == doc_b["chunk_count"], f"chunk 行数异常: {audit}"
        assert audit["vectors"] == doc_b["chunk_count"], f"向量数异常: {audit}"
        assert not audit["orphan_db_chunks"], f"DB 孤儿 chunk: {audit['orphan_db_chunks']}"
        assert not audit["orphan_vectors"], f"Chroma 孤儿向量: {audit['orphan_vectors']}"
        assert not audit["file_issues"], f"磁盘文件问题: {audit['file_issues']}"

        # 上传目录只剩文档 B 的文件
        upload_dir = doc_a_path.parent
        remaining = [p.name for p in upload_dir.glob("*")]
        db_names = set()
        from app.database import SessionLocal
        from app.models.document import Document

        db = SessionLocal()
        try:
            for d in db.query(Document).filter(Document.kb_id == kb_id).all():
                db_names.add(Path(d.file_path).name)
        finally:
            db.close()
        assert set(remaining) == db_names, f"孤儿文件: {set(remaining) - db_names}"

        # 删除整个 KB → collection 消失
        assert client.delete(f"/api/kbs/{kb_id}").status_code == 200
        from app.infra import vector_store

        assert not vector_store.collection_exists(kb_id)


class TestReprocessMultiDoc:
    """多文档场景重处理：目标重建、他文档不动、总数正确。"""

    def test_reprocess_one_doc_others_untouched(self, client):
        from app.database import SessionLocal
        from app.infra import vector_store
        from app.models.chunk import Chunk

        kb = _create_kb(client)
        kb_id = kb["id"]
        doc_a = _upload_and_wait(client, kb_id, "a.txt", "。".join(f"重处理A文档第{i}条内容" for i in range(30)))
        doc_b = _upload_and_wait(client, kb_id, "b.txt", "。".join(f"重处理B文档第{i}条内容" for i in range(30)))

        db = SessionLocal()
        try:
            b_ids = {r.vector_id for r in db.query(Chunk).filter(Chunk.document_id == doc_b["id"]).all()}
        finally:
            db.close()
        total_before = vector_store.count_vectors(kb_id)

        # 重处理文档 A
        resp = client.post(f"/api/kbs/{kb_id}/documents/{doc_a['id']}/reprocess")
        assert resp.status_code == 200, resp.text
        doc_a2 = client.get(f"/api/kbs/{kb_id}/documents/{doc_a['id']}").json()
        for _ in range(600):
            doc_a2 = client.get(f"/api/kbs/{kb_id}/documents/{doc_a['id']}").json()
            if doc_a2["status"] in ("ready", "failed"):
                break
            import time

            time.sleep(0.25)
        assert doc_a2["status"] == "ready", doc_a2["error_message"]

        # B 的向量原封不动
        db = SessionLocal()
        try:
            b_ids_after = {r.vector_id for r in db.query(Chunk).filter(Chunk.document_id == doc_b["id"]).all()}
        finally:
            db.close()
        assert b_ids_after == b_ids
        # 总数不变（A 旧向量清干净、新向量补位）
        assert vector_store.count_vectors(kb_id) == total_before == doc_a2["chunk_count"] + len(b_ids)


class TestSqliteStageDeletionFailure:
    """删除流水线 SQLite 阶段失败：登记 → 重试成功（外部层幂等空跑）。"""

    def test_sqlite_delete_failure_then_retry(self, client, monkeypatch):
        from sqlalchemy.orm import Session

        from app.models.deletion_failure import DeletionFailure

        kb = _create_kb(client)
        doc = _upload_and_wait(client, kb["id"], "sqldel.txt", "。".join(f"SQLite删除失败测试第{i}条" for i in range(20)))

        real_commit = Session.commit

        def selective_commit(self):
            # 仅当本次提交包含待删除的 Document 时注入失败（模拟 SQLite 删除失败）
            if self.deleted and any(type(o).__name__ == "Document" for o in self.deleted):
                raise Exception("模拟 SQLite 删除失败")
            return real_commit(self)

        monkeypatch.setattr(Session, "commit", selective_commit)
        resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
        monkeypatch.undo()

        assert resp.status_code == 207, resp.text
        failure_ids = resp.json()["failure_ids"]
        assert failure_ids
        # 外部层已清理（chroma/磁盘幂等前置），但 DB 行保留
        assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 200

        # 失败记录为 sqlite 阶段
        failures = client.get("/api/deletion-failures").json()
        target = next(f for f in failures if f["id"] == failure_ids[0])
        assert target["target"] == "sqlite"

        # 重试成功
        retry = client.post(f"/api/deletion-failures/{failure_ids[0]}/retry")
        assert retry.status_code == 200, retry.text
        assert retry.json()["success"] is True
        assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 404
        # 无 pending 残留
        pending = [f for f in client.get("/api/deletion-failures?status=pending").json()
                   if f["id"] in failure_ids]
        assert pending == []


class TestRestartState:
    """服务重启：数据持久化、遗留 processing 恢复、新客户端可用。"""

    def test_restart_preserves_data_and_recovers_state(self, client):
        kb = _create_kb(client)
        kb_id = kb["id"]
        doc = _upload_and_wait(client, kb_id, "restart.txt", "。".join(f"重启持久化测试第{i}条内容" for i in range(30)))

        # 构造一个遗留 processing（模拟重启瞬间被中断）
        from app.database import SessionLocal
        from app.models.document import Document
        from app.tasks.process_document import recover_stale_processing

        resp = client.post(f"/api/kbs/{kb_id}/documents",
                           files={"file": ("stale.txt", "遗留处理状态文档内容" * 20, "text/plain")})
        stale_id = resp.json()["id"]
        import time

        for _ in range(600):
            if client.get(f"/api/kbs/{kb_id}/documents/{stale_id}").json()["status"] in ("ready", "failed"):
                break
            time.sleep(0.25)
        db = SessionLocal()
        try:
            d = db.get(Document, stale_id)
            d.status = "processing"  # 模拟中断遗留
            db.commit()
        finally:
            db.close()

        # "重启"：全新客户端（lifespan 内含 recover_stale_processing）
        with TestClient(client.app) as fresh:
            # 已有数据不丢
            assert fresh.get(f"/api/kbs/{kb_id}").status_code == 200
            doc_after = fresh.get(f"/api/kbs/{kb_id}/documents/{doc['id']}").json()
            assert doc_after["status"] == "ready"
            assert doc_after["chunk_count"] == doc["chunk_count"]
            # 遗留 processing 被恢复为 failed
            stale_after = fresh.get(f"/api/kbs/{kb_id}/documents/{stale_id}").json()
            assert stale_after["status"] == "failed"
            assert "重启" in stale_after["error_message"]
            # 恢复的文档可重跑
            r = fresh.post(f"/api/kbs/{kb_id}/documents/{stale_id}/reprocess")
            assert r.status_code == 200

        assert recover_stale_processing() >= 0  # 幂等，不抛错
