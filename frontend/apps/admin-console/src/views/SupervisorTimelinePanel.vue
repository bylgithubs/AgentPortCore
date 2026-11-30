<template>
  <div class="supervisor-timeline-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 Supervisor Timeline ({{ runId }})</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>
      <el-empty v-if="!runId" description="Input Run ID above" />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty v-else-if="!items.length" description="No supervisor timeline data" />
      <el-timeline v-else>
        <el-timeline-item
          v-for="(item, i) in items"
          :key="i"
          :timestamp="formatTs(item.timestamp || item.time)"
          :type="timelineType(item.decision || item.supervisor_decision)"
          placement="top"
        >
          <div class="timeline-content">
            <div class="decision-badge">
              <el-tag :type="decisionTagType(item.decision || item.supervisor_decision)" effect="dark" size="small">
                {{ item.decision || item.supervisor_decision || '—' }}
              </el-tag>
              <span v-if="item.iteration !== undefined" class="iteration">iter={{ item.iteration }}</span>
              <span v-if="item.replan_count !== undefined" class="replan">replans={{ item.replan_count }}</span>
            </div>
            <div class="rationale">{{ item.rationale || item.supervisor_rationale || item.reason || '—' }}</div>
            <div v-if="item.suggested_action" class="suggested">
              <el-tag size="small" type="info">Suggested: {{ item.suggested_action }}</el-tag>
            </div>
          </div>
        </el-timeline-item>
      </el-timeline>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient } from '@agentportcore/shared-lib'

const props = defineProps<{ runId?: string }>()
const runId = ref(props.runId || '')
const loading = ref(false)
const data = ref<any>({ decisions: [], timeline: [], events: [] })

watch(() => props.runId, (v) => {
  if (v !== undefined && v !== runId.value) {
    runId.value = v
    load()
  }
})

const items = computed(() => {
  return data.value.decisions || data.value.timeline || data.value.events || []
})

function formatTs(ts: any): string {
  if (!ts) return ''
  const d = new Date(ts)
  return d.toLocaleTimeString() + '.' + String(d.getMilliseconds()).padStart(3, '0')
}

function timelineType(decision: string): string {
  const d = (decision || '').toUpperCase()
  if (d === 'FINISH') return 'success'
  if (d === 'REPLAN' || d === 'ABORT') return 'danger'
  return 'primary'
}

function decisionTagType(decision: string): string {
  const d = (decision || '').toUpperCase()
  if (d === 'FINISH') return 'success'
  if (d === 'REPLAN' || d === 'ABORT') return 'danger'
  return ''
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/supervisor/timeline/${runId.value}`)).data
  } catch {
    data.value = { decisions: [], timeline: [], events: [] }
  }
  loading.value = false
}

onMounted(() => { if (runId.value) load() })
</script>

<style lang="scss" scoped>
.supervisor-timeline-panel { padding: 16px; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.loading { text-align: center; padding: 60px; color: #909399; }
.timeline-content { padding: 4px 0; }
.decision-badge { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.iteration, .replan { font-size: 12px; color: #909399; }
.rationale { font-size: 13px; color: #606266; margin-bottom: 4px; }
.suggested { margin-top: 4px; }
</style>