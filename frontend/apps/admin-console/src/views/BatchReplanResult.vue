<template>
  <div class="batch-replan-page">
    <el-card>
      <template #header>
        <div class="header">
          <span>Batch Replan (Phase 12)</span>
          <div class="header-actions">
            <el-select v-model="selectedRunId" filterable clearable placeholder="最近 Run" style="width: 280px" :loading="runsLoading">
              <el-option v-for="r in runs" :key="r.id" :label="runLabel(r)" :value="r.id" />
            </el-select>
            <el-input v-model="runId" placeholder="Run ID" style="width: 240px" />
            <el-button type="primary" :icon="VideoPlay" :loading="loading" @click="runBatchReplan">Run Batch Replan</el-button>
          </div>
        </div>
      </template>

      <el-form :model="form" label-position="top" class="config-form">
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="Supervisor Hint">
              <el-input v-model="form.hint" placeholder="Optional hint for replanning" />
            </el-form-item>
          </el-col>
          <el-col :span="16">
            <el-form-item label="Failed Nodes (JSON)">
              <el-input
                v-model="form.failedNodesJson"
                type="textarea"
                :rows="3"
                placeholder='[{"node_id": "n1", "error": "timeout"}]'
              />
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>

      <el-divider />

      <el-empty v-if="!result && !loading" description="Run a batch replan to see results" />

      <div v-else-if="loading" class="loading">Executing batch replan...</div>

      <div v-else class="result-section">
        <el-row :gutter="16" class="stats-row">
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Nodes Processed</div>
              <div class="stat-value">{{ result?.total_nodes_processed || 0 }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card">
              <div class="stat-label">Elapsed</div>
              <div class="stat-value">{{ result?.elapsed_ms?.toFixed(0) || 0 }}ms</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card conflicts">
              <div class="stat-label">Conflicts</div>
              <div class="stat-value">{{ result?.conflicts?.length || 0 }}</div>
            </div>
          </el-col>
          <el-col :span="6">
            <div class="stat-card failures">
              <div class="stat-label">Failed Groups</div>
              <div class="stat-value">{{ result?.failed_groups?.length || 0 }}</div>
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="16" v-if="result?.conflicts?.length || result?.failed_groups?.length">
          <el-col :span="12" v-if="result?.conflicts?.length">
            <el-alert
              v-for="(c, i) in result.conflicts"
              :key="'c' + i"
              :title="c"
              type="warning"
              show-icon
              :closable="false"
              style="margin-bottom: 4px"
            />
          </el-col>
          <el-col :span="12" v-if="result?.failed_groups?.length">
            <el-alert
              v-for="(g, i) in result.failed_groups"
              :key="'g' + i"
              :title="g"
              type="error"
              show-icon
              :closable="false"
              style="margin-bottom: 4px"
            />
          </el-col>
        </el-row>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, watch } from 'vue'
import { VideoPlay } from '@element-plus/icons-vue'
import type { BatchReplanResponse } from "@agentportcore/engine-ui-kit"
import { engineClient, type RunSummary } from "@agentportcore/shared-lib"
import { useRecentRuns } from '../composables/useRecentRuns'

const { runs, loading: runsLoading, selectedRunId } = useRecentRuns()
const runId = ref(selectedRunId.value)
const loading = ref(false)
const result = ref<BatchReplanResponse | null>(null)

function runLabel(r: RunSummary): string {
  return `${r.agent_slug} · ${r.status} · ${r.id.slice(0, 8)}…`
}

watch(selectedRunId, (v) => {
  if (v) runId.value = v
})

const form = reactive({
  hint: '',
  failedNodesJson: '',
})

async function runBatchReplan() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    const payload: any = { run_id: runId.value }
    if (form.hint) payload.supervisor_hint = form.hint
    if (form.failedNodesJson.trim()) {
      try {
        payload.failed_nodes = JSON.parse(form.failedNodesJson)
      } catch { /* ignore */ }
    }
    result.value = (await engineClient.post<BatchReplanResponse>('/v1/supervisor/batch-replan', payload)).data
  } catch {
    result.value = null
  } finally {
    loading.value = false
  }
}

// Demo mode: auto-load run_id from SupervisorLoop broadcast
(function() {
  const existing = sessionStorage.getItem("agentportcore:active-run");
  if (existing) runId.value = existing;
  window.addEventListener("agentportcore:run-changed", (e: Event) => {
    const id = (e as CustomEvent).detail;
    if (id) runId.value = id;
  });
})();

</script>

<style lang="scss" scoped>
.batch-replan-page { padding: 24px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.config-form { margin-bottom: 0; }
.loading { text-align: center; padding: 40px; color: #909399; }
.stats-row { margin-bottom: 16px; }
.stat-card {
  padding: 16px; border-radius: 8px; background: #f5f7fa;
  .stat-label { font-size: 13px; color: #909399; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; color: #303133; }
  &.conflicts { background: #fdf6ec; .stat-value { color: #e6a23c; } }
  &.failures { background: #fef0f0; .stat-value { color: #f56c6c; } }
}
</style>