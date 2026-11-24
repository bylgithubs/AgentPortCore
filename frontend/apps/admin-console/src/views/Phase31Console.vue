<template>
  <div class="phase31-console">
    <el-card class="run-selector">
      <div class="selector-row">
        <el-input
          v-model="runId"
          placeholder="输入 Run ID (或从 Runs 列表复制)"
          clearable
          @keyup.enter="loadAll"
          style="width: 360px;"
        />
        <el-button type="primary" @click="loadAll" :loading="loading">加载全链路</el-button>
        <el-button @click="loadLatestRun" :loading="loadingLatest">加载最新 Run</el-button>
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
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { engineClient } from '@agentportcore/shared-lib'
import CausalGraphCanvas from './CausalGraphCanvas.vue'
import PlanDiffPanel from './PlanDiffPanel.vue'
import WaveGanttPanel from './WaveGanttPanel.vue'
import ReflectionInsightsPanel from './ReflectionInsightsPanel.vue'
import FederationCircuitDashboard from './FederationCircuitDashboard.vue'
import SupervisorTimelinePanel from './SupervisorTimelinePanel.vue'

const runId = ref('')
const loading = ref(false)
const loadingLatest = ref(false)
const activeTab = ref('canvas')
const panelKey = computed(() => runId.value || '__empty__')

async function loadLatestRun() {
  loadingLatest.value = true
  try {
    const resp = await engineClient.get<{ runs: Array<{ run_id: string }> }>('/v1/runs', { params: { limit: 1 } })
    const runs = resp.data?.runs || []
    if (runs.length) {
      runId.value = runs[0].run_id
      ElMessage.success(`已加载最新 Run: ${runs[0].run_id}`)
    } else {
      ElMessage.info('暂无 Run 数据，子面板将展示示例数据')
      runId.value = 'demo-latest'
    }
  } catch {
    ElMessage.warning('获取最新 Run 失败，子面板将展示示例数据')
    runId.value = 'demo-latest'
  } finally {
    loadingLatest.value = false
  }
}

async function loadAll() {
  loading.value = true
  await new Promise((r) => setTimeout(r, 200))
  loading.value = false
}

onMounted(() => {
  loadLatestRun()
})
</script>

<style lang="scss" scoped>
.phase31-console { padding: 16px; height: 100%; overflow: auto; }
.run-selector { margin-bottom: 12px; }
.selector-row { display: flex; align-items: center; gap: 12px; }
.main-tabs :deep(.el-tabs__content) { padding: 0; }
</style>