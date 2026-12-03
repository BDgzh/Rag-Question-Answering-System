"""P5 性能测试脚本（真实计时，不编造数据）。

测量内容：
1. 不同大小文档（~5KB / ~50KB / ~200KB）的完整处理耗时（上传→ready）
2. 批量上传（10 × 10KB）总耗时
3. 不同 Top-K 下的检索耗时（各 5 次取均值）
4. 问答分阶段耗时：问题向量化 / 检索 / LLM / 端到端
5. 内存观测：连续检索/问答过程中进程 RSS 变化（psutil）

方法说明（如实记录进报告）：
- 进程内 TestClient 测量：FastAPI BackgroundTasks 在响应返回前同步执行，
  因此「上传接口调用耗时」≈ 完整流水线耗时（解析+切分+Embedding+Chroma 写入）。
- 检索耗时使用 /search 接口返回的 took_ms（服务端计时）。
- LLM 耗时 = 端到端问答耗时 − 检索服务耗时（近似，含持久化开销）。

运行方式：
    cd backend && .venv/Scripts/python.exe scripts/perf_test.py
产出：
    ../docs/perf_results.json（原始数据）——由报告生成步骤转写为 performance.md
"""
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

# 独立临时数据目录：不触碰真实 data/ 用户数据
_TMP = Path(tempfile.mkdtemp(prefix="rag_perf_"))
os.environ["DATA_DIR"] = str(_TMP)
os.environ["LOG_LEVEL"] = "WARNING"

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # D:/work/rag-kb
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # D:/work/rag-kb/backend

RESULTS: dict = {"environment": {}, "document_processing": [], "batch_upload": {},
                 "search_topk": {}, "qa_breakdown": [], "memory": {}}


def _log(msg: str) -> None:
    print(f"[perf] {msg}", flush=True)


def _kb_text(kb_id: int, seed: int, sentences: int) -> str:
    """确定性中文文本（可重复生成）。"""
    parts = []
    for i in range(sentences):
        parts.append(
            f"知识条目{kb_id}-{seed}-{i}：检索增强生成先把文档切分为语义完整的文本块，"
            "再用向量模型把文本块编码为高维向量存入向量数据库，查询时把用户问题同样编码，"
            "用相似度检索出最相关的若干文本块作为上下文交给大模型生成回答。"
        )
    return "。".join(parts)


