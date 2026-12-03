// 问答与会话 API（P4）
import client from './client'

export function chat(kbId, { question, conversationId = null, topK = null }) {
  return client.post(`/kbs/${kbId}/chat`, {
    question,
    conversation_id: conversationId,
    top_k: topK,
  })
}

export function listConversations(kbId) {
  return client.get(`/kbs/${kbId}/conversations`)
}

export function listMessages(kbId, conversationId) {
  return client.get(`/kbs/${kbId}/conversations/${conversationId}/messages`)
}
