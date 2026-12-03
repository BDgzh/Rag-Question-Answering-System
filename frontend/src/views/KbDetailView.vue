<template>
  <div v-loading="loading">
    <!-- 知识库信息 -->
    <el-card class="mb">
      <template #header>
        <div class="card-header">
          <span>知识库：{{ kb.name || '...' }}</span>
          <div>
            <el-button size="small" @click="load">刷新</el-button>
            <el-button size="small" type="success" plain @click="$router.push('/chat')">去问答</el-button>
          </div>
        </div>
      </template>
      <el-descriptions v-if="kb.id" :column="3" size="small">
        <el-descriptions-item label="描述">{{ kb.description || '-' }}</el-descriptions-item>
        <el-descriptions-item label="文档数">{{ kb.document_count }}</el-descriptions-item>
        <el-descriptions-item label="向量模型">{{ kb.embedding_model }}</el-descriptions-item>
      </el-descriptions>
    </el-card>

    <!-- 文档管理 -->
    <el-card>
      <template #header>
        <div class="card-header">
          <span>文档管理</span>
          <el-upload
            :show-file-list="false"
            accept=".pdf,.txt,.docx"
            :http-request="handleUpload"
            :disabled="uploading"
          >
            <el-button type="primary" :loading="uploading">
              {{ uploading ? '上传中...' : '上传文档（PDF/TXT/DOCX）' }}
            </el-button>
          </el-upload>
        </div>
      </template>

      <el-table :data="docs" v-loading="docsLoading">
        <el-table-column prop="filename" label="文件名" min-width="200" show-overflow-tooltip />
        <el-table-column label="大小" width="110">
          <template #default="{ row }">{{ formatSize(row.file_size) }}</template>
        </el-table-column>
        <el-table-column prop="file_type" label="类型" width="80" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="chunk_count" label="块数" width="80" />
        <el-table-column label="上传时间" width="170">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-popconfirm
              :title="`删除文档「${row.filename}」？将同步清理文件与向量数据。`"
              confirm-button-text="删除"
              cancel-button-text="取消"
              @confirm="deleteDoc(row)"
            >
              <template #reference>
                <el-button size="small" type="danger">删除</el-button>
              </template>
            </el-popconfirm>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty description="暂无文档，点击右上角上传" :image-size="80" />
        </template>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import kbApi from '../api/kb'
import docApi from '../api/document'
import { useAppStore } from '../stores/app'

const route = useRoute()
const appStore = useAppStore()
const kbId = Number(route.params.id)

const kb = ref({})
const docs = ref([])
const loading = ref(false)
const docsLoading = ref(false)
const uploading = ref(false)

// 状态机展示映射
const STATUS_MAP = {
  pending: { text: '待处理', type: 'info' },
  processing: { text: '处理中', type: 'warning' },
  ready: { text: '已完成', type: 'success' },
  failed: { text: '失败', type: 'danger' },
}
const statusText = (s) => STATUS_MAP[s]?.text || s
const statusType = (s) => STATUS_MAP[s]?.type || 'info'

let pollTimer = null
// 存在 pending/processing 文档时自动轮询（P2 处理流水线上线后可见状态变化）
const needPoll = computed(() =>
  docs.value.some((d) => ['pending', 'processing'].includes(d.status))
)

function formatSize(n) {
  if (!n) return '-'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}
function formatTime(t) {
  return t ? new Date(t).toLocaleString('zh-CN') : '-'
}

async function load() {
  loading.value = true
  try {
    kb.value = await kbApi.get(kbId)
    await loadDocs()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

async function loadDocs() {
  docsLoading.value = true
  try {
    docs.value = await docApi.list(kbId)
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    docsLoading.value = false
  }
}

function startPolling() {
  pollTimer = setInterval(async () => {
    if (needPoll.value && !uploading.value) await loadDocs()
  }, 3000)
}

async function handleUpload({ file }) {
  uploading.value = true
  try {
    await docApi.upload(kbId, file)
    ElMessage.success('上传成功，已加入处理队列')
    await load()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    uploading.value = false
  }
}

async function deleteDoc(row) {
  try {
    const result = await docApi.remove(kbId, row.id)
    if (result && result.success === false) {
      ElMessage.warning(`${result.message}（失败记录: ${result.failure_ids.join(', ')}）`)
    } else {
      ElMessage.success('已删除')
    }
    await load()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

onMounted(() => {
  appStore.setCurrentKb(kbId) // 记录当前知识库，供问答页使用
  load()
  startPolling()
})
onBeforeUnmount(() => clearInterval(pollTimer))
</script>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
.mb { margin-bottom: 16px; }
</style>
