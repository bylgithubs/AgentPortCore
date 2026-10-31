<script setup lang="ts">
import { computed } from 'vue'

export interface MetaCognitionWaveResult {
  wave: number
  action: 'continue' | 'adjust' | 'pause' | 'abort'
  confidence: number
  reason: string
  qualityScore?: number
  adaptationNeeded?: boolean
}

const props = defineProps<{
  results: MetaCognitionWaveResult[]
  showHistory?: boolean
}>()

const emit = defineEmits<{
  (e: 'action', action: MetaCognitionWaveResult): void
}>()

const sorted = computed(() => {
  return [...props.results].sort((a, b) => b.wave - a.wave)
})

const actionColor: Record<string, { type: string; label: string }> = {
  continue: { type: 'success', label: '继续' },
  adjust: { type: 'warning', label: '调整' },
  pause: { type: '', label: '暂停' },
  abort: { type: 'danger', label: '中止' },
}

const avgConfidence = computed(() => {
  if (!props.results.length) return 0
  return props.results.reduce((s, r) => s + r.confidence, 0) / props.results.length
})

const actionCounts = computed(() => {
  const c: Record<string, number> = {}
  props.results.forEach(r => { c[r.action] = (c[r.action] || 0) + 1 })
  return c
})
</script>

<template>
  <div class="meta-cognition-panel">
    <div class="panel-header">
      <span class="brain-icon" aria-hidden="true">🧠</span>
      <span class="title">元认知评估</span>
      <el-tag size="small" type="info" effect="plain">
        {{ results.length }} wave · avg conf {{ (avgConfidence * 100).toFixed(0) }}%
      </el-tag>
    </div>

    <div v-if="results.length === 0" class="empty">
      等待元认知评估结果…
    </div>

    <div v-else class="wave-list">
      <div
        v-for="r in sorted"
        :key="r.wave"
        class="wave-item"
        :class="{ 'needs-adaptation': r.adaptationNeeded }"
      >
        <div class="wave-meta">
          <span class="wave-num">Wave {{ r.wave }}</span>
          <el-tag :type="(actionColor[r.action]?.type as any) || 'info'" size="small" effect="dark">
            {{ actionColor[r.action]?.label || r.action }}
          </el-tag>
          <span class="conf" :class="{ low: r.confidence < 0.5, high: r.confidence >= 0.8 }">
            {{ (r.confidence * 100).toFixed(0) }}%
          </span>
          <el-progress
            v-if="r.qualityScore !== undefined"
            :percentage="Math.round(r.qualityScore * 100)"
            :stroke-width="6"
            :color="r.qualityScore >= 0.8 ? '#67c23a' : r.qualityScore >= 0.5 ? '#e6a23c' : '#f56c6c'"
            class="quality-bar"
          />
        </div>
        <div class="reason">{{ r.reason }}</div>
        <el-button
          v-if="r.action !== 'continue'"
          size="small"
          type="primary"
          link
          @click="emit('action', r)"
        >
          执行 {{ actionColor[r.action]?.label || r.action }}
        </el-button>
      </div>
    </div>

    <div v-if="showHistory && Object.keys(actionCounts).length > 0" class="summary">
      <strong>动作统计:</strong>
      <span v-for="(cnt, act) in actionCounts" :key="act" class="count-item">
        {{ actionColor[act]?.label || act }} × {{ cnt }}
      </span>
    </div>
  </div>
</template>

<style scoped>
.brain-icon {
  font-size: 18px;
}
.meta-cognition-panel {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  overflow: hidden;
}
.panel-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  background: var(--el-fill-color-lighter);
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.brain-icon {
  color: var(--el-color-primary);
}
.title {
  font-weight: 600;
  font-size: 14px;
}
.empty {
  padding: 20px;
  text-align: center;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.wave-list {
  padding: 6px 0;
}
.wave-item {
  padding: 10px 14px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  font-size: 12px;
}
.wave-item:last-child {
  border-bottom: none;
}
.wave-item.needs-adaptation {
  background: var(--el-color-warning-light-9);
}
.wave-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.wave-num {
  font-family: monospace;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.conf {
  font-family: monospace;
  color: var(--el-color-success);
}
.conf.low { color: var(--el-color-danger); }
.conf.high { color: var(--el-color-success); font-weight: 600; }
.quality-bar {
  flex: 1;
  max-width: 120px;
}
.reason {
  color: var(--el-text-color-regular);
  line-height: 1.5;
}
.summary {
  padding: 8px 14px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  border-top: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-lighter);
}
.count-item {
  padding: 1px 6px;
  background: var(--el-fill-color);
  border-radius: 4px;
}
</style>