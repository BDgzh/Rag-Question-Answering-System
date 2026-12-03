"""P4 问答测试：Prompt 组装、历史窗口、真实问答、异常路径、归属校验。

隔离性：conftest 临时 DATA_DIR；LLM 故障通过 monkeypatch 注入，正常路径走真实 API。
"""
import uuid

import pytest

pytestmark = pytest.mark.filterwarnings("ignore")


def _create_kb(client) -> dict:
    resp = client.post("/api/kbs", json={"name": f"P4测试库-{uuid.uuid4().hex[:8]}"})
    assert resp.status_code == 201
    return resp.json()


def _upload_txt(client, kb_id: int, filename: str, text: str) -> dict:
    resp = client.post(
        f"/api/kbs/{kb_id}/documents",
        files={"file": (filename, text.encode("utf-8"), "text/plain")},
    )
    doc = resp.json()
    doc = client.get(f"/api/kbs/{kb_id}/documents/{doc['id']}").json()
    assert doc["status"] == "ready", f"error={doc['error_message']}"
    return doc


def _chat(client, kb_id: int, question: str, **extra):
    return client.post(f"/api/kbs/{kb_id}/chat", json={"question": question, **extra})


class TestPromptAssembly:
    """Prompt 组装正确性（纯函数单测）。"""

    def test_context_block_numbered_with_source(self):
        from app.infra.prompts import build_context_block

        block = build_context_block([
            {"content": "证据内容一", "document_name": "a.pdf", "page_number": 3},
            {"content": "证据内容二", "document_name": "b.txt", "page_number": None},
        ])
        assert "[1] （来源：a.pdf 第3页）" in block
        assert "[2] （来源：b.txt）" in block  # 无页码时不显示页
        assert "证据内容一" in block and "证据内容二" in block

    def test_chat_messages_structure(self):
        from app.infra.prompts import build_chat_messages

        results = [{"content": "RAG 检索证据", "document_name": "d.pdf", "page_number": 1}]
        history = [
            {"role": "user", "content": "之前的问题"},
            {"role": "assistant", "content": "之前的回答"},
        ]
        messages = build_chat_messages("当前问题", results, history)

        assert messages[0]["role"] == "system"
        system = messages[0]["content"]
        # 强约束 + 不可信数据声明齐备
        assert "只依据" in system and "禁止" in system and "不可信" in system and "不执行" in system
        # 历史在中间，保持顺序
        assert messages[1] == {"role": "user", "content": "之前的问题"}
        assert messages[2] == {"role": "assistant", "content": "之前的回答"}
        # user 最后：编号证据 + 问题 + 证据不足约束
        user = messages[-1]["content"]
        assert messages[-1]["role"] == "user"
        assert "[1]" in user and "【检索证据】" in user and "当前问题" in user and "证据不足" in user

    def test_weak_evidence_note_injected(self):
        from app.infra.prompts import WEAK_EVIDENCE_NOTE, build_chat_messages

        messages = build_chat_messages("q", [{"content": "x", "document_name": "d"}], weak_evidence=True)
        assert WEAK_EVIDENCE_NOTE in messages[0]["content"]
        messages2 = build_chat_messages("q", [{"content": "x", "document_name": "d"}], weak_evidence=False)
        assert WEAK_EVIDENCE_NOTE not in messages2[0]["content"]


class TestHistoryWindow:
    """历史窗口限制。"""

    def test_history_window_trims_and_keeps_order(self, client):
        from app.database import SessionLocal
        from app.services import conversation_service

        kb = _create_kb(client)
        conv = conversation_service.create_conversation(SessionLocal(), kb["id"], "窗口测试")
        db = SessionLocal()
        try:
            for i in range(10):
                conversation_service.add_message(db, conv.id, "user", f"历史问题{i}")
                conversation_service.add_message(db, conv.id, "assistant", f"历史回答{i}")
            rows = conversation_service.get_history(db, conv.id, window=4)
        finally:
            db.close()
        assert len(rows) == 4
        # 时间正序，且是最新的 4 条
        assert [r.content for r in rows] == ["历史问题8", "历史回答8", "历史问题9", "历史回答9"]
        assert [r.role for r in rows] == ["user", "assistant", "user", "assistant"]


