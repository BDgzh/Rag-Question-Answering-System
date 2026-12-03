"""P5 异常注入测试：外部依赖故障下的行为与数据一致性。

覆盖场景（P5 计划 S1）：
- DashScope API 超时 / 断网 / 返回异常（Embedding 与 LLM 两侧）
- 损坏 PDF / 空文件 / 超大文件（上传与解析边界）
- Chroma 不可用（建库 / 检索 / 删除）
- SQLite 写入失败（流水线落库失败 → 向量补偿回滚）
- 文档处理过程中程序异常退出（BaseException 逃逸 → 启动恢复）

与已有测试的分工：test_pipeline 的 TestFailurePaths 已覆盖「Embedding 抛 RuntimeError」
与损坏/空白 PDF；本文件聚焦更底层、更真实的故障形态与恢复路径。
"""
import uuid

import httpx
import openai
import pytest
from fpdf import FPDF
from sqlalchemy.orm import Session

pytestmark = pytest.mark.filterwarnings("ignore")


def _create_kb(client) -> dict:
    resp = client.post("/api/kbs", json={"name": f"P5异常-{uuid.uuid4().hex[:8]}"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _upload(client, kb_id: int, filename: str, content: bytes, mime: str) -> dict:
    return client.post(f"/api/kbs/{kb_id}/documents", files={"file": (filename, content, mime)})


def _get_doc(client, kb_id: int, doc_id: int) -> dict:
    return client.get(f"/api/kbs/{kb_id}/documents/{doc_id}").json()


def _wait_terminal(client, kb_id: int, doc_id: int) -> dict:
    import time

    for _ in range(240):
        doc = _get_doc(client, kb_id, doc_id)
        if doc["status"] in ("ready", "failed"):
            return doc
        time.sleep(0.25)
    raise AssertionError("文档处理超时")


# ---------- DashScope API：超时 / 断网 ----------

class _FakeEmbeddings:
    """可注入异常的假 embeddings 接口。"""

    def __init__(self, exc: Exception):
        self._exc = exc
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        raise self._exc


def _fake_openai_client(embeddings: _FakeEmbeddings):
    from types import SimpleNamespace

    return SimpleNamespace(embeddings=embeddings)


@pytest.mark.parametrize("exc_name", ["timeout", "offline"])
def test_embedding_api_timeout_and_offline(exc_name, monkeypatch):
    """超时 / 断网：重试 2 次后抛 RuntimeError，重试次数与退避正确。"""
    from app.infra import embedding

    req = httpx.Request("POST", "https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings")
    exc = (
        openai.APITimeoutError(request=req)
        if exc_name == "timeout"
        else openai.APIConnectionError(message="模拟断网", request=req)
    )
    fake = _FakeEmbeddings(exc)
    monkeypatch.setattr(embedding, "get_client", lambda: _fake_openai_client(fake))
    monkeypatch.setattr(embedding.time, "sleep", lambda s: None)  # 跳过退避等待

    with pytest.raises(RuntimeError, match="已重试"):
        embedding.embed_texts(["超时测试文本"])

    assert fake.calls == 3  # 首次 + 2 次重试


def test_embedding_api_malformed_response(monkeypatch):
    """返回异常：数量不符 / 维度不符 必须报错（向量空间一致性防线，约束 3）。"""
    from types import SimpleNamespace

    from app.config import settings
    from app.infra import embedding

    def _make_client(dim: int, count: int):
        data = [
            SimpleNamespace(embedding=[0.1] * dim, index=i)
            for i in range(count)
        ]
        resp = SimpleNamespace(data=data)
        client = SimpleNamespace(
            embeddings=SimpleNamespace(create=lambda **kw: resp)
        )
        return client

    # 数量不符：要 3 条只得 2 条
    monkeypatch.setattr(embedding, "get_client", lambda: _make_client(settings.EMBEDDING_DIM, 2))
    with pytest.raises(RuntimeError, match="数量不符"):
        embedding.embed_texts(["a", "b", "c"])

    # 维度不符：返回 768 维（期望 1024）
    monkeypatch.setattr(embedding, "get_client", lambda: _make_client(768, 1))
    with pytest.raises(RuntimeError, match="维度不符"):
        embedding.embed_texts(["维度漂移文本"])


def test_embedding_wrong_dim_upload_pipeline_failed(client, monkeypatch):
    """端到端：API 悄悄换维度 → 文档 failed 而非写入脏向量（防线在真实链路生效）。

    注入点在 client 层（embed_batch 内部校验不被绕过），维度校验由真实代码执行。
    """
    from types import SimpleNamespace

    from app.infra import embedding, vector_store

    fake = SimpleNamespace(
        embeddings=SimpleNamespace(
            create=lambda **kw: SimpleNamespace(
                data=[SimpleNamespace(embedding=[0.1] * 768, index=i) for i in range(len(kw["input"]))]
            )
        )
    )
    monkeypatch.setattr(embedding, "get_client", lambda: fake)
    monkeypatch.setattr(embedding.time, "sleep", lambda s: None)  # 重试不等待

    kb = _create_kb(client)
    resp = _upload(client, kb["id"], "dim.txt", "。".join(f"维度漂移测试{i}" for i in range(15)).encode(), "text/plain")
    doc = _wait_terminal(client, kb["id"], resp.json()["id"])
    assert doc["status"] == "failed", doc["error_message"]
    assert "维度不符" in doc["error_message"]
    assert vector_store.count_vectors(kb["id"]) == 0  # 脏向量零写入


def test_embedding_zero_length_vectors_rejected(monkeypatch):
    """返回异常：空向量列表（API 返回 0 条）必须报错。"""
    from types import SimpleNamespace

    from app.config import settings
    from app.infra import embedding

    resp = SimpleNamespace(data=[SimpleNamespace(embedding=[0.1] * settings.EMBEDDING_DIM, index=0)])
    # 请求 2 条返回 1 条（sorted 正常、len 校验触发）
    monkeypatch.setattr(embedding, "get_client", lambda: SimpleNamespace(
        embeddings=SimpleNamespace(create=lambda **kw: resp)))
    with pytest.raises(RuntimeError):
        embedding.embed_texts(["第一条", "第二条"])


# ---------- LLM：超时 / 空内容 ----------

def test_llm_empty_content_retried_and_raises(monkeypatch):
    """LLM 返回空内容：视同失败进入重试，耗尽后抛 RuntimeError。"""
    from types import SimpleNamespace

    from app.infra import llm_client

    state = {"calls": 0}

    def create(**kwargs):
        state["calls"] += 1
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None))])

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm_client, "get_client", lambda: fake)
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)

    with pytest.raises(RuntimeError, match="已重试"):
        llm_client.chat([{"role": "user", "content": "空内容测试"}])
    assert state["calls"] == 3


