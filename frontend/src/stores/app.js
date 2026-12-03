// 全局应用状态（P0 骨架，后续阶段按需扩展）
import { defineStore } from 'pinia'

export const useAppStore = defineStore('app', {
  state: () => ({
    health: null, // /api/health 返回值
  }),
  actions: {
    async fetchHealth() {
      const client = (await import('../api/client')).default
      this.health = await client.get('/health')
    },
  },
})
