// 全局应用状态（P0 骨架，P4 扩展：当前知识库选择，供问答页使用）
import { defineStore } from 'pinia'

export const useAppStore = defineStore('app', {
  state: () => ({
    health: null, // /api/health 返回值
    currentKbId: null, // 当前选中的知识库 id（进入详情页时设置，问答页读取）
  }),
  actions: {
    async fetchHealth() {
      const client = (await import('../api/client')).default
      this.health = await client.get('/health')
    },
    setCurrentKb(id) {
      this.currentKbId = id
    },
  },
})
