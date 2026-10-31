<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  branchType?: 'llm' | 'expr' | 'heuristic' | 'fallback' | null
  confidence?: number
  conditionHint?: string | null
  size?: 'small' | 'default'
}>()

const typeMap: Record<string, { type: string; label: string; icon?: string }> = {
  llm: { type: 'primary', label: 'LLM 条件' },
  expr: { type: 'success', label: '表达式' },
  heuristic: { type: 'warning', label: '启发式' },
  fallback: { type: 'info', label: '回退分支' },
}

const resolved = computed(() => {
  return typeMap[props.branchType || ''] || { type: 'info', label: '条件分支' }
})

const confColor = computed(() => {
  if (!props.confidence) return 'var(--el-text-color-secondary)'
  if (props.confidence >= 0.8) return 'var(--el-color-success)'
  if (props.confidence >= 0.5) return 'var(--el-color-warning)'
  return 'var(--el-color-danger)'
})
</script>

<template>
  <div class="condition-label">
    <el-tag :type="(resolved.type as any)" :size="size || 'small'" effect="light">
      {{ resolved.label }}
    </el-tag>
    <span v-if="confidence !== undefined && confidence !== null" class="confidence" :style="{ color: confColor }">
      conf {{ (confidence * 100).toFixed(0) }}%
    </span>
    <span v-if="conditionHint" class="hint" :title="conditionHint">
      {{ conditionHint.length > 40 ? conditionHint.slice(0, 40) + '…' : conditionHint }}
    </span>
  </div>
</template>

<style scoped>
.condition-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}
.confidence {
  font-weight: 500;
}
.hint {
  color: var(--el-text-color-secondary);
  font-style: italic;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>