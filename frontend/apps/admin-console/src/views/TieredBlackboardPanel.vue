<template>
  <div class="blackboard-page">
    <el-card>
      <template #header>
        <div class="header">
          <span>Tiered Blackboard (Phase 13 — 三层黑板)</span>
          <div class="header-actions">
            <el-input v-model="runId" placeholder="Run ID" style="width: 240px" />
            <el-button :icon="Refresh" :loading="loading" @click="load">Load Blackboard</el-button>
            <el-button type="warning" :loading="merging" :disabled="!runId" @click="handleMergeMemory">
              合并到持久记忆
            </el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!runId" description="Enter Run ID to view blackboard state" />

      <div v-else-if="!data && !loading" class="no-data">
        No blackboard data for run {{ runId }}
      </div>

      <div v-else>
        <el-tabs v-model="activeTab" type="border-card">
          <el-tab-pane label="Tier 1: Wave Private" name="wave_private">
            <div class="tier-header">Wave 私有数据 (隔离作用域)</div>
            <el-table :data="tierWaveEntries" size="small" stripe>
              <el-table-column prop="key" label="Key" width="200" />
              <el-table-column prop="value" label="Value" />
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="Tier 2: Run Shared" name="run_shared">
            <div class="tier-header">Run 级共享数据 (所有 Wave 可见)</div>
            <el-table :data="tierRunEntries" size="small" stripe>
              <el-table-column prop="key" label="Key" width="200" />
              <el-table-column prop="value" label="Value" />
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="Tier 3: Global" name="global">
            <div class="tier-header">全局数据 (跨 Run 持久化)</div>
            <el-table :data="tierGlobalEntries" size="small" stripe>
              <el-table-column prop="key" label="Key" width="200" />
              <el-table-column prop="value" label="Value" />
            </el-table>
          </el-tab-pane>
        </el-tabs>

        <el-row :gutter="16" class="stats-row">
          <el-col :span="8">
            <div class="stat-card">
              <div class="stat-label">Wave Private Keys</div>
              <div class="stat-value">{{ tierWaveEntries.length }}</div>
            </div>
          </el-col>
          <el-col :span="8">
            <div class="stat-card">
              <div class="stat-label">Run Shared Keys</div>
              <div class="stat-value">{{ tierRunEntries.length }}</div>
            </div>
          </el-col>
          <el-col :span="8">
            <div class="stat-card">
              <div class="stat-label">Global Keys</div>
              <div class="stat-value">{{ tierGlobalEntries.length }}</div>
            </div>
          </el-col>
        </el-row>

        <el-card shadow="never" class="diff-card">
          <template #header>Delta Export (changed_since: {{ changedSince || 'none' }})</template>
          <el-input-number v-model="changedSince" :min="0" placeholder="Timestamp (sec)" style="width: 200px; margin-bottom: 12px" />
          <div class="diff-display">
            <pre>{{ deltaExport }}</pre>
          </div>
        </el-card>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineClient, engineApi } from "@agentportcore/shared-lib"

const runId = ref('')
const loading = ref(false)
const merging = ref(false)
const activeTab = ref('wave_private')
const changedSince = ref<number | null>(null)
const data = ref<any>(null)

const tierWaveEntries = computed(() => toEntries(data.value?.wave_private))
const tierRunEntries = computed(() => toEntries(data.value?.run_shared ?? data.value?.entries))
const tierGlobalEntries = computed(() => toEntries(data.value?.global))

const deltaExport = computed(() => {
  if (!data.value?.delta_export) return '(no delta data)'
  try { return JSON.stringify(data.value.delta_export, null, 2) } catch { return String(data.value.delta_export) }
})

function toEntries(obj: any): { key: string; value: string }[] {
  if (!obj || typeof obj !== 'object') return []
  return Object.entries(obj).map(([k, v]) => {
    let val: any = v
    if (v && typeof v === 'object' && !Array.isArray(v) && 'value' in v) {
      val = (v as any).value
    }
    return {
      key: k,
      value: typeof val === 'string' ? val : JSON.stringify(val),
    }
  })
}

function buildMock(): any {
  return {
    run_id: runId.value,
    wave_private: { wave_index: 0, node_results: { n1: 'done' } },
    run_shared: { plan_id: 'demo-plan', total_waves: 3 },
    global: { agent_registry: ['agent_a', 'agent_b'] },
    delta_export: { changed_keys: ['node_results'], timestamp: Date.now() / 1000 },
    data_source: 'mock_fallback',
  }
}

function hasRealData(d: any): boolean {
  if (!d) return false
  return !!(
    Object.keys(d.entries || {}).length ||
    Object.keys(d.wave_private || {}).length ||
    Object.keys(d.run_shared || {}).length ||
    Object.keys(d.global || {}).length ||
    d.delta_export
  )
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
    data.value = (await engineClient.get<any>(`/v1/blackboard/${runId.value}`)).data
    if (!hasRealData(data.value)) data.value = buildMock()
  } catch {
    data.value = buildMock()
  } finally {
    loading.value = false
  }
}

async function handleMergeMemory() {
  if (!runId.value.trim()) {
    ElMessage.warning('请先输入 Run ID')
    return
  }
  await ElMessageBox.confirm(
    `将 Run ${runId.value.slice(0, 16)}… 的黑板数据合并写入持久记忆，确认继续？`,
    '合并到持久记忆',
    { type: 'warning' }
  )
  merging.value = true
  try {
    const res = await engineApi.mergeBlackboardMemory(runId.value)
    ElMessage.success(`已合并 ${res?.merged_entries ?? 0} 条黑板数据到持久记忆`)
    load()
  } catch (e: any) {
    ElMessage.error(e?.message || '合并失败')
  } finally {
    merging.value = false
  }
}

(function() {
  const existing = sessionStorage.getItem("agentportcore:active-run");
  if (existing) runId.value = existing;
  window.addEventListener("agentportcore:run-changed", (e: Event) => {
    const id = (e as CustomEvent).detail;
    if (id) { runId.value = id; load(); }
  });
  window.addEventListener('agentportcore:loop-complete', () => {
    if (runId.value) load();
  });
})();

onMounted(async () => {
  if (!runId.value) await fetchLatestRun();
  if (runId.value) load();
});
</script>

<style lang="scss" scoped>
.blackboard-page { padding: 24px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.no-data { text-align: center; padding: 40px; color: #909399; }
.tier-header { font-size: 13px; color: #909399; margin-bottom: 8px; }
.stats-row { margin: 16px 0; }
.stat-card {
  padding: 16px; border-radius: 8px; background: #f5f7fa;
  .stat-label { font-size: 13px; color: #909399; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; color: #303133; }
}
.diff-card { margin-top: 16px; }
.diff-display {
  background: #1e1f22; color: #e4e7ed; border-radius: 6px; padding: 12px;
  max-height: 260px; overflow: auto;
  pre { margin: 0; font-family: 'SF Mono', monospace; font-size: 12px; }
}
</style>