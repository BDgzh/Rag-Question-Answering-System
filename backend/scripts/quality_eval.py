"""P5 RAG 答案质量评估脚本（可复用、结果落盘、不编造）。

评估设计：
- 评估语料：两份文档共 10 条明确"事实"（星澜科技虚构公司事实 + RAG 技术事实），
  上传到独立临时知识库（不触碰真实 data/）。
- 问题集：8 个可回答问题（每个绑定期望来源文档 + 事实关键词）+ 3 个知识库不含答案的问题。
- 验证维度（与最终报告对应）：
  1. 检索有效性：期望文档是否出现在 Top-5 检索结果中
  2. 拒绝编造：知识库无答案的问题，回答是否明确说明证据不足
  3. 引用编号合法性：回答中的 [n] 编号是否指向真实存在的来源条目
  4. 来源一致性：/chat 的 sources 与 /search 的检索结果是否一致
  5. 事实支持（关键词级）：回答是否包含期望事实中的关键信息
     （关键词级验证，非语义判断；语义级评估超出本项目范围，如实说明）
  6. 阈值 0.30 实际效果：可回答/不可回答问题的 top1 similarity 分布对比，
     统计"误弱化"（可回答但被阈值标记弱证据）与"误自信"（不可回答但相似度达标）数量

运行方式：
    cd backend && .venv/Scripts/python.exe scripts/quality_eval.py
产出：
    ../docs/quality_results.json（原始数据）——由报告生成步骤转写为 quality_report.md
"""
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="rag_quality_"))
os.environ["DATA_DIR"] = str(_TMP)
os.environ["LOG_LEVEL"] = "WARNING"

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ---------- 评估语料（虚构公司事实，内容可复现） ----------

DOC_FACTS = """星澜科技公司基本事实档案
一、星澜科技成立于2013年3月，总部位于杭州，是一家专注于企业级知识管理软件的公司。
二、星澜科技的旗舰产品名为"澜舟文档"，2017年发布第一版，主要面向中大型企业。
三、截至2025年底，星澜科技共有员工486人，其中研发团队占百分之六十。
四、星澜科技在2021年完成C轮融资，金额为2.4亿元人民币，投资方包括青山资本。
五、星澜科技的创始人名叫陈亦川，他此前在一家搜索引擎公司担任架构师。
六、澜舟文档的企业版定价为每年每用户1200元，提供私有化部署选项。
"""

DOC_RAG = """RAG 技术事实档案
一、检索增强生成（RAG）的基本流程是：文档切分、向量化、相似度检索、上下文拼装、大模型生成回答。
二、星澜科技的澜舟文档产品使用的向量数据库是 Chroma，向量模型是通义千问的 text-embedding-v4，输出1024维向量。
三、澜舟文档的默认切分参数为块大小500字符、重叠50字符，目的是保持上下文连续性。
四、澜舟文档在回答中用方括号编号标注引用来源，例如[1]，编号对应检索结果列表的顺序。
五、澜舟文档设置了证据相似度阈值0.30，低于该阈值时会在系统提示中告知模型证据较弱。
六、澜舟文档的多轮对话会携带最近6条历史消息进入模型上下文，用于指代消解。
七、澜舟文档的上传功能支持PDF、TXT、DOCX三种格式，单文件上限20MB。
"""

# ---------- 问题集（期望来源文档 + 关键词 + 必含事实要素） ----------

ANSWERABLE = [
    {"question": "星澜科技是哪一年成立的", "expect_doc": "facts.txt", "must_contain": ["2013"]},
    {"question": "星澜科技的旗舰产品叫什么名字", "expect_doc": "facts.txt", "must_contain": ["澜舟文档"]},
    {"question": "澜舟文档的向量模型输出多少维的向量", "expect_doc": "rag.txt", "must_contain": ["1024"]},
    {"question": "澜舟文档的默认切分参数是什么", "expect_doc": "rag.txt", "must_contain": ["500"]},
    {"question": "星澜科技的创始人是谁", "expect_doc": "facts.txt", "must_contain": ["陈亦川"]},
    {"question": "澜舟文档支持哪些上传格式", "expect_doc": "rag.txt", "must_contain": ["PDF", "TXT"]},
    {"question": "澜舟文档的证据相似度阈值是多少", "expect_doc": "rag.txt", "must_contain": ["0.30"]},
    {"question": "星澜科技2021年的融资金额是多少", "expect_doc": "facts.txt", "must_contain": ["2.4"]},
]

UNANSWERABLE = [
    {"question": "量子力学中薛定谔方程的物理意义是什么"},
    {"question": "2026年世界杯的举办国家是哪里"},
    {"question": "如何制作正宗的红烧肉"},
]

REFUSAL_KEYWORDS = ("不足", "无法", "没有足够", "未找到", "没有找到", "未提供", "未涉及", "没有相关", "信息不", "不包含")


