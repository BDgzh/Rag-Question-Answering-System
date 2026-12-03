// 文档 API 封装（上传使用 multipart/form-data）
import client from './client'

export default {
  list: (kbId) => client.get(`/kbs/${kbId}/documents`),
  get: (kbId, docId) => client.get(`/kbs/${kbId}/documents/${docId}`),
  upload: (kbId, file) => {
    const form = new FormData()
    form.append('file', file)
    return client.post(`/kbs/${kbId}/documents`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  remove: (kbId, docId) => client.delete(`/kbs/${kbId}/documents/${docId}`),
}
