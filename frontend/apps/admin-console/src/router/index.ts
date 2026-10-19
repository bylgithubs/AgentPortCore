import { createRouter, createWebHistory } from 'vue-router'
import Dashboard from '../views/Dashboard.vue'
import Runs from '../views/Runs.vue'
import Agents from '../views/Agents.vue'
import Metrics from '../views/Metrics.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/admin', redirect: '/admin/dashboard' },
    { path: '/admin/dashboard', name: 'Dashboard', component: Dashboard, meta: { title: '引擎状态' } },
    { path: '/admin/runs', name: 'Runs', component: Runs, meta: { title: 'Run 监控' } },
    { path: '/admin/agents', name: 'Agents', component: Agents, meta: { title: 'Agent 列表' } },
    { path: '/admin/metrics', name: 'Metrics', component: Metrics, meta: { title: 'Prometheus Metrics' } },
    { path: '/:pathMatch(.*)*', redirect: '/admin' },
  ],
})

export default router