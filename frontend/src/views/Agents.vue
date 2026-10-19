<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { engineApi } from '@/api/engine'
import type { AgentInfo } from '@/types'

const agents = ref<AgentInfo[]>([])
const loading = ref(false)

async function loadAgents() {
  loading.value = true
  try {
    const resp = await engineApi.listAgents()
    agents.value = resp.agents || []
  } catch (e: any) {
    ElMessage.error(e?.message || '加载 Agent 列表失败')
  } finally {
    loading.value = false
  }
}

onMounted(loadAgents)
</script>

<template>
  <el-card>
    <template #header>
      <div class="header-row">
        <span>Agent 列表</span>
        <el-button @click="loadAgents" :loading="loading">刷新</el-button>
      </div>
    </template>

    <el-table :data="agents" v-loading="loading">
      <el-table-column prop="agent_slug" label="标识" width="180" />
      <el-table-column prop="name" label="名称" width="180" />
      <el-table-column prop="description" label="描述" show-overflow-tooltip />
      <el-table-column label="能力" min-width="200">
        <template #default="{ row }">
          <el-tag v-for="cap in row.capabilities" :key="cap" size="small" style="margin-right: 4px;">
            {{ cap }}
          </el-tag>
          <span v-if="!row.capabilities?.length" style="color: #909399;">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="version" label="版本" width="100" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.is_active ? 'success' : 'info'">
            {{ row.is_active ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>

    <el-empty v-if="!loading && agents.length === 0" description="暂无 Agent，请通过 Engine API 注册" />
  </el-card>
</template>

<style scoped>
.header-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
</style>