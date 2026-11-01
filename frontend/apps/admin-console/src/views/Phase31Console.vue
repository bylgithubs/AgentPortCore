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
        <el-tag type="success" effect="dark">Phase 31 V3 Console</el-tag>
      </div>
    </el-card>

    <el-tabs v-model="activeTab" type="border-card" class="main-tabs">
      <el-tab-pane label="DAG Canvas" name="canvas">
        <CausalGraphCanvas :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Supervisor Timeline" name="timeline">
        <SupervisorTimelinePanel :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Plan Diff (Patch History)" name="diff">
        <PlanDiffPanel :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Wave Gantt" name="gantt">
        <WaveGanttPanel :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Reflection Insights" name="reflection">
        <ReflectionInsightsPanel :run-id="runId" />
      </el-tab-pane>
      <el-tab-pane label="Federation Circuit" name="federation">
        <FederationCircuitDashboard />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import CausalGraphCanvas from './CausalGraphCanvas.vue'
import PlanDiffPanel from './PlanDiffPanel.vue'
import WaveGanttPanel from './WaveGanttPanel.vue'
import ReflectionInsightsPanel from './ReflectionInsightsPanel.vue'
import FederationCircuitDashboard from './FederationCircuitDashboard.vue'
import SupervisorTimelinePanel from './SupervisorTimelinePanel.vue'

const runId = ref('')
const loading = ref(false)
const activeTab = ref('canvas')

async function loadAll() {
  loading.value = true
  await new Promise((r) => setTimeout(r, 300))
  loading.value = false
}
</script>

<style lang="scss" scoped>
.phase31-console { padding: 16px; }
.run-selector { margin-bottom: 12px; }
.selector-row { display: flex; align-items: center; gap: 12px; }
.main-tabs :deep(.el-tabs__content) { padding: 0; }
</style>
