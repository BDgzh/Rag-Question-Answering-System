"""RAG 问答服务（模块 9+10 编排）：检索 → Prompt 组装 → LLM → 持久化。

上下文不足判断（三层，不只靠阈值）：
1. 检索为空 → 不调用 LLM，固定回复（绝不编造）；
2. top similarity < EVIDENCE_MIN_SIMILARITY → system 注入"证据较弱"提醒；
3. Prompt 强约束（只依据证据、不足明说、检索数据不可信）+ 低 temperature。

sources 快照永远来自真实检索结果，与模型输出无关（杜绝编造来源）。
"""
import logging
import time

from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import AppException
from app.infra import llm_client
from app.infra.prompts import NO_EVIDENCE_ANSWER, build_chat_messages, build_history_messages
from app.models.conversation import Conversation
from app.models.message import Message
from app.services import conversation_service, retrieval

logger = logging.getLogger(__name__)


def _save_message_safe(
    db: Session, conversation_id: int, role: str, content: str, sources: list | None = None
) -> Message:
    """消息持久化。失败时回滚并抛统一错误（调用方保证答案不静默丢失）。"""
    try:
        return conversation_service.add_message(db, conversation_id, role, content, sources)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.exception("消息保存失败: conversation=%s role=%s", conversation_id, role)
        raise AppException("CHAT_SAVE_FAILED", "对话保存失败，请重试", http_status=500) from e


def chat(
    db: Session,
    kb_id: int,
    question: str,
    conversation_id: int | None = None,
    top_k: int | None = None,
) -> dict:
    """RAG 问答主入口。

    返回 {answer, sources, conversation_id, message_id, took_ms, evidence_used}。
    """
    started = time.perf_counter()
    question = question.strip()

    # ① 会话：指定 id 则校验存在与归属；否则新建（标题取问题前 20 字）
    if conversation_id is not None:
        conv = conversation_service.get_conversation_or_404(db, kb_id, conversation_id)
    else:
        conv = conversation_service.create_conversation(db, kb_id, question)

    # ② 读取历史（必须在保存当前 user 消息之前：当前问题由 Prompt 的【问题】部分承载）
    history_rows = conversation_service.get_history(db, conv.id)
    history = build_history_messages(history_rows)

    # ③ 保存用户消息
    _save_message_safe(db, conv.id, "user", question)

    # ④ P3 检索服务（同一套向量空间与来源组装）
    try:
        search_result = retrieval.search(db, kb_id, question, top_k=top_k)
    except AppException:
        raise  # 检索层错误（如 Embedding 502）直接透传
    results = search_result["results"]

    # ⑤ 上下文不足判断
    if not results:
        # 检索为空：不调用 LLM，固定回复（省调用且绝不编造）
        answer = NO_EVIDENCE_ANSWER
        evidence_used = False
    else:
        top_sim = results[0].get("similarity")
        weak = top_sim is not None and top_sim < settings.EVIDENCE_MIN_SIMILARITY
        # ⑥ 组装 Prompt：历史窗口 + 编号证据 + 强约束
        messages = build_chat_messages(question, results, history, weak_evidence=weak)

        # ⑦ 调用 LLM（失败抛 RuntimeError → 统一 502）
        try:
            answer = llm_client.chat(messages)
        except RuntimeError as e:
            logger.error("问答 LLM 调用失败: kb=%s err=%s", kb_id, e)
            raise AppException("LLM_FAILED", "回答生成失败，请稍后重试或检查模型 API 配置", http_status=502) from e
        evidence_used = True

    # ⑧ 保存 assistant 消息（sources = 真实检索结果快照）
    assistant_msg = _save_message_safe(db, conv.id, "assistant", answer, sources=results)

    took_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info(
        "问答完成: kb=%s conv=%s evidence=%s sources=%d took=%.0fms",
        kb_id, conv.id, evidence_used, len(results), took_ms,
    )
    return {
        "answer": answer,
        "sources": results,
        "conversation_id": conv.id,
        "message_id": assistant_msg.id,
        "evidence_used": evidence_used,
        "took_ms": took_ms,
    }
