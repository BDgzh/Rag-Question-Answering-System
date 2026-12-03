// axios 实例：统一 baseURL 与错误拦截（P0 骨架）
import axios from 'axios'

const client = axios.create({
  baseURL: '/api',
  timeout: 60000,
})

// 统一错误拦截：把后端 {code, message} 格式抛给调用方
client.interceptors.response.use(
  (resp) => resp.data,
  (error) => {
    const message = error.response?.data?.message || error.message || '请求失败'
    return Promise.reject(new Error(message))
  }
)

export default client
