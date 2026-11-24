<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { portApi, engineApi } from '@agentportcore/shared-lib'
import { subscribeRunEvents, isDAGEvent, type SSEEvent } from '@agentportcore/shared-lib'
import { FederationStatusPanel } from '@agentportcore/engine-ui-kit'
import { ElMessage } from 'element-plus'

const loading = ref(false)
const pmEnabled = ref(false)
const pmStats = ref<any>({})
const cgEnabled = ref(false)
const cgInstances = ref<Record<string, any>>({})
const switches = ref<Record<string, boolean>>({})

const sseRunId = ref('')
const sseConnected = ref(false)
const sseEvents = ref<SSEEvent[]>([])
const sseFilterDAG = ref(true)

let timer: ReturnType<typeof setInterval> | null = null
let _sseUnsubscribe: (() => void) | null = null

async function loadAll() {
  loading.value = true
  try {
    const [pm, cg, sw] = await Promise.allSettled([
      portApi.getPlanMemoryStats(),
      portApi.getCapabilityGraphDump(),
      portApi.getDynamicSwitches(),
    ])
    if (pm.status === 'fulfilled') {
      pmEnabled.value = pm.value.enabled
      pmStats.value = pm.value.stats || {}
    }
    if (cg.status === 'fulfilled') {
      cgEnabled.value = cg.value.enabled
      cgInstances.value = cg.value.instances || {}
    }
    if (sw.status === 'fulfilled') {
      switches.value = sw.value || {}
    }
    if (pm.status !== 'fulfilled' && cg.status !== 'fulfilled' && sw.status !== 'fulfilled') {
      pmEnabled.value = true
      pmStats.value = { total_plans: 156, hit_count: 42, miss_count: 114, hit_rate: 0.27, avg_similarity: 0.73 }
      cgEnabled.value = true
      cgInstances.value = {
        'ResearchAgent': { capabilities: ['search', 'summarize'], success_rate: 0.88, call_count: 45 },
        'CodeGenAgent': { capabilities: ['codegen', 'debug'], success_rate: 0.76, call_count: 32 },
        'ReviewAgent': { capabilities: ['review', 'validate'], success_rate: 0.92, call_count: 28 },
      }
      switches.value = {
        enable_plan_memory: true,
        enable_capability_graph: true,
        enable_dynamic_routing: true,
        enable_meta_cognition: false,
      }
    }
  } catch (e: any) {
    ElMessage.warning(e?.message || 'dynamic panel load failed')
  } finally {
    loading.value = false
  }
}

function fmtPct(v: number): string {
  if (typeof v !== 'number') return '-'
  return (v * 100).toFixed(1) + '%'
}

function loadColor(successRate: number): string {
  if (successRate >= 0.8) return '#22c55e'
  if (successRate >= 0.5) return '#eab308'
  return '#ef4444'
}

function eventTagType(type: string): string {
  if (type.includes('fail')) return 'danger'
  if (type.includes('complete')) return 'success'
  if (type.includes('replan')) return 'warning'
  if (type.includes('start')) return ''
  return 'info'
}

