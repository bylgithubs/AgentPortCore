<template>
  <div class="phase31-console">
    <el-card class="run-selector">
      <div class="selector-row">
        <el-select v-model="selectedRunId" filterable clearable placeholder="最近 Run" style="width: 300px" :loading="runsLoading">
          <el-option v-for="r in runs" :key="r.id" :label="runLabel(r)" :value="r.id" />
        </el-select>
        <el-input
          v-model="runId"
          placeholder="输入 Run ID (或从 Runs 列表复制)"
          clearable
          @keyup.enter="loadAll"
          style="width: 320px;"
        />
        <el-button type="primary" @click="loadAll" :loading="loading">加载全链路</el-button>
        <el-tag type="success" effect="dark">Phase 31 V3 Console</el-tag>
      </div>
    </el-card>

    <el-tabs v-model="activeTab" type="border-card" class="main-tabs">
      <el-tab-pane label="DAG Canvas" name="canvas">
        <CausalGraphCanvas :key="panelKey" :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Supervisor Timeline" name="timeline">
        <SupervisorTimelinePanel :key="panelKey" :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Plan Diff (Patch History)" name="diff">
        <PlanDiffPanel :key="panelKey" :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Wave Gantt" name="gantt">
        <WaveGanttPanel :key="panelKey" :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Reflection Insights" name="reflection">
        <ReflectionInsightsPanel :key="panelKey" :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Federation Circuit" name="federation">
        <FederationCircuitDashboard />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { type RunSummary } from '@agentportcore/shared-lib'
import { useRecentRuns } from '../composables/useRecentRuns'
import CausalGraphCanvas from './CausalGraphCanvas.vue'
import PlanDiffPanel from './PlanDiffPanel.vue'
import WaveGanttPanel from './WaveGanttPanel.vue'
import ReflectionInsightsPanel from './ReflectionInsightsPanel.vue'
import FederationCircuitDashboard from './FederationCircuitDashboard.vue'
import SupervisorTimelinePanel from './SupervisorTimelinePanel.vue'

const { runs, loading: runsLoading, selectedRunId } = useRecentRuns()
const runId = ref(selectedRunId.value)
const loading = ref(false)
const activeTab = ref('canvas')
const panelKey = computed(() => runId.value || '__empty__')

function runLabel(r: RunSummary): string {
  return `${r.agent_slug} · ${r.status} · ${r.id.slice(0, 8)}…`
}

watch(selectedRunId, (v) => {
  if (v && v !== runId.value) runId.value = v
  if (!v && !runs.value.length) ElMessage.info('暂无 Run 数据，请先在 Runs 中执行任务')
})

async function loadAll() {
  loading.value = true
  await new Promise((r) => setTimeout(r, 200))
  loading.value = false
}

onMounted(() => {
  if (runId.value) loadAll()
})
</script>

<style lang="scss" scoped>
.phase31-console { padding: 16px; height: 100%; overflow: auto; }
.run-selector { margin-bottom: 12px; }
.selector-row { display: flex; align-items: center; gap: 12px; }
.main-tabs :deep(.el-tabs__content) { padding: 0; }
</style>