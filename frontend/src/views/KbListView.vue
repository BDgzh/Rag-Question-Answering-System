<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>知识库列表</span>
        <el-button type="primary" @click="openCreate">新建知识库</el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="kbs" @row-click="goDetail" class="clickable">
      <el-table-column prop="name" label="名称" min-width="160" />
      <el-table-column prop="description" label="描述" min-width="200" show-overflow-tooltip />
      <el-table-column prop="document_count" label="文档数" width="90" />
      <el-table-column prop="embedding_model" label="向量模型" width="160" />
      <el-table-column label="创建时间" width="170">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button size="small" @click.stop="openEdit(row)">编辑</el-button>
          <el-button size="small" type="danger" @click.stop="confirmDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 创建/编辑对话框 -->
    <el-dialog v-model="dialogVisible" :title="editing ? '编辑知识库' : '新建知识库'" width="440px">
      <el-form :model="form" label-width="70px">
        <el-form-item label="名称" required>
          <el-input v-model="form.name" maxlength="100" placeholder="知识库名称" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" maxlength="500" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import kbApi from '../api/kb'

const router = useRouter()
const kbs = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editing = ref(null) // null=新建，否则为待编辑的 KB
const saving = ref(false)
const form = ref({ name: '', description: '' })

function formatTime(t) {
  return t ? new Date(t).toLocaleString('zh-CN') : '-'
}

async function load() {
  loading.value = true
  try {
    kbs.value = await kbApi.list()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = null
  form.value = { name: '', description: '' }
  dialogVisible.value = true
}

function openEdit(row) {
  editing.value = row
  form.value = { name: row.name, description: row.description }
  dialogVisible.value = true
}

async function save() {
  if (!form.value.name.trim()) {
    ElMessage.warning('请填写知识库名称')
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      await kbApi.update(editing.value.id, form.value)
      ElMessage.success('已修改')
    } else {
      await kbApi.create(form.value)
      ElMessage.success('创建成功')
    }
    dialogVisible.value = false
    await load()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    saving.value = false
  }
}

async function confirmDelete(row) {
  try {
    await ElMessageBox.confirm(
      `删除知识库「${row.name}」将同时删除其文档、文件与向量数据，且不可恢复。确定删除？`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const result = await kbApi.remove(row.id)
    if (result && result.success === false) {
      // 207 部分删除：提示失败记录与重试入口
      ElMessage.warning(`${result.message}（失败记录: ${result.failure_ids.join(', ')}）`)
    } else {
      ElMessage.success('已删除')
    }
    await load()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

function goDetail(row) {
  router.push(`/kbs/${row.id}`)
}

onMounted(load)
</script>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
.clickable :deep(tbody tr) { cursor: pointer; }
</style>
