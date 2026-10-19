import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'ProductA',
      component: () => import('@/views/ProductAChat.vue'),
      meta: { title: 'Product A · AI 对话', domain: 'product' },
    },
    {
      path: '/product-a',
      name: 'ProductARedirect',
      redirect: '/',
    },
    {
      path: '/product-b',
      name: 'ProductB',
      component: () => import('@/views/ProductPlaceholder.vue'),
      props: { productName: 'Product B' },
      meta: { title: 'Product B · 占位', domain: 'product' },
    },
    {
      path: '/admin',
      redirect: '/admin/engine',
    },
    {
      path: '/admin/engine',
      name: 'EngineStatus',
      component: () => import('@/views/Dashboard.vue'),
      meta: { title: '引擎状态', domain: 'admin' },
    },
    {
      path: '/admin/runs',
      name: 'RunMonitor',
      component: () => import('@/views/Runs.vue'),
      meta: { title: 'Run 监控', domain: 'admin' },
    },
    {
      path: '/admin/agents',
      name: 'AgentList',
      component: () => import('@/views/Agents.vue'),
      meta: { title: 'Agent 列表', domain: 'admin' },
    },
  ],
})

export default router