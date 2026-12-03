"""P5 并发测试：多文档并发上传、同一文档重复处理、并发删除+查询、多轮对话并发。

环境前提（P5 已改进）：SQLite 开启 WAL + busy_timeout=5000（database.py），
文档级处理加了进程内互斥锁（process_document.py）。

并发方式：
- API 层并发：每线程独立的 TestClient（lifespan 幂等，重复启动安全）
- 流水线层并发：ThreadPoolExecutor 直接调用 process_document
"""
import concurrent.futures
import uuid

import pytest

pytestmark = pytest.mark.filterwarnings("ignore")


def _create_kb(client) -> dict:
    resp = client.post("/api/kbs", json={"name": f"P5并发-{uuid.uuid4().hex[:8]}"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _get_doc(client, kb_id: int, doc_id: int) -> dict:
    return client.get(f"/api/kbs/{kb_id}/documents/{doc_id}").json()


def _wait_terminal(client, kb_id: int, doc_id: int) -> dict:
    import time

    for _ in range(600):
        doc = _get_doc(client, kb_id, doc_id)
        if doc["status"] in ("ready", "failed"):
            return doc
        time.sleep(0.25)
    raise AssertionError("文档处理超时")


class TestConcurrentUpload:
    """多文档同时上传：4 线程各自 TestClient 并发上传。"""

    def test_four_threads_upload_distinct_docs(self, client):
        kb = _create_kb(client)
        errors: list[str] = []

        def upload_one(i: int):
            try:
                # 每线程独立 TestClient：lifespan 幂等（建表/恢复为空操作）
                from fastapi.testclient import TestClient

                from app.main import app

                with TestClient(app) as tc:
                    text = "。".join(f"并发上传线程{i}的第{j}句知识库测试内容" for j in range(30))
                    resp = tc.post(
                        f"/api/kbs/{kb['id']}/documents",
                        files={"file": (f"concurrent_{i}.txt", text.encode("utf-8"), "text/plain")},
                    )
                    assert resp.status_code == 201, resp.text
                    return resp.json()["id"]
            except Exception as e:  # noqa: BLE001
                errors.append(f"线程{i}: {e!r}")
                return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            doc_ids = list(pool.map(upload_one, range(4)))

        assert not errors, f"并发上传出错: {errors}"
        assert len(set(doc_ids)) == 4  # 4 个独立文档

        # 全部 ready 且数据一致
        from app.database import SessionLocal
        from app.infra import vector_store
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            total_chunks = 0
            for did in doc_ids:
                doc = _wait_terminal(client, kb["id"], did)
                assert doc["status"] == "ready", f"doc {did}: {doc['error_message']}"
                rows = db.query(Chunk).filter(Chunk.document_id == did).all()
                assert len(rows) == doc["chunk_count"]
                total_chunks += len(rows)
        finally:
            db.close()
        # Chroma 向量总数 == DB chunk 总数（无丢失、无重复）
        assert vector_store.count_vectors(kb["id"]) == total_chunks


class TestConcurrentDuplicatePipeline:
    """同一文档重复处理：3 线程并发触发，必须串行且无重复数据。"""

    def test_three_threads_same_doc(self, client):
        from app.infra import vector_store
        from app.tasks.process_document import process_document

        kb = _create_kb(client)
        text = "。".join(f"重复处理并发测试第{i}号句子内容" for i in range(40))
        resp = client.post(f"/api/kbs/{kb['id']}/documents",
                           files={"file": ("dup.txt", text.encode(), "text/plain")})
        doc = _wait_terminal(client, kb["id"], resp.json()["id"])
        assert doc["status"] == "ready"
        expected = doc["chunk_count"]

        def rerun(_):
            process_document(doc["id"])  # 内部锁保证串行；重复触发安全跳过或幂等重跑
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(rerun, range(3)))

        doc_final = _get_doc(client, kb["id"], doc["id"])
        assert doc_final["status"] == "ready", doc_final["error_message"]
        assert doc_final["chunk_count"] == expected  # 数量不翻倍

        from app.database import SessionLocal
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            rows = db.query(Chunk).filter(Chunk.document_id == doc["id"]).all()
        finally:
            db.close()
        assert len(rows) == expected
        assert len({r.vector_id for r in rows}) == len(rows)  # vector_id 无重复
        assert vector_store.count_vectors(kb["id"]) == expected


class TestConcurrentDeleteAndSearch:
    """并发删除与查询：删除过程中检索不崩溃、最终无孤儿 collection。"""

    def test_delete_while_searching(self, client):
        from app.infra import vector_store

        kb = _create_kb(client)
        text = "。".join(f"并发删除检索测试第{i}句：向量检索与文档删除的竞态验证" for i in range(40))
        resp = client.post(f"/api/kbs/{kb['id']}/documents",
                           files={"file": ("dels.txt", text.encode(), "text/plain")})
        doc = _wait_terminal(client, kb["id"], resp.json()["id"])
        assert doc["status"] == "ready"

        stop = {"flag": False}
        search_results: list[int] = []
        search_errors: list[str] = []

        def searcher(n: int):
            from fastapi.testclient import TestClient

            from app.main import app

            with TestClient(app) as tc:
                for i in range(15):
                    if stop["flag"]:
                        break
                    try:
                        r = tc.post(f"/api/kbs/{kb['id']}/search",
                                    json={"query": f"线程{n}的检索问题{i}向量"})
                        # 允许：200 正常 / 404 已删 / 502 检索层故障（统一错误）
                        assert r.status_code in (200, 404, 502), f"意外状态 {r.status_code}: {r.text[:200]}"
                        if r.status_code == 500:
                            search_errors.append(f"500 INTERNAL_ERROR 泄露: {r.text[:100]}")
                        search_results.append(r.status_code)
                    except Exception as e:  # noqa: BLE001
                        search_errors.append(f"线程{n}: {e!r}")

        def deleter():
            from fastapi.testclient import TestClient

            from app.main import app

            with TestClient(app) as tc:
                r = tc.delete(f"/api/kbs/{kb['id']}")
                assert r.status_code in (200, 207), r.text

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(searcher, i) for i in range(3)]
            pool.submit(deleter)
            for f in futures:
                f.result()
        stop["flag"] = True

        assert not search_errors, f"并发检索出现未处理错误: {search_errors[:3]}"
        assert search_results, "并发期间应有检索发生"

        # 最终状态：KB 已删、无孤儿 collection
        assert client.get(f"/api/kbs/{kb['id']}").status_code == 404
        assert not vector_store.collection_exists(kb["id"])


