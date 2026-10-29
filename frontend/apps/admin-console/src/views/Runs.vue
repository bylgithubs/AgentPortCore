<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi, portApi } from '@agentportcore/shared-lib'
import { RunBadge, useAppI18n } from '@agentportcore/engine-ui-kit'
import type { RunSummary, RunEventItem } from '@agentportcore/shared-lib'

const threadId = ref('')
const loading = ref(false)
const runs = ref<RunSummary[]>([])
const eventsModal = ref<RunEventItem[]>([])
const eventsLoading = ref(false)
const showEventsDialog = ref(false)
const { t } = useAppI18n()
const inspectRunId = ref('')

async function loadRuns() {
  loading.value = true
  try {
    if (threadId.value) {
      const resp = await engineApi.listRuns(threadId.value, 100)
      runs.value = (resp as any).runs ?? resp
    } else {
      runs.value = []
      ElMessage.info(t('run.pleaseInputThreadId'))
    }
  } catch (e: any) {
    ElMessage.error(e?.message || t('run.loadFailed'))
  } finally {
    loading.value = false
  }
}

async function handleCancel(run: RunSummary) {
  await ElMessageBox.confirm(`${t('run.confirmCancelRun', { id: run.id })}`, t('run.confirmTitle'), { type: 'warning' })
  try {
    await engineApi.cancelRun(run.id, 'manual')
    ElMessage.success(t('run.cancelRequested'))
    loadRuns()
  } catch (e: any) {
    ElMessage.error(e?.message || t('run.cancelFailed'))
  }
}

async function inspectEvents(runId: string) {
  inspectRunId.value = runId
  eventsLoading.value = true
  showEventsDialog.value = true
  try {
    eventsModal.value = await engineApi.listRunEvents(runId, 50)
  } catch (e: any) {
    ElMessage.error(e?.message || t('run.loadEventsFailed'))
  } finally {
    eventsLoading.value = false
  }
}

const traceModal = ref<any>({})
const traceLoading = ref(false)
const showTraceDialog = ref(false)
const traceSessionId = ref('')

async function inspectTrace(runId: string) {
  traceSessionId.value = runId
  traceLoading.value = true
  showTraceDialog.value = true
  try {
    traceModal.value = await portApi.getExecutionTrace(runId)
  } catch (e: any) {
    traceModal.value = { error: e?.message || t('run.traceUnavailable') }
  } finally {
    traceLoading.value = false
  }
}

async function handleRollback(runId: string) {
  await ElMessageBox.confirm(`${t('run.confirmRollbackRun', { id: runId.slice(0, 16) })}…`, t('run.confirmTitle'), { type: 'warning' })
  try {
    await portApi.rollback({ plan_id: runId, checkpoint: 'manual-rollback' })
    ElMessage.success(t('run.rollbackSubmitted'))
  } catch (e: any) {
    ElMessage.error(e?.message || t('run.rollbackFailed'))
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
          <el-button type="primary" @click="loadRuns" :loading="loading">{{ $t('common.query') }}</el-button>
        </div>
      </template>

      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" show-overflow-tooltip />
        <el-table-column prop="agent_slug" label="Agent" width="150" />
        <el-table-column :label="$t('common.status')" width="180">
          <template #default="{ row }">
            <RunBadge :status="row.status" :attempt-count="row.attempt_count ?? 0" />
          </template>
        </el-table-column>
        <el-table-column prop="attempt_count" :label="$t('run.retryCount')" width="90">
          <template #default="{ row }">{{ row.attempt_count ?? 0 }}</template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('common.createTime')" width="220" />
        <el-table-column :label="$t('common.operation')" width="160">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="inspectEvents(row.id)">
              {{ $t('common.event') }}
            </el-button>
            <el-button size="small" link type="info" @click="inspectTrace(row.id)">Trace</el-button>
            <el-button size="small" link type="warning" @click="handleRollback(row.id)">Rollback</el-button>
            <el-button
              size="small" link type="danger"
              :disabled="['completed', 'failed', 'cancelled'].includes(row.status)"
              @click="handleCancel(row)"
            >{{ $t('common.cancel') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && runs.length === 0" :description="$t('run.noRunRecords')" />
    </el-card>

    <el-dialog v-model="showEventsDialog" :title="`${$t('run.runEvents')} — ${inspectRunId.slice(0, 16)}…`" width="700px">
      <el-table :data="eventsModal" v-loading="eventsLoading" style="width: 100%" max-height="400">
        <el-table-column prop="seq" label="Seq" width="60" />
        <el-table-column prop="event_type" :label="$t('run.eventType')" width="140" />
        <el-table-column label="Payload" show-overflow-tooltip>
          <template #default="{ row }">
            <code class="payload">{{ JSON.stringify(row.payload) }}</code>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('run.time')" width="180" />
      </el-table-column>
    </el-dialog>

    <el-dialog v-model="showTraceDialog" :title="`Execution Trace — ${traceSessionId.slice(0, 16)}…`" width="700px">
      <div v-loading="traceLoading" style="min-height: 200px">
        <pre v-if="traceModal && Object.keys(traceModal).length > 0" style="font-size: 12px; background: #f5f7fa; padding: 12px; border-radius: 4px; overflow: auto; max-height: 400px;">{{ JSON.stringify(traceModal, null, 2) }}</pre>
        <el-empty v-else :description="$t('run.noTraceData')" />
      </div>
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>
.runs-page {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; gap: 12px; align-items: center; }
.payload { font-size: 11px; color: #909399; }
</style>