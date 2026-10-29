<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { engineApi } from '@agentportcore/shared-lib'
import type { RunSummary } from '@agentportcore/shared-lib'

const router = useRouter()
const threadId = ref('thread-product-a-demo')
const runs = ref<RunSummary[]>([])
const loading = ref(false)

async function loadRuns() {
  loading.value = true
  try {
    const resp = await engineApi.listRuns(threadId.value, 50)
    runs.value = resp.runs
  } catch (e: any) {
    console.error(e?.message)
  } finally {
    loading.value = false
  }
}

const statusMap: Record<string, { type: string; label: string }> = {
  queued: { type: 'info', label: '排队中' },
  running: { type: 'primary', label: '执行中' },
  completed: { type: 'success', label: '已完成' },
  failed: { type: 'danger', label: '失败' },
  cancelled: { type: 'info', label: '已取消' },
}

onMounted(loadRuns)
</script>

<template>
  <div class="history-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <el-input v-model="threadId" placeholder="输入 thread_id 查询" style="width: 320px" />
          <el-button type="primary" @click="loadRuns" :loading="loading">查询</el-button>
        </div>
      </template>
      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" show-overflow-tooltip />
        <el-table-column prop="agent_slug" label="Agent" width="140" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="(statusMap[row.status]?.type as any)" size="small">
              {{ statusMap[row.status]?.label || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempt_count" label="重试次数" width="90" />
        <el-table-column prop="created_at" label="创建时间" width="200" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push({ name: 'Chat', query: { thread: row.conversation_thread_id } })">
              打开
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && runs.length === 0" description="该会话暂无 Run 记录" />
    </el-card>
  </div>
</template>

<style scoped>
.history-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; gap: 12px; align-items: center; }
</style>