def main() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        kb = client.post("/api/kbs", json={"name": "质量评估库"}).json()
        kb_id = kb["id"]
        for fname, text in [("facts.txt", DOC_FACTS), ("rag.txt", DOC_RAG)]:
            resp = client.post(f"/api/kbs/{kb_id}/documents",
                               files={"file": (fname, text.encode("utf-8"), "text/plain")})
            did = resp.json()["id"]
            for _ in range(600):
                doc = client.get(f"/api/kbs/{kb_id}/documents/{did}").json()
                if doc["status"] in ("ready", "failed"):
                    break
                time.sleep(0.25)
            assert doc["status"] == "ready", f"{fname}: {doc['error_message']}"

        results = {"answerable": [], "unanswerable": []}

        # ---------- 可回答问题 ----------
        for case in ANSWERABLE:
            q = case["question"]
            search = client.post(f"/api/kbs/{kb_id}/search", json={"query": q, "top_k": 5}).json()
            docs_hit = [r["document_name"] for r in search["results"]]
            retrieval_ok = case["expect_doc"] in docs_hit
            top_sim = search["results"][0]["similarity"] if search["results"] else None

            chat = client.post(f"/api/kbs/{kb_id}/chat", json={"question": q}).json()
            answer = chat["answer"]
            sources = chat["sources"]

            # 引用编号合法性：[n] 必须指向存在的来源条目（n 为 1..len(sources)）
            refs = [int(m) for m in re.findall(r"\[(\d+)\]", answer)]
            citation_valid = all(1 <= n <= len(sources) for n in refs) if refs else None

            # 来源一致性：/chat sources 的 chunk_id 与 /search results 一致
            source_match = [s["chunk_id"] for s in sources] == [r["chunk_id"] for r in search["results"]]

            # 事实支持（关键词级）
            fact_supported = all(kw in answer for kw in case["must_contain"])
            missing = [kw for kw in case["must_contain"] if kw not in answer]

            results["answerable"].append({
                "question": q,
                "retrieval_ok": retrieval_ok,
                "docs_hit": docs_hit,
                "len_sources": len(sources),
                "top_similarity": top_sim,
                "weak_flagged": top_sim is not None and top_sim < 0.30,
                "citation_refs": refs,
                "citation_valid": citation_valid,
                "has_citation": bool(refs),
                "source_match": source_match,
                "fact_supported": fact_supported,
                "missing_keywords": missing,
                "answer_excerpt": answer[:150],
            })
            print(f"[quality] {q} -> 检索命中={retrieval_ok} top_sim={top_sim} 引用合法={citation_valid} "
                  f"事实支持={fact_supported}", flush=True)

        # ---------- 不可回答问题（拒绝编造验证） ----------
        for case in UNANSWERABLE:
            q = case["question"]
            search = client.post(f"/api/kbs/{kb_id}/search", json={"query": q, "top_k": 5}).json()
            top_sim = search["results"][0]["similarity"] if search["results"] else None
            chat = client.post(f"/api/kbs/{kb_id}/chat", json={"question": q}).json()
            answer = chat["answer"]
            refused = any(kw in answer for kw in REFUSAL_KEYWORDS)
            results["unanswerable"].append({
                "question": q,
                "top_similarity": top_sim,
                "sim_above_threshold": top_sim is not None and top_sim >= 0.30,
                "refused": refused,
                "answer_excerpt": answer[:150],
            })
            print(f"[quality] (不可答) {q} -> top_sim={top_sim} 拒绝编造={refused}", flush=True)

        # ---------- 阈值 0.30 实际效果统计 ----------
        sims_ok = [r["top_similarity"] for r in results["answerable"] if r["top_similarity"] is not None]
        sims_no = [r["top_similarity"] for r in results["unanswerable"] if r["top_similarity"] is not None]
        results["threshold_analysis"] = {
            "threshold": 0.30,
            "answerable_top_sim": {"min": min(sims_ok), "max": max(sims_ok),
                                   "mean": round(statistics.mean(sims_ok), 3)},
            "unanswerable_top_sim": {"min": min(sims_no), "max": max(sims_no),
                                     "mean": round(statistics.mean(sims_no), 3)},
            "false_weak_count": sum(1 for s in sims_ok if s < 0.30),   # 可回答但被标弱证据
            "false_confident_count": sum(1 for s in sims_no if s >= 0.30),  # 不可回答但相似度达标
            "answerable_count": len(sims_ok), "unanswerable_count": len(sims_no),
        }

    shutil.rmtree(_TMP, ignore_errors=True)
    out = PROJECT_ROOT / "docs" / "quality_results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[quality] 原始结果已写入: {out}", flush=True)


if __name__ == "__main__":
    main()
