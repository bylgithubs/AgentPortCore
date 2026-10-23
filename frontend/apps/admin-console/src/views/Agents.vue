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
    agents.value = resp.agents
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
        <el-table-column label="风险等级" width="110">
          <template #default="{ row }">
            <el-tag :type="row.risk_level === 'low' ? 'success' : row.risk_level === 'medium' ? 'warning' : 'danger'" size="small">
              {{ row.risk_level }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small">
              {{ row.is_active ? '激活' : '停用' }}
            </el-tag>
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
</style>