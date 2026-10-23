<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { engineApi } from '@agentportcore/shared-lib'
import type { AgentInfo } from '@agentportcore/shared-lib'

const agents = ref<AgentInfo[]>([])
const loading = ref(false)
const detailAgent = ref<AgentInfo | null>(null)

async function loadAgents() {
  loading.value = true
  try {
    const resp = await engineApi.listAgents()
    agents.value = Array.isArray(resp) ? resp : (resp as any).agents ?? []
  } catch {
    agents.value = []
  } finally {
    loading.value = false
  }
}

onMounted(loadAgents)
</script>

<template>
  <div class="agents-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <span>Agent 列表</span>
          <el-button size="small" @click="loadAgents" :loading="loading">刷新</el-button>
        </div>
      </template>

      <el-table :data="agents" v-loading="loading" style="width: 100%">
        <el-table-column prop="agent_slug" label="Slug" width="160" />
        <el-table-column prop="name" label="名称" width="160" />
        <el-table-column prop="description" label="描述" show-overflow-tooltip />
        <el-table-column label="能力" min-width="280">
          <template #default="{ row }">
            <el-tag
              v-for="cap in (row.capabilities ?? [])"
              :key="cap"
              size="small"
              effect="plain"
              style="margin-right: 6px; margin-bottom: 2px;"
            >{{ cap }}</el-tag>
            <span v-if="!row.capabilities?.length" class="muted">-</span>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && agents.length === 0" description="暂无 Agent" />
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.agents-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #c0c4cc; font-size: 12px; }
</style>