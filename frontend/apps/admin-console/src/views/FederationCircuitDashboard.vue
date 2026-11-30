<template>
  <div class="federation-dashboard">
    <el-card>
      <template #header>
        <div class="header">
          <span>Federation Circuit Breaker (Agent 粒度)</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>

      <el-empty v-if="!phase14Enabled" description="Federation Circuit v2 未启用" :image-size="120">
        <template #description>
          <div>
            <p>Federation Circuit v2 功能未启用</p>
            <p style="font-size: 12px; color: #909399; margin-top: 4px;">请在后端配置中开启 <code>federation_circuit_v2_enabled</code> 后查看</p>
          </div>
        </template>
      </el-empty>

      <template v-else>
        <el-row :gutter="16" class="stats-row">
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Total Agents</div>
              <div class="stat-value">{{ circuits.length }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card state-closed">
              <div class="stat-label">CLOSED (正常)</div>
              <div class="stat-value">{{ countByState('CLOSED') }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card state-half">
              <div class="stat-label">HALF_OPEN (探测)</div>
              <div class="stat-value">{{ countByState('HALF_OPEN') }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card state-open">
              <div class="stat-label">OPEN (熔断)</div>
              <div class="stat-value">{{ countByState('OPEN') }}</div>
            </div>
          </el-col>
        </el-row>

        <el-table :data="circuits" v-loading="loading" stripe class="circuit-table" highlight-current-row @row-click="openDetail">
        <el-table-column prop="engine_id" label="Engine" width="160" />
        <el-table-column prop="agent_slug" label="Agent" width="140" />
        <el-table-column prop="circuit_state" label="State" width="120">
          <template #default="{ row }">
            <el-tag :type="stateTagType(row.circuit_state)" effect="dark" round>
              {{ row.circuit_state }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="failure_count" label="Failures" width="100" />
        <el-table-column prop="success_count" label="Successes" width="100" />
        <el-table-column prop="half_open_probe_count" label="Probes" width="100" />
        <el-table-column prop="opened_at" label="Opened At" width="180">
          <template #default="{ row }">
            {{ formatTs(row.opened_at) }}
          </template>
        </el-table-column>
        <el-table-column label="Action" width="100" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click.stop="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
      </template>
    </el-card>

    <el-dialog v-model="detailVisible" width="640px" :title="detailTitle">
      <div v-if="detailRow" class="detail-grid">
        <div class="detail-item"><span class="label">Engine</span><span class="value">{{ detailRow.engine_id }}</span></div>
        <div class="detail-item"><span class="label">Agent</span><span class="value">{{ detailRow.agent_slug }}</span></div>
        <div class="detail-item"><span class="label">State</span>
          <el-tag :type="stateTagType(detailRow.circuit_state)" effect="dark" round>{{ detailRow.circuit_state }}</el-tag>
        </div>
        <div class="detail-item"><span class="label">Failures</span><span class="value danger">{{ detailRow.failure_count }}</span></div>
        <div class="detail-item"><span class="label">Successes</span><span class="value success">{{ detailRow.success_count }}</span></div>
        <div class="detail-item"><span class="label">Probes</span><span class="value">{{ detailRow.half_open_probe_count }}</span></div>
        <div class="detail-item full"><span class="label">Opened At</span><span class="value">{{ formatTs(detailRow.opened_at) }}</span></div>
      </div>

      <el-divider>Phase 18-24 高级能力 <span v-if="phase24FeaturesLoading" style="font-size:12px;color:#909399;">(loading...)</span></el-divider>
      <div v-if="phase24Features" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;">
        <el-tag :type="phase24Features.phase18_self_reflection?.enabled ? 'success' : 'info'" size="small" effect="plain">
          P18 SelfReflection
        </el-tag>
        <el-tag :type="phase24Features.phase19_plan_compiler?.enabled ? 'success' : 'info'" size="small" effect="plain">
          P19 PlanCompiler
        </el-tag>
        <el-tag :type="phase24Features.phase20_manifest_v2?.enabled ? 'success' : 'info'" size="small" effect="plain">
          P20 ManifestV2
        </el-tag>
        <el-tag :type="phase24Features.phase21_capability_aware?.enabled ? 'success' : 'info'" size="small" effect="plain">
          P21 CapAware
        </el-tag>
        <el-tag :type="phase24Features.phase22_plan_tree?.enabled ? 'success' : 'info'" size="small" effect="plain">
          P22 PlanTree
        </el-tag>
        <el-tag :type="phase24Features.phase23_production_hardening?.dag_chaos ? 'success' : 'info'" size="small" effect="plain">
          P23 DagChaos
        </el-tag>
        <el-tag :type="phase24Features.phase23_production_hardening?.cost_budget_allocator ? 'success' : 'info'" size="small" effect="plain">
          P23 CostBudget
        </el-tag>
      </div>

      <SelfReflectionBanner :report="phase24Features?.phase18_self_reflection || null" />

      <div style="margin-top: 12px;">
        <PlanCompilerPanel :compiled="phase24Features?.phase19_plan_compiler || null" />
      </div>

      <div style="margin-top: 12px;">
        <PlanTreeView :tree="phase24Features?.phase22_plan_tree || null" />
      </div>

      <div v-if="detailRow" style="margin-top: 8px; font-size: 12px; color: #909399;">
        CapMatch: <CapabilityMatchBadge :result="phase24Features?.phase21_capability_aware || null" />
      </div>

      <el-divider>DeltaStore 熔断事件历史（最近 50 条）</el-divider>
      <el-table :data="cbTimeline" size="small" v-loading="cbTimelineLoading" max-height="300">
        <el-table-column prop="iteration" label="Iteration" width="100" />
        <el-table-column label="State" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.state" :type="stateTagType(row.state)" size="small" effect="dark" round>{{ row.state }}</el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column prop="failure_count" label="Failures" width="100" />
        <el-table-column label="Details">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="showCbJson(row)">JSON</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog v-model="cbJsonVisible" title="Circuit Breaker Event JSON" width="520px">
      <pre style="max-height:400px;overflow:auto;font-size:12px;">{{ cbJsonText }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import type { FederationCircuitStateResponse } from "@agentportcore/engine-ui-kit"
import { engineClient, engineApi, portApi } from "@agentportcore/shared-lib"
import { PlanCompilerPanel, SelfReflectionBanner, CapabilityMatchBadge, PlanTreeView } from "@agentportcore/engine-ui-kit"

const circuits = ref<FederationCircuitStateResponse[]>([])
const loading = ref(false)
const phase14Enabled = ref(false)


async function load() {
  if (!phase14Enabled.value) return
  loading.value = true
  try {
    circuits.value = (await engineClient.get<FederationCircuitStateResponse[]>('/v1/supervisor/federation-circuits')).data
  } catch (e: any) {
    circuits.value = []
  } finally {
    loading.value = false
  }
}

function countByState(state: string): number {
  return circuits.value.filter(c => c.circuit_state === state).length
}

function stateTagType(state: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (state) {
    case 'CLOSED': return 'success'
    case 'HALF_OPEN': return 'warning'
    case 'OPEN': return 'danger'
    default: return 'info'
  }
}

function formatTs(ts: number | null | undefined | Record<string, unknown>): string {
  if (!ts) return '-'
  if (typeof ts === 'number') return new Date(ts * 1000).toLocaleString()
  if (typeof ts === 'object') {
    const n = Number(ts.value) || (ts as any).epoch || (ts as any).timestamp
    if (n) return new Date(n * 1000).toLocaleString()
  }
  return String(ts)
}

let refreshTimer: any = null
onMounted(async () => {
  try {
    const ps = await portApi.getPhaseSwitches()
    phase14Enabled.value = !!ps?.phases?.phase14_federation_circuit_v2
  } catch {
    phase14Enabled.value = false
  }
  if (phase14Enabled.value) {
    load()
    refreshTimer = setInterval(() => { load(); loadPhase24Features(); }, 30000)
  }
  loadPhase24Features()
})
onBeforeUnmount(() => {
  if (refreshTimer) clearInterval(refreshTimer)
})

const detailVisible = ref(false)
const detailRow = ref<FederationCircuitStateResponse | null>(null)
const cbTimeline = ref<any[]>([])
const cbTimelineLoading = ref(false)
const cbJsonVisible = ref(false)
const cbJsonText = ref('')

const detailTitle = computed(() => {
  if (!detailRow.value) return '熔断详情'
  return `${detailRow.value.engine_id} / ${detailRow.value.agent_slug} — 熔断状态详情`
})

async function openDetail(row: FederationCircuitStateResponse) {
  detailRow.value = row
  detailVisible.value = true
  cbTimelineLoading.value = true
  cbTimeline.value = []
  try {
    // 尝试从最新 run 的 checkpoint_deltas 查 cb_event 时间线
    const runs = await engineApi.listAllRuns({ limit: 10 }).catch(() => ({ runs: [] as any[] }))
    for (const run of (runs.runs || [])) {
      try {
        const raw = (await engineClient.get<any>(`/v1/supervisor/checkpoints/${run.run_id}`)).data
        const snapshots: any[] = Array.isArray(raw) ? raw : [raw]
        const hits: any[] = []
        for (const snap of snapshots) {
          if (!snap || snap.available === false) continue
          const cb = snap.circuit_breaker_event
          if (cb && typeof cb === 'object') {
            for (const [agentKey, v] of Object.entries(cb)) {
              if (agentKey.includes(row.agent_slug)) {
                hits.push({ iteration: snap.iteration, state: (v as any).state, failure_count: (v as any).failure_count, raw: v })
              }
            }
          }
        }
        if (hits.length) {
          cbTimeline.value = hits.slice(0, 50)
          break
        }
      } catch {}
    }
  } finally {
    cbTimelineLoading.value = false
  }
}

function showCbJson(row: any) {
  cbJsonText.value = JSON.stringify(row.raw || row, null, 2)
  cbJsonVisible.value = true
}

const phase24Features = ref<any>(null)
const phase24FeaturesLoading = ref(false)

async function loadPhase24Features() {
  phase24FeaturesLoading.value = true
  try {
    const res = await engineClient.get<any>('/phase24/features')
    phase24Features.value = res.data || res
  } catch {
    phase24Features.value = null
  } finally {
    phase24FeaturesLoading.value = false
  }
}

// React to loop completion
window.addEventListener('agentportcore:loop-complete', () => load())
</script>

<style lang="scss" scoped>
.federation-dashboard { padding: 24px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.stats-row { margin-bottom: 16px; }
.stat-card {
  padding: 16px; border-radius: 8px; background: #f5f7fa;
  .stat-label { font-size: 13px; color: #909399; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; color: #303133; }
  &.state-closed { background: #f0f9eb; .stat-value { color: #67c23a; } }
  &.state-half { background: #fdf6ec; .stat-value { color: #e6a23c; } }
  &.state-open { background: #fef0f0; .stat-value { color: #f56c6c; } }
}
.circuit-table { margin-top: 12px; }
.detail-grid {
  display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px;
}
.detail-item {
  display: flex; flex-direction: column; gap: 4px; padding: 8px 12px;
  background: #f5f7fa; border-radius: 6px;
  &.full { grid-column: 1 / -1; }
  .label { font-size: 12px; color: #909399; }
  .value { font-size: 15px; font-weight: 600; color: #303133;
    &.danger { color: #f56c6c; }
    &.success { color: #67c23a; }
  }
}
</style>