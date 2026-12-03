<template>
  <el-card>
    <template #header>
      <div class="chat-header">
        <span>AI 问答（RAG，答案附引用来源）</span>
        <el-button type="primary" plain size="small" @click="newConversation" :disabled="sending">
          新建对话
        </el-button>
      </div>
    </template>

    <div class="chat-layout">
      <!-- 左侧：历史会话 -->
      <div class="conv-list">
        <div class="conv-title">历史对话</div>
        <div v-if="!kbId" class="conv-hint">请先从"知识库列表"选择一个知识库</div>
        <el-empty v-else-if="conversations.length === 0" description="暂无对话" :image-size="60" />
        <div
          v-for="c in conversations"
          :key="c.id"
          class="conv-item"
          :class="{ active: c.id === conversationId }"
          @click="loadConversation(c.id)"
        >
          <div class="conv-name">{{ c.title }}</div>
          <div class="conv-time">{{ formatTime(c.updated_at) }}</div>
        </div>
      </div>

      <!-- 右侧：消息区 -->
      <div class="chat-main">
        <el-alert v-if="!kbId" type="info" :closable="false" title="未选择知识库——请先进入知识库列表页选择" />
        <div ref="msgBox" class="msg-box">
          <el-empty v-if="messages.length === 0" description="开始提问，答案将附带引用来源" />
          <div v-for="(m, i) in messages" :key="i" class="msg" :class="m.role">
            <div class="bubble">
              <div class="content">{{ m.content }}</div>
              <!-- assistant 消息展示引用来源 -->
              <div v-if="m.role === 'assistant' && m.sources && m.sources.length" class="sources">
                <div class="sources-title">引用来源（{{ m.sources.length }}）：</div>
                <el-collapse>
                  <el-collapse-item
                    v-for="(s, si) in m.sources"
                    :key="si"
                    :title="`[${si + 1}] ${s.document_name || '未知文档'} · 第${s.page_number || '-'}页 · 相似度 ${s.similarity ?? '-'}`"
                  >
                    <div class="source-content">{{ s.content }}</div>
                  </el-collapse-item>
                </el-collapse>
              </div>
            </div>
          </div>
          <div v-if="sending" class="msg assistant"><div class="bubble">正在检索并生成回答…</div></div>
        </div>

        <div class="input-row">
          <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            placeholder="输入问题（Ctrl+Enter 发送）"
            :disabled="sending || !kbId"
            @keydown.ctrl.enter="send"
          />
          <el-button type="primary" :loading="sending" :disabled="!kbId || !question.trim()" @click="send">
            发送
          </el-button>
        </div>
      </div>
    </div>
  </el-card>
</template>

<script setup>
// 问答页（P4）：新建/继续对话、消息展示、来源折叠面板
import { nextTick, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { chat, listConversations, listMessages } from '../api/chat'
import { useAppStore } from '../stores/app'

const store = useAppStore()
const kbId = ref(null)
const conversationId = ref(null)
const conversations = ref([])
const messages = ref([])
const question = ref('')
const sending = ref(false)
const msgBox = ref(null)

function formatTime(t) {
  return t ? new Date(t).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
}

function scrollToBottom() {
  nextTick(() => {
    if (msgBox.value) msgBox.value.scrollTop = msgBox.value.scrollHeight
  })
}

async function refreshConversations() {
  if (!kbId.value) return
  try {
    conversations.value = await listConversations(kbId.value)
  } catch (e) {
    ElMessage.error(`加载会话失败: ${e.message}`)
  }
}

async function loadConversation(id) {
  conversationId.value = id
  try {
    messages.value = await listMessages(kbId.value, id)
    scrollToBottom()
  } catch (e) {
    ElMessage.error(`加载消息失败: ${e.message}`)
  }
}

function newConversation() {
  conversationId.value = null
  messages.value = []
}

async function send() {
  const q = question.value.trim()
  if (!q || sending.value || !kbId.value) return
  question.value = ''
  messages.value.push({ role: 'user', content: q })
  sending.value = true
  scrollToBottom()
  try {
    const resp = await chat(kbId.value, { question: q, conversationId: conversationId.value })
    conversationId.value = resp.conversation_id
    messages.value.push({ role: 'assistant', content: resp.answer, sources: resp.sources })
    refreshConversations()
    scrollToBottom()
  } catch (e) {
    messages.value.push({ role: 'assistant', content: `⚠️ 出错：${e.message}` })
    scrollToBottom()
  } finally {
    sending.value = false
  }
}

onMounted(() => {
  kbId.value = store.currentKbId
  refreshConversations()
})
</script>

<style scoped>
.chat-header { display: flex; justify-content: space-between; align-items: center; }
.chat-layout { display: flex; gap: 12px; height: 640px; }
.conv-list { width: 220px; border-right: 1px solid #ebeef5; overflow-y: auto; flex-shrink: 0; }
.conv-title { font-weight: 600; margin-bottom: 8px; color: #606266; }
.conv-hint { font-size: 12px; color: #909399; }
.conv-item { padding: 8px; border-radius: 6px; cursor: pointer; margin-bottom: 4px; }
.conv-item:hover { background: #f5f7fa; }
.conv-item.active { background: #ecf5ff; }
.conv-name { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-time { font-size: 11px; color: #c0c4cc; }
.chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.msg-box { flex: 1; overflow-y: auto; padding: 4px; }
.msg { display: flex; margin-bottom: 10px; }
.msg.user { justify-content: flex-end; }
.bubble { max-width: 82%; padding: 8px 12px; border-radius: 10px; background: #f4f4f5; font-size: 14px; line-height: 1.6; }
.msg.user .bubble { background: #409eff; color: #fff; }
.sources { margin-top: 8px; border-top: 1px dashed #dcdfe6; padding-top: 6px; }
.sources-title { font-size: 12px; color: #909399; margin-bottom: 4px; }
.source-content { font-size: 12px; color: #606266; white-space: pre-wrap; max-height: 160px; overflow-y: auto; }
.input-row { display: flex; gap: 8px; margin-top: 10px; align-items: flex-end; }
</style>