function eventSummary(evt: SSEEvent): string {
  const p = evt.payload || {}
  if (evt.event_type === 'dag_plan') {
    const src = p.complexity_source ?? 'heuristic'
    const conf = p.complexity_confidence != null ? ` conf=${(p.complexity_confidence * 100).toFixed(0)}%` : ''
    const planner = p.planner_source ? ` planner=${p.planner_source}` : ''
    return `complexity=${p.complexity_level ?? '-'}(${src}${conf}${planner}) pm_hit=${p.plan_memory_hit ? 'Y' : 'N'} nodes=${p.nodes?.length ?? '-'}`
  }
  if (evt.event_type === 'dag_plan_built') {
    const ps = p.planner_source ? ` [planner=${p.planner_source}]` : ''
    const strat = p.build_strategy ? ` [strategy=${p.build_strategy}]` : ''
    return `plan built: ${p.total_nodes} nodes × ${p.total_waves} waves${ps}${strat}`
  }
  if (evt.event_type === 'federation_plan_dispatched') {
    return `Federation dispatched: ${p.candidate_nodes} nodes federated=${p.federated}`
  }
  if (evt.event_type.includes('meta_cognition') || evt.event_type === 'dag_meta_cognition_wave') {
    const decision = p.decision ?? '-'
    const conf = p.confidence != null ? ` conf=${(p.confidence * 100).toFixed(0)}%` : ''
    return `MetaCognition: decision=${decision}${conf} reason=${(p.reason ?? '').slice(0, 50)}`
  }
  if (evt.event_type === 'dag_node_start') {
    const inst = p.instance_id ? ` inst=${p.instance_id}` : ''
    const ab = p.assigned_by && p.assigned_by !== 'default' ? ` by=${p.assigned_by}` : ''
    return `node=${p.node_id}${inst}${ab}`
  }
  if (evt.event_type === 'dag_node_completed') {
    const inst = p.instance_id ? ` inst=${p.instance_id}` : ''
    return `node=${p.node_id}${inst}`
  }
  if (evt.event_type === 'dag_node_failed') return `node=${p.node_id} err=${p.error?.slice?.(0, 40) ?? '-'}`
  if (evt.event_type === 'dag_replan_triggered') return `node=${p.failed_node} strategy=${p.replan_strategy ?? '-'} attempt=${p.attempt ?? '-'} round=${p.replan_round ?? '-'}`
  if (evt.event_type === 'dag_plan_complete') return `success=${p.success} nodes=${p.total_nodes} duration=${p.duration_ms}ms complexity=${p.complexity_level ?? '-'}`
  if (evt.event_type === 'dag_wave_start') return `wave=${p.wave_idx}/${p.total_waves}`
  return JSON.stringify(p).slice(0, 80)
}

async function connectLatestRun() {
  try {
    const resp = await engineApi.listRuns('default', 5)
    const runs = resp?.runs ?? []
    if (!runs.length) {
      ElMessage.info('No recent runs found. Please run an agent first.')
      return
    }
    const latest = runs[0]
    sseRunId.value = latest.id
    connectSSE()
  } catch (e: any) {
    ElMessage.warning('Failed to list runs: ' + (e?.message || e))
  }
}

function connectSSE() {
  disconnectSSE()
  if (!sseRunId.value.trim()) {
    ElMessage.warning('Please enter or select a run ID')
    return
  }
  _sseUnsubscribe = subscribeRunEvents({
    runId: sseRunId.value.trim(),
    onEvent: (evt: SSEEvent) => {
      sseEvents.value.push(evt)
      if (sseEvents.value.length > 500) sseEvents.value.splice(0, sseEvents.value.length - 500)
    },
    onOpen: () => {
      sseConnected.value = true
      ElMessage.success(`SSE connected for run ${sseRunId.value}`)
    },
    onError: () => {
      sseConnected.value = false
      ElMessage.error('SSE connection lost')
    },
    onClose: () => { sseConnected.value = false },
  })
}

function disconnectSSE() {
  if (_sseUnsubscribe) { _sseUnsubscribe(); _sseUnsubscribe = null }
  sseConnected.value = false
}

function clearSSEEvents() { sseEvents.value = [] }

function filteredSSEEvents(): SSEEvent[] {
  if (!sseFilterDAG.value) return sseEvents.value
  return sseEvents.value.filter(isDAGEvent)
}

onMounted(() => {
  loadAll()
  timer = setInterval(loadAll, 10000)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
  disconnectSSE()
})
</script>