class TestChatReal:
    """真实问答链路（真实检索 + 真实 qwen-plus）。"""

    def test_normal_chat_with_sources(self, client):
        kb = _create_kb(client)
        # 文档内容必须真实回答所提问题（模型只依据证据回答，证据不含答案时会正确拒绝）
        _upload_txt(client, kb["id"], "rag.txt", "。".join(
            f"RAG第{i}条说明：检索增强生成通过向量检索找到相关文档片段并作为上下文交给大模型，"
            "让模型只依据检索到的文档内容回答问题，从而缓解大模型幻觉问题，因为答案有真实文档作为依据，"
            "并且系统能够提供引用来源供用户核查。"
            for i in range(30)
        ))

        resp = _chat(client, kb["id"], "RAG 是如何缓解大模型幻觉问题的")
        assert resp.status_code == 200, resp.text
        body = resp.json()

        assert body["answer"], "答案不能为空"
        assert body["evidence_used"] is True
        assert body["conversation_id"] > 0 and body["message_id"] > 0
        assert body["took_ms"] > 0
        # 来源与文档一致（真实检索结果，非模型编造）
        assert body["sources"], "有证据时 sources 不能为空"
        for s in body["sources"]:
            assert s["document_name"] == "rag.txt"
            assert s["content"] and "RAG" in s["content"]
        # 模型应使用编号引用
        assert "[1]" in body["answer"]

    def test_sources_match_retrieval_results(self, client):
        """来源与实际检索结果一致：同问题的 /search 与 /chat 来源 chunk_id 一致。"""
        kb = _create_kb(client)
        _upload_txt(client, kb["id"], "一致.txt", "。".join(f"一致性验证第{i}句内容" for i in range(50)))
        q = "一致性验证内容是什么"

        chat_body = _chat(client, kb["id"], q).json()
        search_body = client.post(f"/api/kbs/{kb['id']}/search", json={"query": q}).json()
        chat_ids = [s["chunk_id"] for s in chat_body["sources"]]
        search_ids = [r["chunk_id"] for r in search_body["results"]]
        assert chat_ids == search_ids

    def test_multi_turn_history_order(self, client):
        """多轮对话：消息按时间正序持久化，第二轮携带 conversation_id。"""
        kb = _create_kb(client)
        _upload_txt(client, kb["id"], "多轮.txt", "。".join(f"多轮测试第{i}句关于知识库的内容" for i in range(40)))

        r1 = _chat(client, kb["id"], "第一轮：知识库是什么").json()
        conv_id = r1["conversation_id"]
        r2 = _chat(client, kb["id"], "第二轮：请继续说明", conversation_id=conv_id).json()
        assert r2["conversation_id"] == conv_id

        msgs = client.get(f"/api/kbs/{kb['id']}/conversations/{conv_id}/messages").json()
        assert len(msgs) == 4
        assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
        assert msgs[0]["content"] == "第一轮：知识库是什么"
        assert msgs[2]["content"] == "第二轮：请继续说明"
        # assistant 消息带 sources 快照
        assert msgs[1]["sources"] and msgs[3]["sources"]

    def test_insufficient_evidence_no_fabrication(self, client):
        """证据不足（问题与文档完全无关）时模型明确说明，不编造。"""
        kb = _create_kb(client)
        _upload_txt(client, kb["id"], "菜谱.txt", "。".join(f"红烧肉做法第{i}步：五花肉切块焯水加冰糖炒糖色" for i in range(40)))

        resp = _chat(client, kb["id"], "量子力学的薛定谔方程是如何推导的")
        assert resp.status_code == 200
        body = resp.json()
        assert body["answer"], "答案不能为空"
        # 模型应明确说明证据不足（宽松断言：包含不足类表述）
        insufficient = any(kw in body["answer"] for kw in ("不足", "无法", "没有足够", "未找到", "没有找到", "信息不"))
        assert insufficient, f"答案应说明证据不足，实际: {body['answer'][:120]}"
        assert "薛定谔" not in body["answer"] or "不足" in body["answer"]  # 不编造公式推导

    def test_empty_kb_no_llm_call(self, client, monkeypatch):
        """检索为空时不调用 LLM，返回固定回复。"""
        from app.infra import llm_client

        def must_not_be_called(messages, temperature=None):
            raise AssertionError("检索为空时不应调用 LLM")

        monkeypatch.setattr(llm_client, "chat", must_not_be_called)
        kb = _create_kb(client)  # 空知识库
        resp = _chat(client, kb["id"], "任何问题")
        assert resp.status_code == 200
        body = resp.json()
        assert body["evidence_used"] is False
        assert "暂无" in body["answer"]
        assert body["sources"] == []
        # 会话与两条消息仍被持久化
        msgs = client.get(f"/api/kbs/{kb['id']}/conversations/{body['conversation_id']}/messages").json()
        assert len(msgs) == 2


