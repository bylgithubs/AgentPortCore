<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  status: string
  attemptCount?: number
  size?: 'small' | 'default' | 'large'
}>()

const statusMap: Record<string, { type: string; label: string; color?: string }> = {
  queued: { type: 'info', label: '排队中' },
  running: { type: 'primary', label: '执行中' },
  completed: { type: 'success', label: '已完成' },
  failed: { type: 'danger', label: '失败' },
  cancelled: { type: 'info', label: '已取消' },
  interrupted: { type: 'warning', label: '中断' },
}

const resolved = computed(() => statusMap[props.status] || { type: 'info', label: props.status })
const retryTag = computed(() => props.attemptCount && props.attemptCount > 0 ? `重试×${props.attemptCount}` : null)
</script>

<template>
  <div class="run-badge">
    <el-tag :type="(resolved.type as any)" :size="size || 'small'" effect="dark">
      {{ resolved.label }}
    </el-tag>
    <el-tag v-if="retryTag" type="warning" size="small" effect="plain" class="retry-tag">
      {{ retryTag }}
    </el-tag>
  </div>
</template>

<style scoped>
.run-badge {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}
.retry-tag {
  font-size: 11px;
}
</style>