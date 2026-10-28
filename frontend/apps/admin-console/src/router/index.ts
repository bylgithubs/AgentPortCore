import { createRouter, createWebHistory } from 'vue-router'

const Dashboard = () => import('../views/Dashboard.vue')
const Runs = () => import('../views/Runs.vue')
const Agents = () => import('../views/Agents.vue')
const AgentInstances = () => import('../views/AgentInstances.vue')
const Metrics = () => import('../views/Metrics.vue')
const Plans = () => import('../views/Plans.vue')
const KnowledgeBases = () => import('../views/KnowledgeBases.vue')
const MultimodalResources = () => import('../views/MultimodalResources.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/admin', redirect: '/admin/dashboard' },
    { path: '/admin/dashboard', name: 'Dashboard', component: Dashboard, meta: { title: '引擎状态' } },
    { path: '/admin/runs', name: 'Runs', component: Runs, meta: { title: 'Run 监控' } },
    { path: '/admin/plans', name: 'Plans', component: Plans, meta: { title: 'Plan 监控' } },
    { path: '/admin/agents', name: 'Agents', component: Agents, meta: { title: 'Agent 骨架' } },
    { path: '/admin/agent-instances', name: 'AgentInstances', component: AgentInstances, meta: { title: 'Agent 实例' } },
    { path: '/admin/knowledge', name: 'KnowledgeBases', component: KnowledgeBases, meta: { title: '知识库管理' } },
    { path: '/admin/multimodal', name: 'MultimodalResources', component: MultimodalResources, meta: { title: '多模态资源' } },
    { path: '/admin/metrics', name: 'Metrics', component: Metrics, meta: { title: 'Prometheus Metrics' } },
    { path: '/:pathMatch(.*)*', redirect: '/admin' },
  ],
})

export default router