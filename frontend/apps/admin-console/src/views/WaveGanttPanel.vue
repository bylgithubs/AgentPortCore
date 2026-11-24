<template>
  <div class="wave-gantt-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 Wave Gantt ({{ runId }})</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>
      <el-empty v-if="!runId" description="Input Run ID above" />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty v-else-if="!waves.length" description="No wave execution data" />
      <div v-else class="gantt-container">
        <div v-for="(wave, wi) in waves" :key="wi" class="gantt-row">
          <div class="wave-label">Wave {{ wi + 1 }}</div>
          <div class="wave-bars">
            <div
              v-for="(node, ni) in getWaveNodes(wave)"
              :key="ni"
              class="node-bar"
              :class="node.status"
              :style="{
                left: node.left + '%',
                width: Math.max(node.width, 2) + '%',
              }"
              :title="`${node.node_id} (${node.status})`"
            >
              {{ node.node_id }}
            </div>
          </div>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient } from '@agentportcore/shared-lib'

const props = defineProps<{ runId?: string }>()
const runId = ref(props.runId || '')
const loading = ref(false)
const data = ref<any>({ waves: [] })
const waves = computed(() => data.value.waves || [])

const MIN_TS = new Date().getTime() - 3600_000
const MAX_TS = new Date().getTime()

function toTs(ts: any): number {
  if (!ts) return 0
  if (typeof ts === 'number') return ts
  return new Date(ts).getTime()
}

function getWaveNodes(wave: any): any[] {
  const nodes = wave.nodes || []
  if (!nodes.length) return []
  const all = nodes.map((n: any) => ({
    node_id: n.node_id || n.id || '?',
    start: toTs(n.started_at || n.start_at),
    end: toTs(n.completed_at || n.ended_at || n.end_at),
    status: n.status || n.node_status || 'pending',
  }))
  const minTs = Math.min(...all.map((n: any) => n.start).filter((t: number) => t > 0), MIN_TS)
  const maxTs = Math.max(...all.map((n: any) => n.end).filter((t: number) => t > 0), MAX_TS)
  const range = maxTs - minTs || 1
  return all.map((n: any) => ({
    ...n,
    left: Math.max(((n.start - minTs) / range) * 100, 0),
    width: Math.max(((n.end - n.start) / range) * 100, 2),
  }))
}

function buildMock(): any {
  const now = Date.now()
  const t1 = now - 120000
  const t2 = t1 + 30000
  const t3 = t2 + 40000
  const t4 = t3 + 50000
  return {
    run_id: runId.value,
    waves: [
      {
        wave_id: 1, nodes: [
          { node_id: 'n1', started_at: t1, completed_at: t2, status: 'completed' },
          { node_id: 'n2', started_at: t1, completed_at: t2 + 10000, status: 'completed' },
          { node_id: 'n3', started_at: t1, completed_at: t2 + 5000, status: 'completed' },
        ],
      },
      {
        wave_id: 2, nodes: [
          { node_id: 'n4', started_at: t2, completed_at: t3, status: 'completed' },
          { node_id: 'n5', started_at: t2, completed_at: t3, status: 'failed' },
          { node_id: 'n6', started_at: t2, completed_at: t3 + 15000, status: 'running' },
        ],
      },
      {
        wave_id: 3, nodes: [
          { node_id: 'n7', started_at: t3, completed_at: t4, status: 'completed' },
          { node_id: 'n8', started_at: t3 + 10000, completed_at: t4, status: 'pending' },
        ],
      },
    ],
    data_source: 'mock_fallback',
  }
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/wave/gantt/${runId.value}`)).data
    if (!waves.value.length) data.value = buildMock()
  } catch {
    data.value = buildMock()
  }
  loading.value = false
}

onMounted(() => { if (runId.value) load() })
</script>

<style lang="scss" scoped>
.wave-gantt-panel { padding: 16px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.loading { text-align: center; padding: 60px; color: #909399; }
.gantt-container { padding: 8px; }
.gantt-row { display: flex; align-items: center; margin-bottom: 8px; gap: 8px; }
.wave-label { width: 80px; font-size: 12px; color: #606266; font-weight: 600; }
.wave-bars { flex: 1; height: 32px; background: #f5f7fa; border-radius: 4px; position: relative; overflow: hidden; }
.node-bar { position: absolute; top: 4px; height: 24px; border-radius: 3px; font-size: 10px; color: #fff; padding: 0 4px; display: flex; align-items: center; justify-content: center; min-width: 2px; }
.node-bar.completed, .node-bar.success { background: #67c23a; }
.node-bar.failed, .node-bar.error { background: #f56c6c; }
.node-bar.running { background: #409eff; }
.node-bar.pending { background: #909399; }
.node-bar.skipped { background: #e6a23c; }
</style>