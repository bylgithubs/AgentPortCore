import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'Dashboard',
      component: () => import('@/views/Dashboard.vue'),
      meta: { title: '引擎状态' },
    },
    {
      path: '/runs',
      name: 'Runs',
      component: () => import('@/views/Runs.vue'),
      meta: { title: 'Run 管理' },
    },
    {
      path: '/agents',
      name: 'Agents',
      component: () => import('@/views/Agents.vue'),
      meta: { title: 'Agent 列表' },
    },
    {
      path: '/chat',
      name: 'Chat',
      component: () => import('@/views/Chat.vue'),
      meta: { title: '对话测试' },
    },
  ],
})

export default router