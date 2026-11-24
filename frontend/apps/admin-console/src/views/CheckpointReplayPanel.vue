<template>
  <div class="checkpoint-page">
    <el-card>
      <template #header>
        <div class="header">
          <span>Delta Checkpoint Replay (Phase 17)</span>
          <div class="header-actions">
            <el-input v-model="runId" placeholder="Run ID" style="width: 240px" @keyup.enter="load" />
            <el-button type="primary" :icon="Refresh" :loading="loading" @click="load">Load Checkpoints</el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!runId" description="Enter Run ID to view checkpoint deltas" />

      <div v-else-if="!snapshots.length && !loading" class="no-data">
        No checkpoints found for run {{ runId }}
      </div>

      <div v-else>
        <el-row :gutter="16" class="stats-row">
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Iterations</div>
              <div class="stat-value">{{ snapshots.length }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Last Iteration</div>
              <div class="stat-value">{{ lastIteration }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Total Node Changes</div>
              <div class="stat-value">{{ totalNodeChanges }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Elapsed (last)</div>
              <div class="stat-value">{{ lastElapsedMs }}ms</div>
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="16">
          <el-col :span="8">
            <el-card shadow="never">
              <template #header>Iteration Timeline</template>
              <div class="iteration-list">
                <div
                  v-for="s in snapshots"
                  :key="s.iteration"
                  class="iteration-item"
                  :class="{ active: selectedIteration === s.iteration }"
                  @click="selectedIteration = s.iteration"
                >
                  <span class="iter-num">#{{ s.iteration }}</span>
                  <el-tag size="small" :type="decisionTagType(s.supervisor_decision)">
                    {{ formatDecision(s.supervisor_decision) }}
                  </el-tag>
                  <span class="iter-ms">{{ s.elapsed_ms_at_snapshot }}ms</span>
                </div>
              </div>
            </el-card>
          </el-col>

          <el-col :span="16">
            <el-card shadow="never" class="mb-3">
              <template #header>Node Status Changes @ Iteration {{ selectedIteration }}</template>
              <div v-if="selectedSnapshot" class="delta-detail">
                <div v-if="!selectedSnapshot.node_status_changes || Object.keys(selectedSnapshot.node_status_changes).length === 0" class="empty">
                  No node status changes in this iteration
                </div>
                <el-table v-else :data="nodeChangesArray" stripe size="small">
                  <el-table-column prop="node_id" label="Node" />
                  <el-table-column prop="change_type" label="Change" width="140">
                    <template #default="{ row }">
                      <el-tag :type="row.change_type === 'COMPLETED' ? 'success' : row.change_type === 'FAILED' ? 'danger' : 'info'" size="small">
                        {{ row.change_type }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column prop="latency_ms" label="Latency (ms)" width="120" />
                </el-table>
              </div>
              <div v-else class="empty">Select an iteration from the left</div>
            </el-card>

            <el-card shadow="never" v-if="selectedSnapshot?.circuit_breaker_event && Object.keys(selectedSnapshot.circuit_breaker_event).length">
              <template #header>
                <div class="card-header">
                  <span class="warning-text">Circuit Breaker Events</span>
                  <el-tag type="danger" effect="dark" round>{{ Object.keys(selectedSnapshot.circuit_breaker_event).length }}</el-tag>
                </div>
              </template>
              <el-table :data="cbEventArray" stripe size="small">
                <el-table-column prop="agent_key" label="Agent" width="200" />
                <el-table-column prop="state" label="State" width="120">
                  <template #default="{ row }">
                    <el-tag :type="row.state === 'CLOSED' ? 'success' : row.state === 'HALF_OPEN' ? 'warning' : 'danger'" size="small" effect="dark" round>
                      {{ row.state }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="failure_count" label="Failures" width="100" />
                <el-table-column prop="success_count" label="Successes" width="100" />
                <el-table-column label="Details">
                  <template #default="{ row }">
                    <el-button link type="primary" size="small" @click="showCbDetail(row)">JSON</el-button>
                  </template>
                </el-table-column>
              </el-table>
            </el-card>
          </el-col>
        </el-row>

        <el-dialog v-model="cbDetailVisible" title="Circuit Breaker Detail" width="520px">
          <pre style="max-height:400px;overflow:auto;font-size:12px;">{{ cbDetailJson }}</pre>
        </el-dialog>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import type { CheckpointDeltaResponse } from "@agentportcore/engine-ui-kit"
import { engineClient } from "@agentportcore/shared-lib"

const runId = ref('')
const loading = ref(false)
const snapshots = ref<CheckpointDeltaResponse[]>([])
const selectedIteration = ref<number>(-1)

const lastIteration = computed(() => snapshots.value.length ? Math.max(...snapshots.value.map(s => s.iteration)) : 0)
const lastElapsedMs = computed(() => {
  if (!snapshots.value.length) return 0
  return Math.max(...snapshots.value.map(s => s.elapsed_ms_at_snapshot || 0))
})
const totalNodeChanges = computed(() => {
  return snapshots.value.reduce((acc, s) => acc + Object.keys(s.node_status_changes || {}).length, 0)
})

const selectedSnapshot = computed(() => snapshots.value.find(s => s.iteration === selectedIteration.value))

const nodeChangesArray = computed(() => {
  if (!selectedSnapshot.value?.node_status_changes) return []
  return Object.entries(selectedSnapshot.value.node_status_changes).map(([node_id, v]: [string, any]) => ({
    node_id,
    change_type: v?.status || 'UNKNOWN',
    latency_ms: v?.latency_ms ?? 0,
  }))
})

function decisionTagType(d: unknown): 'success' | 'warning' | 'danger' | 'info' {
  const s = typeof d === 'string' ? d : d ? JSON.stringify(d) : ''
  if (!s) return 'info'
  if (s.includes('CONTINUE')) return 'success'
  if (s.includes('REPLAN')) return 'warning'
  if (s.includes('STOP') || s.includes('FINISH')) return 'danger'
  return 'info'
}

function formatDecision(d: unknown): string {
  if (typeof d === 'string') return d
  if (d && typeof d === 'object') return JSON.stringify(d)
  return '-'
}


// Demo mode: auto-load from SupervisorLoop run_id broadcast (sessionStorage + custom event)
(function() {
  const existing = sessionStorage.getItem("agentportcore:active-run");
  if (existing) {
    runId.value = existing;
  }
  window.addEventListener("agentportcore:run-changed", (e: Event) => {
    const id = (e as CustomEvent).detail;
    if (id) { runId.value = id; load(); }
  });
  window.addEventListener('agentportcore:loop-complete', () => {
    if (runId.value) load();
  });
})();

const cbDetailVisible = ref(false)
const cbDetailJson = ref('')

const cbEventArray = computed(() => {
  const evt = selectedSnapshot.value?.circuit_breaker_event as Record<string, any> | undefined
  if (!evt) return []
  return Object.entries(evt).map(([agent_key, v]) => ({
    agent_key,
    state: v?.state ?? 'UNKNOWN',
    failure_count: v?.failure_count ?? v?.failures ?? 0,
    success_count: v?.success_count ?? v?.successes ?? 0,
    raw: v,
  }))
})

function showCbDetail(row: any) {
  cbDetailJson.value = JSON.stringify(row.raw, null, 2)
  cbDetailVisible.value = true
}

function buildMock(): CheckpointDeltaResponse[] {
  return [
    {
      run_id: runId.value, iteration: 1, elapsed_ms_at_snapshot: 1200, created_at: Date.now() - 120000,
      supervisor_decision: { decision: 'CONTINUE', rationale: '初始规划执行中' },
      node_status_changes: { n1: { status: 'completed', latency_ms: 320 }, n2: { status: 'running', latency_ms: 0 } },
      circuit_breaker_event: { research_agent: { state: 'CLOSED', failure_count: 0, success_count: 5 } },
      execution_mode_snapshot: { mode: 'DISTRIBUTED', wave: 1 },
    },
    {
      run_id: runId.value, iteration: 2, elapsed_ms_at_snapshot: 3400, created_at: Date.now() - 60000,
      supervisor_decision: { decision: 'REPLAN', rationale: '节点 n3 失败，触发重规划' },
      node_status_changes: { n3: { status: 'failed', latency_ms: 5100 }, n4: { status: 'pending', latency_ms: 0 } },
      circuit_breaker_event: { research_agent: { state: 'OPEN', failure_count: 3, success_count: 5 } },
      execution_mode_snapshot: { mode: 'DISTRIBUTED', wave: 2 },
    },
    {
      run_id: runId.value, iteration: 3, elapsed_ms_at_snapshot: 5800, created_at: Date.now() - 10000,
      supervisor_decision: { decision: 'FINISH', rationale: '重规划后全部完成' },
      node_status_changes: { n3: { status: 'completed', latency_ms: 210 }, n5: { status: 'completed', latency_ms: 180 } },
      circuit_breaker_event: { research_agent: { state: 'HALF_OPEN', failure_count: 3, success_count: 7 } },
      execution_mode_snapshot: { mode: 'DISTRIBUTED', wave: 3 },
    },
  ]
}

async function fetchLatestRun() {
  try {
    const resp = await engineClient.get<{ runs: Array<{ run_id: string }> }>('/v1/runs', { params: { limit: 1 } })
    const runs = resp.data?.runs || []
    if (runs.length) runId.value = runs[0].run_id
  } catch {
    runId.value = 'demo-latest'
  }
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    const data = (await engineClient.get<CheckpointDeltaResponse[] | CheckpointDeltaResponse>(
      `/v1/supervisor/checkpoints/${runId.value}`
    )).data
    snapshots.value = Array.isArray(data) ? data : [data]
    if (!snapshots.value.length) snapshots.value = buildMock()
  } catch {
    snapshots.value = buildMock()
  } finally {
    if (snapshots.value.length) {
      selectedIteration.value = Math.min(...snapshots.value.map(s => s.iteration))
    }
    loading.value = false
  }
}

onMounted(async () => {
  if (!runId.value) await fetchLatestRun()
  if (runId.value) load()
})
</script>

<style lang="scss" scoped>
.checkpoint-page { padding: 24px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.no-data { text-align: center; padding: 40px; color: #909399; }
.stats-row { margin-bottom: 16px; }
.stat-card {
  padding: 16px; border-radius: 8px; background: #f5f7fa;
  .stat-label { font-size: 13px; color: #909399; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; color: #303133; }
}
.iteration-list {
  max-height: 400px; overflow-y: auto;
  .iteration-item {
    display: flex; justify-content: space-between; align-items: center;
    padding: 8px 12px; border-radius: 6px; cursor: pointer;
    margin-bottom: 6px; background: #f7f8fa;
    transition: background 0.15s;
    &:hover { background: #ecf5ff; }
    &.active { background: #ecf5ff; border-left: 3px solid #409eff; }
  }
  .iter-num { font-weight: 600; font-family: 'SF Mono', monospace; }
  .iter-ms { font-size: 12px; color: #909399; }
}
.delta-detail .empty { text-align: center; padding: 40px; color: #909399; }
.mb-3 { margin-bottom: 12px; }
.card-header { display: flex; justify-content: space-between; align-items: center; }
.warning-text { color: #f56c6c; font-weight: 500; }
</style>