<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi } from '@agenthexcore/shared-lib'
import { RunBadge } from '@agenthexcore/engine-ui-kit'
import type { RunSummary, RunEventItem } from '@agenthexcore/shared-lib'

const threadId = ref('')
const loading = ref(false)
const runs = ref<RunSummary[]>([])
const eventsModal = ref<RunEventItem[]>([])
const eventsLoading = ref(false)
const showEventsDialog = ref(false)
const inspectRunId = ref('')

async function loadRuns() {
  loading.value = true
  try {
    if (threadId.value) {
      runs.value = await engineApi.listRuns(threadId.value, 100)
    } else {
      runs.value = []
      ElMessage.info('请输入 thread_id 查询')
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '加载失败')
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

async function inspectEvents(runId: string) {
  inspectRunId.value = runId
  eventsLoading.value = true
  showEventsDialog.value = true
  try {
    eventsModal.value = await engineApi.listRunEvents(runId, 50)
  } catch (e: any) {
    ElMessage.error(e?.message || '加载事件失败')
  } finally {
    eventsLoading.value = false
  }
}

onMounted(() => {
  const params = new URLSearchParams(window.location.search)
  threadId.value = params.get('thread') || ''
  if (threadId.value) loadRuns()
})
</script>

<template>
  <div class="runs-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <el-input v-model="threadId" placeholder="thread_id" style="width: 320px" clearable />
          <el-button type="primary" @click="loadRuns" :loading="loading">查询</el-button>
        </div>
      </template>

      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" show-overflow-tooltip />
        <el-table-column prop="agent_slug" label="Agent" width="150" />
        <el-table-column label="状态" width="180">
          <template #default="{ row }">
            <RunBadge :status="row.status" :attempt-count="row.attempt_count" />
          </template>
        </el-table-column>
        <el-table-column prop="attempt_count" label="重试次数" width="90" />
        <el-table-column prop="created_at" label="创建时间" width="220" />
        <el-table-column label="操作" width="160">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="inspectEvents(row.id)">
              事件
            </el-button>
            <el-button
              size="small" link type="danger"
              :disabled="['completed', 'failed', 'cancelled'].includes(row.status)"
              @click="handleCancel(row)"
            >取消</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && runs.length === 0" description="暂无 Run 记录，请先创建 Run" />
    </el-card>

    <el-dialog v-model="showEventsDialog" :title="`Run 事件 — ${inspectRunId.slice(0, 16)}…`" width="700px">
      <el-table :data="eventsModal" v-loading="eventsLoading" style="width: 100%" max-height="400">
        <el-table-column prop="seq" label="Seq" width="60" />
        <el-table-column prop="event_type" label="事件类型" width="140" />
        <el-table-column label="Payload" show-overflow-tooltip>
          <template #default="{ row }">
            <code class="payload">{{ JSON.stringify(row.payload) }}</code>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="180" />
      </el-table>
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>
.runs-page { padding: 24px; }
.toolbar { display: flex; gap: 12px; align-items: center; }
.payload { font-size: 11px; color: #909399; }
</style>