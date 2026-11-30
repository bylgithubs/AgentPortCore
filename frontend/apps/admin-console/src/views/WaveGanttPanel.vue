<template>
  <div class="wave-gantt-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 Wave Gantt</span>
          <div class="header-actions">
            <el-select
              v-model="selectedRunId"
              filterable
              clearable
              placeholder="选择最近 Run"
              style="width: 340px"
              :loading="runsLoading"
            >
              <el-option
                v-for="r in runs"
                :key="r.id"
                :label="runLabel(r)"
                :value="r.id"
              />
            </el-select>
            <el-input
              v-model="manualRunId"
              placeholder="或手动输入 run_id"
              style="width: 220px"
              clearable
              @keyup.enter="applyManualRun"
            />
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>

      <el-alert
        v-if="data.note"
        :title="data.note"
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-empty
        v-if="!selectedRunId"
        :description="runsLoading ? '加载 Run 列表中…' : '暂无 Run，请先执行一次 Agent 运行'"
      />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty v-else-if="!waves.length" description="该 Run 暂无波次执行数据" />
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
import { ref, computed, watch, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient, type RunSummary } from '@agentportcore/shared-lib'
import { useRecentRuns } from '../composables/useRecentRuns'

const props = defineProps<{ runId?: string }>()
const { runs, loading: runsLoading, selectedRunId } = useRecentRuns({ initial: props.runId })
const manualRunId = ref('')
const loading = ref(false)
const data = ref<any>({ waves: [] })
const waves = computed(() => data.value.waves || [])

const MIN_TS = new Date().getTime() - 3600_000
const MAX_TS = new Date().getTime()

function runLabel(r: RunSummary): string {
  return `${r.agent_slug} · ${r.status} · ${r.id.slice(0, 8)}…`
}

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

function applyManualRun() {
  const v = manualRunId.value.trim()
  if (v) {
    selectedRunId.value = v
    load()
  }
}

watch(selectedRunId, (v) => {
  if (v) load()
})

async function load() {
  const rid = selectedRunId.value.trim()
  if (!rid) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/wave/gantt/${rid}`)).data
  } catch {
    data.value = { waves: [] }
  }
  loading.value = false
}

onMounted(() => {
  if (selectedRunId.value) load()
})
</script>

<style lang="scss" scoped>
.wave-gantt-panel { padding: 16px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.header-actions { display: flex; gap: 8px; align-items: center; }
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