def test_llm_timeout_maps_to_502(client, monkeypatch):
    """端到端：LLM 超时（底层 openai 超时异常）→ 统一 502 LLM_FAILED，不泄露堆栈。"""
    from types import SimpleNamespace

    from app.infra import llm_client

    class _FakeCompletions:
        def create(self, **kwargs):
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://dashscope.aliyuncs.com/x"))

    monkeypatch.setattr(llm_client, "get_client", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeCompletions())))
    monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)

    kb = _create_kb(client)
    # 上传一个真实文档（走真实 Embedding），确保检索非空、能到达 LLM 调用点
    resp = _upload(client, kb["id"], "llmfail.txt", "。".join(f"LLM故障注入测试第{i}条内容" for i in range(15)).encode(), "text/plain")
    _wait_terminal(client, kb["id"], resp.json()["id"])
    resp = client.post(f"/api/kbs/{kb['id']}/chat", json={"question": "LLM故障注入测试的内容是什么"})
    assert resp.status_code == 502
    assert resp.json()["code"] == "LLM_FAILED"


# ---------- 上传边界：空文件 / 超大文件 ----------

class TestUploadBoundaries:
    def test_empty_file_rejected_400(self, client):
        kb = _create_kb(client)
        resp = _upload(client, kb["id"], "empty.txt", b"", "text/plain")
        assert resp.status_code == 400
        assert resp.json()["code"] == "EMPTY_FILE"
        # 未落盘、未建记录
        docs = client.get(f"/api/kbs/{kb['id']}/documents").json()
        assert docs == []

    def test_oversized_file_rejected_413(self, client):
        kb = _create_kb(client)
        big = b"x" * (21 * 1024 * 1024)  # 21MB > 20MB 上限
        resp = _upload(client, kb["id"], "big.txt", big, "text/plain")
        assert resp.status_code == 413, resp.text
        assert resp.json()["code"] == "FILE_TOO_LARGE"

    def test_broken_docx_magic_rejected(self, client):
        """DOCX 魔数不符（不是 PK zip）→ 400。"""
        kb = _create_kb(client)
        resp = _upload(client, kb["id"], "fake.docx", b"MZ" + b"\x00" * 100, "application/x")
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_FILE_CONTENT"

    def test_broken_pdf_structured_failed_not_stuck(self, client):
        """魔数通过但结构损坏的 PDF：流水线 failed（非 pending 卡死），消息明确。"""
        kb = _create_kb(client)
        resp = _upload(client, kb["id"], "broken2.pdf", b"%PDF-1.7\nbroken body", "application/pdf")
        assert resp.status_code == 201
        doc = _wait_terminal(client, kb["id"], resp.json()["id"])
        assert doc["status"] == "failed"
        assert doc["error_message"]

        # failed 文档可重试恢复
        real = client.post(f"/api/kbs/{kb['id']}/documents/{doc['id']}/reprocess")
        assert real.status_code == 200
        doc2 = _wait_terminal(client, kb["id"], doc["id"])
        assert doc2["status"] == "failed"  # 依旧是同一个损坏文件，但接口链路正常


