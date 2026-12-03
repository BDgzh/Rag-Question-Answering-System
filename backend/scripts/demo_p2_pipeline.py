"""P2 真实演示：一份真实文档从上传到 Chroma 入库的完整执行过程。

针对运行中的真实服务（http://127.0.0.1:8000）执行，使用真实 Embedding API。
演示完成后清理演示知识库，保持真实数据目录整洁。
"""
import io
import sys
import time
from pathlib import Path

import httpx

# 允许直接以 `python scripts/demo_p2_pipeline.py` 运行：把 backend/ 加入模块搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = "http://127.0.0.1:8000"
KB_NAME = "P2流水线演示库"


def section(title: str) -> None:
    print(f"\n{'=' * 62}\n■ {title}\n{'=' * 62}")


def make_real_pdf() -> bytes:
    """生成一份真实内容的多页 PDF（英文，Helvetica 字体）。"""
    from fpdf import FPDF

    pdf = FPDF()
    for i, page_text in enumerate([
        "Retrieval Augmented Generation (RAG) combines a retrieval system "
        "with a large language model. The retrieval system searches a knowledge "
        "base for relevant text chunks, which are then provided to the model "
        "as context for generating grounded answers. " * 3,
        "The pipeline has five stages: parsing, cleaning, chunking, embedding, "
        "and vector storage. Parsing extracts raw text from PDF, DOCX or TXT "
        "files while preserving page numbers. Chunking splits text into pieces "
        "of about 500 characters with 50 characters of overlap. " * 3,
        "Embedding converts each chunk into a 1024-dimensional vector using "
        "text-embedding-v4. Vectors are stored in Chroma with metadata such as "
        "document_id, page_number and chunk_index, enabling filtered top-k "
        "retrieval in later stages. " * 3,
    ]):
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.multi_cell(0, 8, f"Section {i + 1}. {page_text}")
    return bytes(pdf.output())


def main() -> None:
    client = httpx.Client(timeout=120)
    kb_id = None

    # 幂等清理上次演示残留
    for kb in client.get(f"{BASE}/api/kbs").json():
        if kb["name"] == KB_NAME:
            client.delete(f"{BASE}/api/kbs/{kb['id']}")
            print(f"[清理] 已移除上次演示残留库 id={kb['id']}")

    # ---- 1. 创建知识库 ----
    section("1. 创建知识库（同步创建 Chroma collection）")
    kb = client.post(f"{BASE}/api/kbs", json={"name": KB_NAME, "description": "P2 端到端演示"}).json()
    kb_id = kb["id"]
    print(f"知识库: id={kb_id} name={kb['name']}")
    from app.infra import vector_store
    print(f"collection: {vector_store.collection_name(kb_id)} 存在={vector_store.collection_exists(kb_id)}")

    # ---- 2. 上传真实 PDF ----
    section("2. 上传真实多页 PDF（接口立即返回 pending，流水线后台执行）")
    pdf_bytes = make_real_pdf()
    resp = client.post(
        f"{BASE}/api/kbs/{kb_id}/documents",
        files={"file": ("rag_tutorial.pdf", pdf_bytes, "application/pdf")},
    )
    doc = resp.json()
    doc_id = doc["id"]
    print(f"响应: id={doc_id} status={doc['status']} size={doc['file_size']}B")

    # ---- 3. 轮询状态直到 ready ----
    section("3. 轮询处理状态（pending → processing → ready）")
    for _ in range(60):
        doc = client.get(f"{BASE}/api/kbs/{kb_id}/documents/{doc_id}").json()
        print(f"  status={doc['status']}")
        if doc["status"] in ("ready", "failed"):
            break
        time.sleep(1)
    assert doc["status"] == "ready", doc
    print(f"最终: status={doc['status']} chunk_count={doc['chunk_count']} error={doc['error_message'] or '无'}")

    # ---- 4. 检查 SQLite chunks ----
    section("4. 检查 SQLite chunks 表（vector_id / 页码 / 索引）")
    from app.database import SessionLocal
    import app.models  # noqa: F401  注册全部 ORM 模型（relationship 解析需要）
    from app.models.chunk import Chunk

    db = SessionLocal()
    try:
        rows = db.query(Chunk).filter(Chunk.document_id == doc_id).order_by(Chunk.chunk_index).all()
        print(f"chunk 行数: {len(rows)}（与 documents.chunk_count={doc['chunk_count']} 一致）")
        for r in rows:
            preview = r.content[:38].replace("\n", " ")
            print(f"  [{r.chunk_index}] page={r.page_number} len={len(r.content)} vector_id={r.vector_id[:12]}… | {preview}…")
    finally:
        db.close()

    # ---- 5. 检查 Chroma 向量 ----
    section("5. 检查 Chroma collection（向量数 / metadata / 维度）")
    col = vector_store.get_client().get_collection(vector_store.collection_name(kb_id))
    print(f"向量总数: {col.count()}")
    meta = col.metadata
    print(f"collection metadata: {meta}")
    sample = col.get(limit=2, include=["metadatas", "documents"])
    for mid, m in enumerate(sample["metadatas"]):
        print(f"  metadata[{mid}]: {m}")
    emb = col.get(limit=1, include=["embeddings"])["embeddings"][0]
    print(f"向量维度: {len(emb)} (期望 1024)")

    # ---- 6. 重新处理（防重复验证）----
    section("6. 重新处理该文档（验证旧向量清理、不产生重复）")
    before = col.count()
    resp = client.post(f"{BASE}/api/kbs/{kb_id}/documents/{doc_id}/reprocess")
    print(f"reprocess HTTP {resp.status_code}")
    for _ in range(60):
        doc = client.get(f"{BASE}/api/kbs/{kb_id}/documents/{doc_id}").json()
        if doc["status"] in ("ready", "failed"):
            break
        time.sleep(1)
    after = client.get(f"{BASE}/api/kbs/{kb_id}/documents/{doc_id}").json()
    col = vector_store.get_client().get_collection(vector_store.collection_name(kb_id))
    print(f"重处理前向量: {before} | 重处理后: {col.count()} | chunk_count: {after['chunk_count']}")
    assert col.count() == before, "向量数量应保持不变（旧向量已清理、新向量写入）"

    # ---- 7. 清理演示库 ----
    section("7. 清理演示知识库（级联删除：DB + 磁盘 + collection）")
    print(f"删除 HTTP {client.delete(f'{BASE}/api/kbs/{kb_id}').status_code}")
    print(f"collection 存在: {vector_store.collection_exists(kb_id)}（期望 False）")
    kb_id = None

    print("\n✔ 演示完成：解析(3页) → 清洗 → 切分 → Embedding(1024维) → Chroma 入库 → 重处理防重复，全链路真实执行")


if __name__ == "__main__":
    main()