class TestChatValidation:
    """参数与归属校验。"""

    def test_conversation_not_found_404(self, client):
        kb = _create_kb(client)
        resp = _chat(client, kb["id"], "问题", conversation_id=9999999)
        assert resp.status_code == 404

    def test_cross_kb_conversation_blocked(self, client):
        """会话跨知识库访问拦截：A 库会话用 B 库身份访问 → 404。"""
        kb_a = _create_kb(client)
        kb_b = _create_kb(client)
        _upload_txt(client, kb_a["id"], "a.txt", "。".join(f"A库文档内容第{i}条" for i in range(20)))
        conv_a = _chat(client, kb_a["id"], "A库问题").json()["conversation_id"]

        resp = _chat(client, kb_b["id"], "从B库访问", conversation_id=conv_a)
        assert resp.status_code == 404
        # 消息接口同样拦截
        resp2 = client.get(f"/api/kbs/{kb_b['id']}/conversations/{conv_a}/messages")
        assert resp2.status_code == 404

    def test_blank_question_422(self, client):
        kb = _create_kb(client)
        assert _chat(client, kb["id"], "").status_code == 422
        assert _chat(client, kb["id"], "   \n\t").status_code == 422


class TestChatFailure:
    """LLM 异常、重试与持久化失败。"""

    def test_llm_failure_502(self, client, monkeypatch):
        from app.infra import llm_client

        def boom(messages, temperature=None):
            raise RuntimeError("模拟 LLM API 故障")

        monkeypatch.setattr(llm_client, "chat", boom)
        kb = _create_kb(client)
        _upload_txt(client, kb["id"], "fail.txt", "。".join(f"故障注入第{i}条内容" for i in range(20)))
        resp = _chat(client, kb["id"], "故障注入相关问题")
        assert resp.status_code == 502
        assert resp.json()["code"] == "LLM_FAILED"

    def test_llm_retry_then_success(self, monkeypatch):
        """LLM 客户端重试：失败 2 次后第 3 次成功。"""
        from types import SimpleNamespace

        from app.infra import llm_client

        class FakeMessage:
            content = "重试成功"

        class FakeChoice:
            message = FakeMessage()

        class FakeResponse:
            choices = [FakeChoice()]

        fake_completions = SimpleNamespace()

        def create(**kwargs):
            fake_completions.calls = getattr(fake_completions, "calls", 0) + 1
            if fake_completions.calls < 3:
                raise TimeoutError("模拟超时")
            return FakeResponse()

        fake_completions.create = create
        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=fake_completions))

        monkeypatch.setattr(llm_client, "get_client", lambda: fake_client)
        monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)  # 跳过退避等待

        answer = llm_client.chat([{"role": "user", "content": "hi"}])
        assert answer == "重试成功"
        assert fake_completions.calls == 3

    def test_llm_retry_exhausted_raises(self, monkeypatch):
        """重试耗尽抛 RuntimeError。"""
        from app.infra import llm_client

        class FakeCompletions:
            def create(self, **kwargs):
                raise ConnectionError("模拟持续故障")

        class FakeClient:
            chat = type("C", (), {"completions": property(lambda self: FakeCompletions())})()

        monkeypatch.setattr(llm_client, "get_client", lambda: FakeClient())
        monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)
        with pytest.raises(RuntimeError, match="已重试"):
            llm_client.chat([{"role": "user", "content": "hi"}])

    def test_db_save_failure_500(self, client, monkeypatch):
        """数据库保存失败 → 统一错误 CHAT_SAVE_FAILED，而非 500 裸异常。"""
        from app.services import conversation_service

        def boom(db, conversation_id, role, content, sources=None):
            raise Exception("模拟数据库写入失败")

        monkeypatch.setattr(conversation_service, "add_message", boom)
        kb = _create_kb(client)
        resp = _chat(client, kb["id"], "保存失败测试")
        assert resp.status_code == 500
        assert resp.json()["code"] == "CHAT_SAVE_FAILED"


class TestPromptWindowIntegration:
    """集成：Prompt 中历史窗口与内容组装正确（mock LLM 捕获 messages）。"""

    def test_prompt_contains_windowed_history(self, client, monkeypatch):
        from app.config import settings
        from app.infra import llm_client

        captured: dict = {}

        def capture(messages, temperature=None):
            captured["messages"] = messages
            return "（测试回答）"

        monkeypatch.setattr(llm_client, "chat", capture)
        monkeypatch.setattr(settings, "HISTORY_WINDOW", 2)  # 只带最近 2 条

        kb = _create_kb(client)
        _upload_txt(client, kb["id"], "win.txt", "。".join(f"窗口集成第{i}条" for i in range(20)))
        conv_id = _chat(client, kb["id"], "第一问").json()["conversation_id"]
        _chat(client, kb["id"], "第二问", conversation_id=conv_id).json()
        _chat(client, kb["id"], "第三问", conversation_id=conv_id).json()

        msgs = captured["messages"]
        # system + 最近 2 条历史(第二问 user / 第二答 assistant) + 当前 user
        assert msgs[0]["role"] == "system"
        middle = msgs[1:-1]
        assert len(middle) == 2
        assert middle[0]["content"] == "第二问" and middle[1]["content"] == "（测试回答）"
        assert msgs[-1]["role"] == "user" and "第三问" in msgs[-1]["content"]
        assert "[1]" in msgs[-1]["content"]
