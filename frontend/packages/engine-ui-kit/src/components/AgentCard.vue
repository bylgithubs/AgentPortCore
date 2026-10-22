<script setup lang="ts">
import { computed } from 'vue'
import type { AgentInfo } from '@agentportcore/shared-lib'

const props = defineProps<{
  agent: AgentInfo
  selected?: boolean
}>()

const riskColor = computed(() => {
  const map: Record<string, string> = { low: 'success', medium: 'warning', high: 'danger' }
  return map[props.agent.risk_level] || 'info'
})
</script>

<template>
  <div class="agent-card" :class="{ selected }">
    <div class="agent-header">
      <span class="agent-slug">{{ agent.agent_slug }}</span>
      <el-tag :type="riskColor" size="small" effect="plain">{{ agent.risk_level }}</el-tag>
    </div>
    <div class="agent-desc">{{ agent.description || '无描述' }}</div>
    <div class="agent-meta">
      <el-tag v-for="cap in agent.capabilities?.slice(0, 3)" :key="cap" size="small" type="info">
        {{ cap }}
      </el-tag>
    </div>
  </div>
</template>

<style scoped>
.agent-card {
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 12px 16px;
  cursor: pointer;
  transition: all 0.2s;
  background: #fff;

  &:hover { border-color: #409eff; }
  &.selected { border-color: #409eff; background: #ecf5ff; }

  .agent-header {
    display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;
    .agent-slug { font-weight: 600; font-size: 14px; }
  }
  .agent-desc { font-size: 12px; color: #909399; margin-bottom: 8px; min-height: 20px; }
  .agent-meta { display: flex; gap: 4px; flex-wrap: wrap; }
}
</style>