# ---------- Chroma 不可用 ----------

class TestChromaUnavailable:
    def test_kb_create_rolled_back(self, client, monkeypatch):
        """建库时 Chroma 故障 → 500 + KB 记录回滚（无孤儿 KB）。"""
        from app.infra import vector_store

        def boom(kb_id):
            raise RuntimeError("模拟 Chroma 不可用")

        monkeypatch.setattr(vector_store, "create_collection", boom)
        resp = client.post("/api/kbs", json={"name": f"chroma失败-{uuid.uuid4().hex[:6]}"})
        assert resp.status_code == 500
        assert resp.json()["code"] == "VECTOR_STORE_INIT_FAILED"
        # 无孤儿：全量 KB 列表里不应有同名记录
        names = [k["name"] for k in client.get("/api/kbs").json()]
        assert not any("chroma失败" in n for n in names)

    def test_search_chroma_failure_unified_error(self, client, monkeypatch):
        """检索时 Chroma 故障 → 统一 RETRIEVAL_FAILED 502，不泄露内部细节。"""
        from app.infra import vector_store
        from app.services import retrieval

        monkeypatch.setattr(retrieval, "embed_query", lambda q: [0.1] * 1024)
        monkeypatch.setattr(vector_store, "query_vectors", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("chroma down")))

        kb = _create_kb(client)
        resp = client.post(f"/api/kbs/{kb['id']}/search", json={"query": "任意问题"})
        assert resp.status_code == 502, resp.text
        assert resp.json()["code"] == "RETRIEVAL_FAILED"

    def test_delete_chroma_failure_recorded_and_retry(self, client, monkeypatch):
        """删除时 Chroma 故障 → 207 + 失败记录 + 恢复后重试成功。"""
        from app.infra import vector_store

        kb = _create_kb(client)
        doc = _upload(client, kb["id"], "del.txt", "删除故障注入测试内容" * 10, "text/plain").json()

        monkeypatch.setattr(vector_store, "delete_vectors", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("chroma down")))
        resp = client.delete(f"/api/kbs/{kb['id']}/documents/{doc['id']}")
        assert resp.status_code == 207
        failure_id = resp.json()["failure_ids"][0]

        monkeypatch.undo()
        retry = client.post(f"/api/deletion-failures/{failure_id}/retry")
        assert retry.status_code == 200
        assert client.get(f"/api/kbs/{kb['id']}/documents/{doc['id']}").status_code == 404


# ---------- SQLite 写入失败 ----------

