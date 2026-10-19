<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi } from '@/api/engine'
import type { RunSummary } from '@/types'

const threadId = ref('test-thread')
const loading = ref(false)
const runs = ref<RunSummary[]>([])

async function loadRuns() {
  loading.value = true
  try {
    runs.value = await engineApi.listRuns(threadId.value, 100)
  } catch (e: any) {
    ElMessage.error(e?.message || '加载 Run 列表失败')
  } finally {
    loading.value = false
  }
}

async function handleCancel(run: RunSummary) {
  await ElMessageBox.confirm(`确定取消 Run ${run.id}？`, '确认', { type: 'warning' })
  try {
    await engineApi.cancelRun(run.id, 'manual')
    ElMessage.success('已请求取消')
    loadRuns()
  } catch (e: any) {
    ElMessage.error(e?.message || '取消失败')
  }
}

const statusMap: Record<string, { type: string; label: string }> = {
  queued: { type: 'info', label: '排队中' },
  running: { type: 'primary', label: '执行中' },
  completed: { type: 'success', label: '已完成' },
  failed: { type: 'danger', label: '失败' },
  cancelled: { type: 'info', label: '已取消' },
  interrupted: { type: 'warning', label: '中断' },
}

onMounted(loadRuns)
</script>

<template>
  <div>
    <el-card>
      <template #header>
        <div class="toolbar">
          <el-input v-model="threadId" placeholder="thread_id" style="width: 300px" />
          <el-button type="primary" @click="loadRuns" :loading="loading">查询</el-button>
        </div>
      </template>

      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" />
        <el-table-column prop="agent_slug" label="Agent" width="150" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <el-tag :type="(statusMap[row.status]?.type as any) || 'info'">
              {{ statusMap[row.status]?.label || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempt_count" label="重试" width="80" />
        <el-table-column prop="created_at" label="创建时间" width="220" />
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button
              size="small"
              type="danger"
              :disabled="['completed', 'failed', 'cancelled'].includes(row.status)"
              @click="handleCancel(row)"
            >
              取消
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
}
</style>