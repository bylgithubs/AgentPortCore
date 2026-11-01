<template>
  <div class="plan-diff-panel">
    <el-card>
      <template #header>
        <div class="header">
          <span>Phase 31 PlanDiff — Patch History ({{ runId }})</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>
      <el-empty v-if="!runId" description="Input Run ID above" />
      <div v-else-if="loading" class="loading">Loading...</div>
      <el-empty v-else-if="!data.patch_history?.length" description="No patch history for this run" />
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
import { ref, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { engineClient } from '@agentportcore/shared-lib'

const props = defineProps<{ runId?: string }>()
const runId = ref(props.runId || '')
const loading = ref(false)
const data = ref<any>({ patch_history: [] })

function sourceTagType(s: string): string {
  if (s === 'cognitive_reflection') return 'warning'
  if (s === 'replanner') return 'primary'
  return 'info'
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/plan/diff/${runId.value}`)).data
  } catch {}
  loading.value = false
}

onMounted(() => {
  if (runId.value) load()
})
</script>

<style lang="scss" scoped>
.plan-diff-panel { padding: 16px; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.loading { text-align: center; padding: 60px; color: #909399; }
</style>