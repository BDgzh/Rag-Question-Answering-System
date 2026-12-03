// 路由表：P0 阶段均为占位页面，P1 起逐个实现真实功能
import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', name: 'home', component: () => import('../views/HomeView.vue') },
  { path: '/kbs', name: 'kb-list', component: () => import('../views/KbListView.vue') },
  { path: '/kbs/:id', name: 'kb-detail', component: () => import('../views/KbDetailView.vue') },
  { path: '/chat', name: 'chat', component: () => import('../views/ChatView.vue') },
  { path: '/settings', name: 'settings', component: () => import('../views/SettingsView.vue') },
]

export default createRouter({
  history: createWebHistory(),
  routes,
})
