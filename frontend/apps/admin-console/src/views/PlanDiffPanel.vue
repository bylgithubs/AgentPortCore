<template>
  <div class="plan-diff-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 PlanDiff — Patch History</span>
          <div class="header-actions">
            <el-select
              v-model="selectedRunId"
              filterable
              clearable
              placeholder="选择最近 Run"
              style="width: 340px"
              :loading="runsLoading"
            >
              <el-option
                v-for="r in runs"
                :key="r.id"
                :label="runLabel(r)"
                :value="r.id"
              />
            </el-select>
            <el-input
              v-model="manualRunId"
              placeholder="或手动输入 run_id"
              style="width: 220px"
              clearable
              @keyup.enter="applyManualRun"
            />
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>

      <el-alert
        v-if="data.note"
        :title="data.note"
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-empty
        v-if="!selectedRunId"
        :description="runsLoading ? '加载 Run 列表中…' : '暂无 Run，请先执行一次 Agent 运行'"
      />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty
        v-else-if="!data.patch_history?.length"
        description="该 Run 暂无 Plan 变更记录"
      />
      <el-table v-else :data="data.patch_history" stripe size="small">
        <el-table-column prop="audit_id" label="ID" width="120" />
        <el-table-column prop="source" label="Source" width="130">
          <template #default="{ row }">
            <el-tag size="small" :type="sourceTagType(row.source)">{{ row.source }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="before_version" label="Before → After" width="120">
          <template #default="{ row }">
            <span>{{ row.before_version ?? '-' }} → {{ row.after_version ?? '-' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="patch_reason" label="Reason" show-overflow-tooltip />
        <el-table-column label="Patch Size" width="140">
          <template #default="{ row }">
            <el-tag v-if="row.added_nodes" size="small" type="success">+{{ row.added_nodes }}n</el-tag>
            <el-tag v-if="row.removed_node_ids" size="small" type="danger">-{{ row.removed_node_ids }}n</el-tag>
            <el-tag v-if="row.modified_nodes" size="small" type="warning">~{{ row.modified_nodes }}n</el-tag>
            <el-tag v-if="row.added_edges" size="small" type="primary">+{{ row.added_edges }}e</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="elapsed_ms" label="ms" width="80" />
        <el-table-column label="Status" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.success" type="success" size="small">OK</el-tag>
            <el-tag v-else type="danger" size="small" effect="dark">FAIL</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, watch, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient, type RunSummary } from '@agentportcore/shared-lib'
import { useRecentRuns } from '../composables/useRecentRuns'

const props = defineProps<{ runId?: string }>()
const { runs, loading: runsLoading, selectedRunId } = useRecentRuns({ initial: props.runId })
const manualRunId = ref('')
const loading = ref(false)
const data = ref<any>({ patch_history: [] })

function runLabel(r: RunSummary): string {
  return `${r.agent_slug} · ${r.status} · ${r.id.slice(0, 8)}…`
}

function sourceTagType(s: string): string {
  if (s === 'cognitive_reflection') return 'warning'
  if (s === 'replanner') return 'primary'
  return 'info'
}

function applyManualRun() {
  const v = manualRunId.value.trim()
  if (v) {
    selectedRunId.value = v
    load()
  }
}

watch(selectedRunId, (v) => {
  if (v) load()
})

async function load() {
  const rid = selectedRunId.value.trim()
  if (!rid) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/plan/diff/${rid}`)).data
  } catch {
    data.value = { patch_history: [] }
  }
  loading.value = false
}

onMounted(() => {
  if (selectedRunId.value) load()
})
</script>

<style lang="scss" scoped>
.plan-diff-panel { padding: 16px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.header-actions { display: flex; gap: 8px; align-items: center; }
.loading { text-align: center; padding: 60px; color: #909399; }
</style>