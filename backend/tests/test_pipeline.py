"""P2 集成测试：完整流水线（真实 Embedding API）+ 故障注入 + 启动恢复。

隔离性：conftest 将 DATA_DIR 指向临时目录，DB/Chroma/上传文件全部隔离，
真实 API 调用只消耗调用次数，不产生任何持久化污染。
"""
import pytest
from docx import Document as DocxDocument
from fpdf import FPDF

pytestmark = pytest.mark.filterwarnings("ignore")


def _make_pdf(pages_text: list[str]) -> bytes:
    pdf = FPDF()
    for text in pages_text:
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


def _create_kb(client) -> dict:
    resp = client.post("/api/kbs", json={"name": f"P2测试库-{__import__('uuid').uuid4().hex[:8]}"})
    assert resp.status_code == 201
    return resp.json()


def _upload(client, kb_id: int, filename: str, content: bytes, mime: str) -> dict:
    resp = client.post(
        f"/api/kbs/{kb_id}/documents",
        files={"file": (filename, content, mime)},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _get_doc(client, kb_id: int, doc_id: int) -> dict:
    return client.get(f"/api/kbs/{kb_id}/documents/{doc_id}").json()


def _assert_ready(client, kb_id: int, doc_id: int) -> dict:
    doc = _get_doc(client, kb_id, doc_id)
    assert doc["status"] == "ready", f"期望 ready 实得 {doc['status']}, error={doc['error_message']}"
    return doc


def _assert_failed(client, kb_id: int, doc_id: int, keyword: str | None = None) -> dict:
    doc = _get_doc(client, kb_id, doc_id)
    assert doc["status"] == "failed", f"期望 failed 实得 {doc['status']}, error={doc['error_message']}"
    assert doc["error_message"], "失败文档必须有 error_message"
    if keyword:
        assert keyword in doc["error_message"]
    return doc


class TestFullPipeline:
    """真实链路：上传 → 后台流水线 → Chroma 入库（真实 Embedding API）。"""

    def test_txt_end_to_end(self, client):
        kb = _create_kb(client)
        text = "。".join(f"知识库测试第{i}句：向量检索是大模型应用的核心技术" for i in range(40))
        doc = _upload(client, kb["id"], "test.txt", text.encode("utf-8"), "text/plain")
        assert doc["status"] == "pending"  # 响应立即返回，处理在后台

        doc = _assert_ready(client, kb["id"], doc["id"])
        assert doc["chunk_count"] > 0

        # DB chunks 与 Chroma 向量一致
        from app.database import SessionLocal
        from app.infra import vector_store
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            rows = db.query(Chunk).filter(Chunk.document_id == doc["id"]).all()
            assert len(rows) == doc["chunk_count"]
            assert all(r.vector_id for r in rows)
            assert any(r.page_number == 1 for r in rows)
            ids_in_db = {r.vector_id for r in rows}
        finally:
            db.close()
        assert vector_store.count_vectors(kb["id"]) == len(ids_in_db)
        # collection metadata 记录模型（约束 3 可追溯）
        meta = vector_store.get_client().get_collection(vector_store.collection_name(kb["id"])).metadata
        assert meta["embedding_model"] == "text-embedding-v4"
        assert meta["embedding_dim"] == 1024

    def test_pdf_multipage_end_to_end(self, client):
        """多页 PDF：页码保留进 chunks 与 Chroma metadata。"""
        kb = _create_kb(client)
        pdf_bytes = _make_pdf([
            "First page talks about retrieval augmented generation. " * 8,
            "Second page covers embedding vectors and similarity search. " * 8,
        ])
        doc = _upload(client, kb["id"], "multi.pdf", pdf_bytes, "application/pdf")
        doc = _assert_ready(client, kb["id"], doc["id"])

        from app.database import SessionLocal
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            rows = db.query(Chunk).filter(Chunk.document_id == doc["id"]).all()
        finally:
            db.close()
        page_numbers = {r.page_number for r in rows}
        assert 1 in page_numbers and 2 in page_numbers

        from app.infra import vector_store

        col = vector_store.get_client().get_collection(vector_store.collection_name(kb["id"]))
        metas = col.get(include=["metadatas"])["metadatas"]
        assert all("document_id" in m and "page_number" in m and "chunk_index" in m for m in metas)
        assert {m["page_number"] for m in metas} == {1, 2}

    def test_docx_end_to_end(self, client):
        kb = _create_kb(client)
        import io

        buf = io.BytesIO()
        d = DocxDocument()
        for i in range(30):
            d.add_paragraph(f"文档段落{i}：RAG 系统将文档切分为文本块并向量化存储。")
        d.save(buf)
        doc = _upload(client, kb["id"], "test.docx", buf.getvalue(),
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        _assert_ready(client, kb["id"], doc["id"])


class TestNoDuplicate:
    """防重复入库：重处理、重复触发不产生重复 Chunk/向量。"""

    def test_reprocess_clears_old_vectors(self, client):
        kb = _create_kb(client)
        text = "。".join(f"重处理测试句子{i}号" for i in range(30))
        doc = _upload(client, kb["id"], "re.txt", text.encode("utf-8"), "text/plain")
        doc = _assert_ready(client, kb["id"], doc["id"])

        from app.database import SessionLocal
        from app.infra import vector_store
        from app.models.chunk import Chunk

        db = SessionLocal()
        try:
            old_ids = {r.vector_id for r in db.query(Chunk).filter(Chunk.document_id == doc["id"]).all()}
        finally:
            db.close()
        count_before = vector_store.count_vectors(kb["id"])
        assert count_before == len(old_ids)

        # 重新处理
        resp = client.post(f"/api/kbs/{kb['id']}/documents/{doc['id']}/reprocess")
        assert resp.status_code == 200
        doc = _assert_ready(client, kb["id"], doc["id"])

        db = SessionLocal()
        try:
            new_ids = {r.vector_id for r in db.query(Chunk).filter(Chunk.document_id == doc["id"]).all()}
        finally:
            db.close()
        assert vector_store.count_vectors(kb["id"]) == len(new_ids)  # 数量不翻倍
        assert not (old_ids & new_ids)  # 旧向量全部清理，vector_id 全新

    def test_duplicate_pipeline_trigger_safe(self, client):
        """同一文档重复执行流水线（模拟重复触发）不产生重复数据。"""
        kb = _create_kb(client)
        doc = _upload(client, kb["id"], "dup.txt", "。".join(f"防重测试{i}" for i in range(20)).encode(), "text/plain")
        _assert_ready(client, kb["id"], doc["id"])

        from app.infra import vector_store
        from app.tasks.process_document import process_document

        count_before = vector_store.count_vectors(kb["id"])
        process_document(doc["id"])  # 重复触发
        _assert_ready(client, kb["id"], doc["id"])
        assert vector_store.count_vectors(kb["id"]) == count_before


class TestFailurePaths:
    """故障注入：解析失败 / Embedding 失败 / 后台任务异常。"""

    def test_broken_pdf_failed_with_reason(self, client):
        kb = _create_kb(client)
        # 魔数正确（通过上传校验）但结构损坏（解析必然失败）
        doc = _upload(client, kb["id"], "broken.pdf", b"%PDF-1.4\ncorrupted body", "application/pdf")
        _assert_failed(client, kb["id"], doc["id"])

    def test_blank_pdf_failed_no_text(self, client):
        """全空白页 PDF（无文本层）：明确报错，不静默成功。"""
        kb = _create_kb(client)
        pdf = FPDF()
        pdf.add_page()  # 无文本
        doc = _upload(client, kb["id"], "blank.pdf", bytes(pdf.output()), "application/pdf")
        _assert_failed(client, kb["id"], doc["id"], keyword="无有效文本")

    def test_embedding_api_failure_marked_failed(self, client, monkeypatch):
        """Embedding API 失败 → 文档 failed 且 error_message 明确，向量零残留。"""
        from app.infra import vector_store
        from app.tasks import process_document as pd

        def boom(texts):
            raise RuntimeError("模拟 Embedding API 故障")

        monkeypatch.setattr(pd, "embed_texts", boom)
        kb = _create_kb(client)
        doc = _upload(client, kb["id"], "emb_fail.txt", "。".join(f"失败注入{i}" for i in range(10)).encode(), "text/plain")
        _assert_failed(client, kb["id"], doc["id"], keyword="Embedding")
        assert vector_store.count_vectors(kb["id"]) == 0  # 向量零残留

    def test_reprocess_recovers_failed_doc(self, client, monkeypatch):
        """failed 文档可通过 reprocess 恢复（先注入失败，再恢复真实函数）。"""
        from app.tasks import process_document as pd

        real_embed = pd.embed_texts  # 先捕获真实函数，恢复阶段回填

        def boom(texts):
            raise RuntimeError("模拟 Embedding API 故障")

        monkeypatch.setattr(pd, "embed_texts", boom)
        kb = _create_kb(client)
        doc = _upload(client, kb["id"], "recover.txt", "。".join(f"恢复测试{i}" for i in range(15)).encode(), "text/plain")
        _assert_failed(client, kb["id"], doc["id"])

        # 故障恢复（显式还原真实函数），重新处理
        monkeypatch.setattr(pd, "embed_texts", real_embed)
        resp = client.post(f"/api/kbs/{kb['id']}/documents/{doc['id']}/reprocess")
        assert resp.status_code == 200
        _assert_ready(client, kb["id"], doc["id"])

    def test_process_nonexistent_doc_no_crash(self):
        """流水线收到已删除文档的 id：记日志跳过，不崩溃。"""
        from app.tasks.process_document import process_document

        process_document(99999999)  # 不抛异常即通过


class TestStartupRecovery:
    """约束 4：服务重启遗留 processing 状态的处理。"""

    def test_recover_stale_processing(self, client):
        kb = _create_kb(client)
        doc = _upload(client, kb["id"], "stale.txt", "遗留状态恢复测试".encode(), "text/plain")
        _assert_ready(client, kb["id"], doc["id"])

        # 模拟重启时被中断：手工将状态改回 processing
        from app.database import SessionLocal
        from app.models.document import Document
        from app.tasks.process_document import recover_stale_processing

        db = SessionLocal()
        try:
            d = db.get(Document, doc["id"])
            d.status = "processing"
            db.commit()
        finally:
            db.close()

        recovered = recover_stale_processing()
        assert recovered >= 1

        doc_now = _get_doc(client, kb["id"], doc["id"])
        assert doc_now["status"] == "failed"
        assert "重启" in doc_now["error_message"]

        # 恢复后的 failed 文档可重新处理成功
        resp = client.post(f"/api/kbs/{kb['id']}/documents/{doc['id']}/reprocess")
        assert resp.status_code == 200
        _assert_ready(client, kb["id"], doc["id"])


class TestEmbeddingRealAPI:
    """真实 Embedding API 校验（密钥来自系统环境变量，不输出密钥内容）。"""

    def test_embedding_dim_1024(self):
        from app.config import settings
        from app.infra.embedding import embed_texts

        if not settings.api_key_configured:
            pytest.skip("DASHSCOPE_API_KEY 未配置，跳过真实 API 测试")
        vectors = embed_texts(["向量维度验证文本", "第二条验证文本"])
        assert len(vectors) == 2
        assert all(len(v) == 1024 for v in vectors)
        assert all(all(isinstance(x, float) for x in v[:5]) for v in vectors)

    def test_batch_order_preserved(self):
        """分批向量化后顺序保持一致（batch=10 边界）。"""
        from app.config import settings
        from app.infra.embedding import embed_texts

        if not settings.api_key_configured:
            pytest.skip("DASHSCOPE_API_KEY 未配置，跳过真实 API 测试")
        texts = [f"顺序验证文本编号{i}号" for i in range(11)]  # 跨 2 批
        vectors = embed_texts(texts)
        assert len(vectors) == 11
        # 相似文本与自身相似度应高于与不相关文本（冒烟校验向量有效性）
        from app.infra.embedding import embed_query

        v_a = embed_query("顺序验证文本编号3号")
        v_b = vectors[3]
        dot = sum(x * y for x, y in zip(v_a, v_b))
        assert dot > 0.99 * sum(x * x for x in v_a)  # 同文本向量应几乎相同
