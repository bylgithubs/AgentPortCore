<script setup lang="ts">
import type { AgentInfo } from '@agentportcore/shared-lib'

const props = defineProps<{
  agent: AgentInfo
  selected?: boolean
}>()
</script>

<template>
  <div class="agent-card" :class="{ selected }">
    <div class="agent-header">
      <span class="agent-slug">{{ agent.agent_slug }}</span>
      <span style="display: flex; gap: 4px;">
        <el-tag v-if="agent.can_orchestrate" size="small" type="success" effect="dark">Orchestrator</el-tag>
        <el-tag v-if="agent.exposes_as_tool" size="small" type="warning" effect="plain">AsTool</el-tag>
      </span>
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