def main() -> None:
    import psutil
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.infra.embedding import embed_query
    from app.infra.llm_client import chat as llm_chat
    from app.main import app
    from app.services import retrieval

    proc = psutil.Process()
    results_env = {
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()} {platform.version()}",
        "cpu_cores": psutil.cpu_count(logical=True),
        "cpu_model": platform.processor(),
        "llm_model": settings.LLM_MODEL,
        "embedding_model": settings.EMBEDDING_MODEL,
        "embedding_dim": settings.EMBEDDING_DIM,
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "measurement_method": "进程内 TestClient（BackgroundTasks 同步执行，上传耗时≈完整流水线耗时）",
        "data_dir": str(_TMP),
    }
    RESULTS["environment"] = results_env
    _log(f"环境: {results_env['os']} | Python {results_env['python']} | {results_env['cpu_cores']} 核")
    if not settings.api_key_configured:
        _log("!! DASHSCOPE_API_KEY 未配置，无法进行真实 API 性能测试")
        sys.exit(1)

    rss_start = proc.memory_info().rss / 1024 / 1024
    _log(f"起始 RSS: {rss_start:.1f} MB")

    with TestClient(app) as client:
        # ---------- ① 不同大小文档处理 ----------
        sizes = [("small_5KB", 9), ("medium_50KB", 88), ("large_200KB", 350)]
        kb_id = client.post("/api/kbs", json={"name": "perf-主库"}).json()["id"]
        for label, sentences in sizes:
            text = _kb_text(kb_id, 0, sentences)
            size_kb = len(text.encode("utf-8")) / 1024
            t0 = time.perf_counter()
            resp = client.post(f"/api/kbs/{kb_id}/documents",
                               files={"file": (f"{label}.txt", text.encode(), "text/plain")})
            doc_id = resp.json()["id"]
            for _ in range(1200):
                doc = client.get(f"/api/kbs/{kb_id}/documents/{doc_id}").json()
                if doc["status"] in ("ready", "failed"):
                    break
                time.sleep(0.2)
            took = time.perf_counter() - t0
            assert doc["status"] == "ready", doc["error_message"]
            RESULTS["document_processing"].append({
                "label": label, "size_kb": round(size_kb, 1),
                "chunks": doc["chunk_count"], "took_s": round(took, 2),
                "kb_per_s": round(size_kb / took, 1),
            })
            _log(f"{label}: {size_kb:.1f}KB → {doc['chunk_count']} chunks, {took:.2f}s")

        # ---------- ② 批量上传（10 × 10KB，逐个上传接口调用） ----------
        t0 = time.perf_counter()
        batch_ids = []
        for i in range(10):
            text = _kb_text(kb_id, 100 + i, 18)
            resp = client.post(f"/api/kbs/{kb_id}/documents",
                               files={"file": (f"batch_{i}.txt", text.encode(), "text/plain")})
            batch_ids.append(resp.json()["id"])
        all_ready = True
        for did in batch_ids:
            for _ in range(1200):
                d = client.get(f"/api/kbs/{kb_id}/documents/{did}").json()
                if d["status"] in ("ready", "failed"):
                    break
                time.sleep(0.2)
            all_ready &= d["status"] == "ready"
        took_batch = time.perf_counter() - t0
        RESULTS["batch_upload"] = {"docs": 10, "per_doc_kb": round(len(_kb_text(kb_id, 100, 18).encode()) / 1024, 1),
                                   "total_took_s": round(took_batch, 2), "all_ready": all_ready}
        _log(f"批量上传 10 docs: {took_batch:.2f}s, all_ready={all_ready}")

        # ---------- ③ 不同 Top-K 检索耗时 ----------
        query = "检索增强生成的文本块是如何编码和存储的"
        for k in [1, 5, 10, 20, 50]:
            times = []
            hits = []
            for _ in range(5):
                r = client.post(f"/api/kbs/{kb_id}/search", json={"query": query, "top_k": k}).json()
                times.append(r["took_ms"])
                hits.append(len(r["results"]))
            RESULTS["search_topk"][str(k)] = {
                "avg_ms": round(statistics.mean(times), 1),
                "min_ms": round(min(times), 1),
                "max_ms": round(max(times), 1),
                "avg_hits": round(statistics.mean(hits), 1),
            }
            _log(f"top_k={k}: avg {statistics.mean(times):.1f}ms")

        # ---------- ④ 问答分阶段耗时（3 问，真实 LLM） ----------
        questions = [
            "检索增强生成是怎么缓解大模型幻觉问题的",
            "向量数据库在 RAG 流程中承担什么职责",
            "文档被切分成文本块之后会经历哪些处理步骤",
        ]
        for q in questions:
            t_e0 = time.perf_counter()
            embed_query(q)
            t_embed = (time.perf_counter() - t_e0) * 1000

            from app.database import SessionLocal
            t_s0 = time.perf_counter()
            db = SessionLocal()
            try:
                search_res = retrieval.search(db, kb_id, q, top_k=5)
            finally:
                db.close()
            t_search = (time.perf_counter() - t_s0) * 1000

            t_q0 = time.perf_counter()
            resp = client.post(f"/api/kbs/{kb_id}/chat", json={"question": q}).json()
            t_qa = (time.perf_counter() - t_q0) * 1000
            assert resp["evidence_used"], q
            RESULTS["qa_breakdown"].append({
                "question": q, "embed_ms": round(t_embed, 1), "search_ms": round(t_search, 1),
                "qa_total_ms": round(t_qa, 1), "llm_approx_ms": round(t_qa - t_search, 1),
                "top_similarity": resp["sources"][0]["similarity"] if resp["sources"] else None,
            })
            _log(f"问答: embed {t_embed:.0f}ms / search {t_search:.0f}ms / 端到端 {t_qa:.0f}ms | {q[:20]}")

        # ---------- ⑤ 内存观测：60 次检索 + 5 次问答 ----------
        rss_samples = [rss_start]
        for i in range(60):
            client.post(f"/api/kbs/{kb_id}/search", json={"query": f"内存观测第{i}轮检索问题"})
            if i % 10 == 0:
                rss_samples.append(proc.memory_info().rss / 1024 / 1024)
        for i in range(5):
            client.post(f"/api/kbs/{kb_id}/chat", json={"question": f"内存观测第{i}轮问答问题"})
            rss_samples.append(proc.memory_info().rss / 1024 / 1024)
        rss_end = proc.memory_info().rss / 1024 / 1024
        RESULTS["memory"] = {
            "rss_start_mb": round(rss_start, 1), "rss_end_mb": round(rss_end, 1),
            "rss_min_mb": round(min(rss_samples), 1), "rss_max_mb": round(max(rss_samples), 1),
            "growth_mb": round(rss_end - rss_start, 1),
            "note": "60 次检索 + 5 次问答过程中的 RSS 采样；SQLite/Chroma 连接均为进程内复用",
        }
        _log(f"内存: {rss_start:.1f}MB → {rss_end:.1f}MB (增长 {rss_end - rss_start:.1f}MB)")

    # 清理临时目录（测试自产数据，非用户数据）
    import shutil

    shutil.rmtree(_TMP, ignore_errors=True)
    _log(f"临时目录已清理: {_TMP}")

    out = PROJECT_ROOT / "docs" / "perf_results.json"
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    _log(f"原始结果已写入: {out}")


if __name__ == "__main__":
    main()