def test_sqlite_commit_failure_compensates_vectors(client, monkeypatch):
    """流水线 DB 落库失败 → 补偿删除已写向量（不留「向量有、DB 行无」孤儿），文档 failed。"""
    from app.infra import vector_store
    from app.tasks import process_document as pd

    real_commit = Session.commit
    state = {"injected": False}

    def selective_commit(self):
        # 仅当本次提交包含新 Chunk 时注入失败（精确模拟 SQLite 写坏）
        if state["injected"] and self.new and any(isinstance(o, pd.Chunk) for o in self.new):
            raise Exception("模拟 SQLite 写入失败（磁盘满）")
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", selective_commit)
    kb = _create_kb(client)
    state["injected"] = True  # 建库完成后开启故障注入（建库自身提交不受影响）

    resp = _upload(client, kb["id"], "dbfail.txt", "。".join(f"数据库故障注入{i}" for i in range(12)).encode(), "text/plain")
    doc = _wait_terminal(client, kb["id"], resp.json()["id"])
    assert doc["status"] == "failed", doc["error_message"]
    # 关键：补偿生效，向量零残留
    assert vector_store.count_vectors(kb["id"]) == 0
    state["injected"] = False

    # 恢复后重处理成功
    resp = client.post(f"/api/kbs/{kb['id']}/documents/{doc['id']}/reprocess")
    assert resp.status_code == 200
    doc2 = _wait_terminal(client, kb["id"], doc["id"])
    assert doc2["status"] == "ready"
    assert vector_store.count_vectors(kb["id"]) == doc2["chunk_count"]


# ---------- 处理中断（异常退出）----------

def test_process_crash_midway_then_recovery(client, monkeypatch):
    """处理中程序被杀（BaseException 逃逸，Exception 捕获不到）→ 遗留 processing
    → 启动恢复标记 failed → reprocess 成功。

    直接调用 process_document（不经过 TestClient）：TestClient 的 portal 线程
    会被 SystemExit 杀死，无法模拟「服务进程崩溃后仍能恢复」的场景。
    """
    import uuid as _uuid

    from app.config import settings
    from app.database import SessionLocal
    from app.models.document import Document
    from app.tasks import process_document as pd

    def killed(db, doc):
        raise SystemExit("模拟进程被强杀")

    # 准备：建库 + 手工落盘文档（pending 状态），不触发 API 后台任务
    kb = _create_kb(client)
    target = settings.uploads_dir / str(kb["id"])
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{_uuid.uuid4().hex}.txt"
    path.write_bytes("。".join(f"崩溃恢复测试{i}" for i in range(10)).encode())

    db = SessionLocal()
    try:
        doc = Document(kb_id=kb["id"], filename="crash.txt", file_path=str(path),
                       file_type="txt", file_size=path.stat().st_size, status="pending")
        db.add(doc)
        db.commit()
        doc_id = doc.id
    finally:
        db.close()

    monkeypatch.setattr(pd, "_run_pipeline", killed)
    with pytest.raises(SystemExit):
        pd.process_document(doc_id)  # 异常退出：Exception 捕获不到，状态遗留在 processing

    monkeypatch.undo()
    doc_now = _get_doc(client, kb["id"], doc_id)
    assert doc_now["status"] == "processing"  # 状态遗留（真实崩溃场景）

    # 启动恢复
    recovered = pd.recover_stale_processing()
    assert recovered >= 1
    doc_now = _get_doc(client, kb["id"], doc_id)
    assert doc_now["status"] == "failed"
    assert "重启" in doc_now["error_message"]

    # 恢复后正常重跑（真实流水线）
    resp = client.post(f"/api/kbs/{kb['id']}/documents/{doc_id}/reprocess")
    assert resp.status_code == 200
    doc_final = _wait_terminal(client, kb["id"], doc_id)
    assert doc_final["status"] == "ready"


def test_no_text_extraction_device_pdf_failed(client):
    """扫描件式 PDF（页面无文本层）：明确 failed，不静默成功、不空索引。"""
    kb = _create_kb(client)
    pdf = FPDF()
    pdf.add_page()
    pdf.add_page()
    doc = _upload(client, kb["id"], "scan.pdf", bytes(pdf.output()), "application/pdf")
    doc = _wait_terminal(client, kb["id"], doc.json()["id"])
    assert doc["status"] == "failed"
    assert "无有效文本" in doc["error_message"]
