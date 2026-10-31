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
            <el-card shadow="never">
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
          </el-col>
        </el-row>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue'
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

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    const data = (await engineClient.get<CheckpointDeltaResponse[] | CheckpointDeltaResponse>(
      `/v1/supervisor/checkpoints/${runId.value}`
    )).data
    snapshots.value = Array.isArray(data) ? data : [data]
    if (snapshots.value.length) {
      selectedIteration.value = Math.min(...snapshots.value.map(s => s.iteration))
    }
  } catch {
    snapshots.value = []
  } finally {
    loading.value = false
  }
}
</script>

<style lang="scss" scoped>
.checkpoint-page { padding: 24px; }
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
</style>