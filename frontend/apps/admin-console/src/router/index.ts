import { createRouter, createWebHistory } from 'vue-router'

const Dashboard = () => import('../views/Dashboard.vue')
const Runs = () => import('../views/Runs.vue')
const Agents = () => import('../views/Agents.vue')
const AgentInstances = () => import('../views/AgentInstances.vue')
const Metrics = () => import('../views/Metrics.vue')
const Plans = () => import('../views/Plans.vue')
const KnowledgeBases = () => import('../views/KnowledgeBases.vue')
const MultimodalResources = () => import('../views/MultimodalResources.vue')
const DynamicOrchestration = () => import('../views/DynamicOrchestration.vue')
const SupervisorPanel = () => import('../views/SupervisorPanel.vue')
const FederationCircuitDashboard = () => import('../views/FederationCircuitDashboard.vue')
const CausalGraphCanvas = () => import('../views/CausalGraphCanvas.vue')
const CheckpointReplayPanel = () => import('../views/CheckpointReplayPanel.vue')
const BatchReplanResult = () => import('../views/BatchReplanResult.vue')
const TieredBlackboardPanel = () => import('../views/TieredBlackboardPanel.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/admin', redirect: '/admin/dashboard' },
    { path: '/admin/dashboard', name: 'Dashboard', component: Dashboard, meta: { title: 'admin.engineStatus' } },
    { path: '/admin/runs', name: 'Runs', component: Runs, meta: { title: 'admin.runMonitor' } },
    { path: '/admin/plans', name: 'Plans', component: Plans, meta: { title: 'admin.planMonitor' } },
    { path: '/admin/agents', name: 'Agents', component: Agents, meta: { title: 'admin.agentSkeleton' } },
    { path: '/admin/agent-instances', name: 'AgentInstances', component: AgentInstances, meta: { title: 'admin.agentInstance' } },
    { path: '/admin/knowledge', name: 'KnowledgeBases', component: KnowledgeBases, meta: { title: 'admin.knowledgeMgmt' } },
    { path: '/admin/multimodal', name: 'MultimodalResources', component: MultimodalResources, meta: { title: 'admin.multimodalResource' } },
    { path: '/admin/metrics', name: 'Metrics', component: Metrics, meta: { title: 'admin.metrics' } },
    { path: '/admin/dynamic', name: 'DynamicOrchestration', component: DynamicOrchestration, meta: { title: 'admin.dynamicOrchestration' } },
    { path: '/admin/supervisor', name: 'Supervisor', component: SupervisorPanel, meta: { title: 'admin.supervisorPanel' } },
    { path: '/admin/federation-circuit', name: 'FederationCircuit', component: FederationCircuitDashboard, meta: { title: 'admin.federationCircuit' } },
    { path: '/admin/causal-graph', name: 'CausalGraph', component: CausalGraphCanvas, meta: { title: 'admin.causalGraph' } },
    { path: '/admin/checkpoints', name: 'Checkpoints', component: CheckpointReplayPanel, meta: { title: 'admin.checkpoints' } },
    { path: '/admin/batch-replan', name: 'BatchReplan', component: BatchReplanResult, meta: { title: 'admin.batchReplan' } },
    { path: '/admin/blackboard', name: 'Blackboard', component: TieredBlackboardPanel, meta: { title: 'admin.tieredBlackboard' } },
    { path: '/:pathMatch(.*)*', redirect: '/admin' },
  ],
})

export default router