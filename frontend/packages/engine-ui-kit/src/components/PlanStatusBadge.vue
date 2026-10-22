<script setup lang="ts">
import { computed } from 'vue'
import type { PlanStatus, StepStatus } from '@agentportcore/shared-lib'

const props = defineProps<{
  status: PlanStatus | StepStatus
  variant?: 'plan' | 'step'
  size?: 'small' | 'default' | 'large'
}>()

const _planMap: Record<PlanStatus, { type: string; label: string }> = {
  pending: { type: 'info', label: '待执行' },
  executing: { type: 'warning', label: '执行中' },
  paused: { type: '', label: '暂停' },
  completed: { type: 'success', label: '完成' },
  failed: { type: 'danger', label: '失败' },
  interrupted: { type: 'danger', label: '中断' },
}

const _stepMap: Record<StepStatus, { type: string; label: string }> = {
  pending: { type: 'info', label: '待执行' },
  running: { type: 'warning', label: '执行中' },
  paused: { type: '', label: '暂停' },
  completed: { type: 'success', label: '完成' },
  failed: { type: 'danger', label: '失败' },
  skipped: { type: 'info', label: '跳过' },
}

const resolved = computed(() => {
  if (props.variant === 'step') {
    return _stepMap[props.status as StepStatus] || { type: 'info', label: props.status }
  }
  return _planMap[props.status as PlanStatus] || { type: 'info', label: props.status }
})
</script>

<template>
  <el-tag :type="(resolved.type as any)" :size="size || 'small'" effect="light">
    {{ resolved.label }}
  </el-tag>
</template>