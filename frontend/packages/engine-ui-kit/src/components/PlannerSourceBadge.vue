<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  source: string | null | undefined
  size?: 'small' | 'default' | 'large'
}>()

const sourceMap: Record<string, { type: string; label: string }> = {
  planner_agent: { type: 'primary', label: 'LLM 规划器' },
  native_planner: { type: 'primary', label: '原生规划器' },
  baseline_adaptation: { type: 'success', label: '基线适配' },
  baseline: { type: 'success', label: '基线' },
  human: { type: 'warning', label: '人工' },
  replanner: { type: 'danger', label: '重规划' },
}

const resolved = computed(() => {
  if (!props.source) return null
  return sourceMap[props.source] || { type: 'info', label: props.source }
})
</script>

<template>
  <el-tag
    v-if="resolved"
    :type="(resolved.type as any)"
    :size="size || 'small'"
    effect="plain"
    class="planner-source-badge"
  >
    {{ resolved.label }}
  </el-tag>
</template>

<style scoped>
.planner-source-badge {
  font-size: 11px;
  font-weight: 500;
}
</style>