<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { engineApi } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import type { RunSummary } from '@agentportcore/shared-lib'

const router = useRouter()
const { t } = useAppI18n()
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
  queued: { type: 'info', label: t('run.queued') },
  running: { type: 'primary', label: t('run.running') },
  completed: { type: 'success', label: t('run.completed') },
  failed: { type: 'danger', label: t('run.failed') },
  cancelled: { type: 'info', label: t('run.cancelled') },
}

onMounted(loadRuns)
</script>

<template>
  <div class="history-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <el-input v-model="threadId" :placeholder="$t('run.pleaseInputThreadId')" style="width: 320px" />
          <el-button type="primary" @click="loadRuns" :loading="loading">{{ $t('common.query') }}</el-button>
        </div>
      </template>
      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" show-overflow-tooltip />
        <el-table-column prop="agent_slug" label="Agent" width="140" />
        <el-table-column :label="$t('common.status')" width="110">
          <template #default="{ row }">
            <el-tag :type="(statusMap[row.status]?.type as any)" size="small">
              {{ statusMap[row.status]?.label || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempt_count" :label="$t('run.retryCount')" width="90" />
        <el-table-column prop="created_at" :label="$t('common.createTime')" width="200" />
        <el-table-column :label="$t('common.operation')" width="100">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push({ name: 'Chat', query: { thread: row.conversation_thread_id } })">
              {{ $t('common.open') }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && runs.length === 0" :description="$t('run.noRunRecords')" />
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