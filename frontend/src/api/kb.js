// 知识库 API 封装
import client from './client'

export default {
  list: () => client.get('/kbs'),
  get: (id) => client.get(`/kbs/${id}`),
  create: (data) => client.post('/kbs', data),
  update: (id, data) => client.put(`/kbs/${id}`, data),
  remove: (id) => client.delete(`/kbs/${id}`),
}