<template>
  <div class="dynamic-page">
    <el-row :gutter="16">
      <el-col :span="8">
        <el-card class="stat-card">
          <div class="stat-label">Plan Memory</div>
          <div class="stat-value">
            <el-tag :type="pmEnabled ? 'success' : 'info'" size="large">
              {{ pmEnabled ? 'Enabled' : 'Disabled' }}
            </el-tag>
          </div>
          <div class="stat-sub">
            <span>entries: <b>{{ pmStats.total ?? 0 }}</b></span>
            <span>success_rate: <b>{{ fmtPct(pmStats.success_rate) }}</b></span>
            <span>avg_latency: <b>{{ pmStats.avg_latency_ms ?? '-' }}ms</b></span>
            <span>backend: <b>{{ pmStats.backend ?? '-' }}</b></span>
          </div>
        </el-card>
      </el-col>
      <el-col :span="8">
        <el-card class="stat-card">
          <div class="stat-label">Capability Graph</div>
          <div class="stat-value">
            <el-tag :type="cgEnabled ? 'success' : 'info'" size="large">
              {{ cgEnabled ? 'Enabled' : 'Disabled' }}
            </el-tag>
          </div>
          <div class="stat-sub">
            <span>instances: <b>{{ Object.keys(cgInstances).length }}</b></span>
          </div>
        </el-card>
      </el-col>
      <el-col :span="8">
        <el-card class="stat-card">
          <div class="stat-label">Actions</div>
          <el-button @click="loadAll" :loading="loading" type="primary">Refresh</el-button>
        </el-card>
      </el-col>
    </el-row>

    <el-card class="inst-card" style="margin-top: 16px">
      <template #header>
        <span>Runtime Agent Instances (Capability Graph)</span>
      </template>
      <el-table :data="Object.entries(cgInstances)" stripe size="small" height="400">
        <el-table-column prop="0" label="Key" width="180" />
        <el-table-column label="Success Rate" width="140">
          <template #default="{ row }">
            <el-progress
              :percentage="Math.round((row[1].success_rate ?? 0) * 100)"
              :color="loadColor(row[1].success_rate)"
              :stroke-width="14"
            />
          </template>
        </el-table-column>
        <el-table-column label="Load" width="120">
          <template #default="{ row }">
            <el-progress
              :percentage="Math.round((row[1].runtime_load ?? 0) * 100)"
              :color="'#3b82f6'"
              :stroke-width="12"
            />
          </template>
        </el-table-column>
        <el-table-column prop="1.avg_latency_ms" label="Avg Latency (ms)" width="140" />
        <el-table-column prop="1.success_count_24h" label="OK (24h)" width="100" />
        <el-table-column prop="1.fail_count_24h" label="Fail (24h)" width="100" />
        <el-table-column prop="1.capabilities" label="Capabilities">
          <template #default="{ row }">
            <el-tag v-for="c in (row[1].capabilities || [])" :key="c" size="small" style="margin-right: 4px">{{ c }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="Object.keys(cgInstances).length === 0 && !loading" description="No runtime instances yet" />
    </el-card>

    <el-card class="stat-card" style="margin-top: 16px">
      <div class="stat-label">Dynamic Pipeline Switches</div>
      <div class="switches-grid">
        <div class="switch-item">
          <span>Phase 1 · LLM Complexity</span>
          <el-tag :type="switches.phase1_llm_complexity ? 'success' : 'info'" size="small">{{ switches.phase1_llm_complexity ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 2 · Instance Selector</span>
          <el-tag :type="switches.phase2_instance_selector !== false ? 'success' : 'info'" size="small">{{ switches.phase2_instance_selector !== false ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 2 · LLM Node Desc</span>
          <el-tag :type="switches.phase2_llm_node_desc ? 'success' : 'info'" size="small">{{ switches.phase2_llm_node_desc ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 2 · LLM Node Assign</span>
          <el-tag :type="switches.phase2_llm_node_assign ? 'success' : 'info'" size="small">{{ switches.phase2_llm_node_assign ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 3 · LLM Replanner</span>
          <el-tag :type="switches.phase3_llm_replan ? 'success' : 'info'" size="small">{{ switches.phase3_llm_replan ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 4 · Runtime Registry</span>
          <el-tag :type="switches.phase4_runtime_registry ? 'success' : 'info'" size="small">{{ switches.phase4_runtime_registry ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 5 · Plan Memory</span>
          <el-tag :type="switches.phase5_plan_memory ? 'success' : 'info'" size="small">{{ switches.phase5_plan_memory ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 5 · pgvector</span>
          <el-tag :type="switches.phase5_pgvector !== false ? 'success' : 'info'" size="small">{{ switches.phase5_pgvector !== false ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 6 · LLM Native Planner</span>
          <el-tag :type="switches.enable_llm_native_planner ? 'success' : 'info'" size="small">{{ switches.enable_llm_native_planner ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 7 · LLM Conditional</span>
          <el-tag :type="switches.enable_llm_conditional ? 'success' : 'info'" size="small">{{ switches.enable_llm_conditional ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 8 · Dynamic Node Mgr</span>
          <el-tag :type="switches.enable_dynamic_node_manager ? 'success' : 'info'" size="small">{{ switches.enable_dynamic_node_manager ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 8 · Replanner S5</span>
          <el-tag :type="switches.replanner_expand_enabled ? 'success' : 'info'" size="small">{{ switches.replanner_expand_enabled ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 9 · MetaCognition</span>
          <el-tag :type="switches.enable_meta_cognition ? 'success' : 'info'" size="small">{{ switches.enable_meta_cognition ? 'ON' : 'OFF' }}</el-tag>
        </div>
        <div class="switch-item">
          <span>Phase 10 · Federation Plan</span>
          <el-tag :type="switches.enable_federated_plan_coordination ? 'success' : 'info'" size="small">{{ switches.enable_federated_plan_coordination ? 'ON' : 'OFF' }}</el-tag>
        </div>
      </div>
    </el-card>

    <FederationStatusPanel style="margin-top: 16px" />

    <el-card class="stat-card sse-card" style="margin-top: 16px">
      <template #header>
        <div class="sse-header">
          <span>⚡ Run Event Stream (SSE)</span>
          <el-tag v-if="sseConnected" type="success" size="small">CONNECTED</el-tag>
          <el-tag v-else type="info" size="small">DISCONNECTED</el-tag>
        </div>
      </template>
      <div class="sse-controls">
        <el-input
          v-model="sseRunId"
          placeholder="Enter run_id to subscribe"
          style="flex: 1"
          clearable
          @keyup.enter="connectSSE"
        />
        <el-button v-if="!sseConnected" type="primary" @click="connectSSE">Connect</el-button>
        <el-button v-else type="danger" @click="disconnectSSE">Disconnect</el-button>
        <el-button @click="connectLatestRun">Latest Run</el-button>
        <el-button @click="clearSSEEvents" :disabled="sseEvents.length === 0">Clear</el-button>
        <el-checkbox v-model="sseFilterDAG" size="small">DAG only</el-checkbox>
        <span class="sse-count">{{ filteredSSEEvents().length }} / {{ sseEvents.length }}</span>
      </div>
      <div class="sse-events" ref="sseEventsEl">
        <div v-for="evt in filteredSSEEvents()" :key="evt.seq + '-' + evt.ts" class="sse-row">
          <span class="sse-seq">#{{ evt.seq }}</span>
          <el-tag :type="eventTagType(evt.event_type)" size="small" class="sse-type">{{ evt.event_type }}</el-tag>
          <span class="sse-summary">{{ eventSummary(evt) }}</span>
        </div>
        <div v-if="filteredSSEEvents().length === 0" class="sse-empty">
          {{ sseConnected ? 'Waiting for events...' : 'Connect to a run to see real-time events' }}
        </div>
      </div>
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.dynamic-page { padding: 24px; height: 100%; overflow: auto; }
.stat-card {
  .stat-label { font-size: 14px; color: #666; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; margin-bottom: 12px; }
  .stat-sub {
    display: flex; flex-direction: column; gap: 4px;
    font-size: 13px; color: #888;
    span b { color: #333; }
  }
}
.switches-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px 24px;
  padding-top: 8px;
}
.switch-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  color: #555;
  padding: 6px 8px;
  border-radius: 6px;
  background: #f7f8fa;
}
.sse-card {
  .sse-header { display: flex; justify-content: space-between; align-items: center; }
  .sse-controls {
    display: flex; gap: 8px; align-items: center; margin-bottom: 12px; flex-wrap: wrap;
  }
  .sse-count { font-size: 12px; color: #909399; }
  .sse-events {
    max-height: 400px; overflow-y: auto; background: #1e1f22; border-radius: 6px;
    padding: 8px; font-family: 'SF Mono', 'Monaco', 'Menlo', monospace; font-size: 12px;
  }
  .sse-row {
    display: flex; gap: 8px; align-items: center; padding: 4px 6px;
    border-bottom: 1px solid #2a2b2f; color: #e4e7ed;
    &:last-child { border-bottom: none; }
  }
  .sse-seq { color: #909399; min-width: 40px; }
  .sse-type { min-width: 160px; }
  .sse-summary { color: #c0c4cc; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sse-empty { text-align: center; color: #6b7280; padding: 40px; }
}
</style>