class TestConcurrentChat:
    """多轮对话并发请求：同一会话并发提问，消息完整、回答互不丢失。"""

    def test_same_conversation_four_threads(self, client, monkeypatch):
        from app.infra import llm_client
        from app.services import retrieval

        # mock LLM 与查询向量化（本测试聚焦并发持久化，不测模型质量）
        monkeypatch.setattr(llm_client, "chat", lambda messages, temperature=None: "（并发测试回答）")
        monkeypatch.setattr(retrieval, "embed_query", lambda q: [0.3] * 1024)

        kb = _create_kb(client)
        text = "。".join(f"对话并发测试第{i}条：知识库支持多轮问答" for i in range(30))
        resp = client.post(f"/api/kbs/{kb['id']}/documents",
                           files={"file": ("chat.txt", text.encode(), "text/plain")})
        doc = _wait_terminal(client, kb["id"], resp.json()["id"])
        assert doc["status"] == "ready"

        # 第一问建立会话（mock LLM 下 retrieval 用假向量可命中真实 chunk）
        first = client.post(f"/api/kbs/{kb['id']}/chat", json={"question": "对话并发测试是什么"}).json()
        conv_id = first["conversation_id"]

        def ask(i: int):
            from fastapi.testclient import TestClient

            from app.main import app

            with TestClient(app) as tc:
                r = tc.post(f"/api/kbs/{kb['id']}/chat",
                            json={"question": f"并发追问{i}：请继续说明", "conversation_id": conv_id})
                assert r.status_code == 200, r.text
                return r.json()

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(ask, range(4)))

        assert all(r["conversation_id"] == conv_id for r in results)
        # 10 条消息（首问 1 对 + 并发 4 对）全部持久化，无丢失
        msgs = client.get(f"/api/kbs/{kb['id']}/conversations/{conv_id}/messages").json()
        assert len(msgs) == 10
        assert sum(1 for m in msgs if m["role"] == "user") == 5
        assert sum(1 for m in msgs if m["role"] == "assistant") == 5
        # 每条 assistant 消息都有 sources 快照
        assert all(m["sources"] is not None for m in msgs if m["role"] == "assistant")
