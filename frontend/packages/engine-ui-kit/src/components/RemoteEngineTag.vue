<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  engineId: string
  engineType?: string | null
  region?: string | null
  latencyMs?: number | null
  size?: 'small' | 'default'
}>()

const typeMap: Record<string, { label: string; color: string }> = {
  remote: { label: '远端', color: 'var(--el-color-primary)' },
  local: { label: '本地', color: 'var(--el-color-success)' },
  hybrid: { label: '混合', color: 'var(--el-color-warning)' },
}

const resolved = computed(() => {
  return typeMap[props.engineType || ''] || { label: '联邦', color: 'var(--el-color-primary)' }
})

const latencyClass = computed(() => {
  if (!props.latencyMs) return ''
  if (props.latencyMs < 100) return 'latency-low'
  if (props.latencyMs < 500) return 'latency-mid'
  return 'latency-high'
})
</script>

<template>
  <div class="remote-engine-tag">
    <el-tag :size="size || 'small'" effect="dark" class="engine-tag">
      <span class="dot" :style="{ background: resolved.color }"></span>
      {{ resolved.label }} · {{ engineId }}
    </el-tag>
    <span v-if="region" class="region">{{ region }}</span>
    <span v-if="latencyMs !== null && latencyMs !== undefined" class="latency" :class="latencyClass">
      {{ latencyMs.toFixed(0) }}ms
    </span>
  </div>
</template>

<style scoped>
.remote-engine-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}
.engine-tag {
  font-family: monospace;
}
.dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  margin-right: 4px;
}
.region {
  color: var(--el-text-color-secondary);
  font-family: monospace;
}
.latency {
  font-family: monospace;
  font-weight: 500;
}
.latency-low { color: var(--el-color-success); }
.latency-mid { color: var(--el-color-warning); }
.latency-high { color: var(--el-color-danger); }
</style>