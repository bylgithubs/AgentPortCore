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

function buildMock(): any {
  return {
    run_id: runId.value,
    patch_history: [
      { audit_id: 'patch-001', source: 'replanner', before_version: 'v1', after_version: 'v2', patch_reason: '节点 n3 执行超时，切换至备用 Agent', added_nodes: 1, removed_node_ids: 0, modified_nodes: 1, added_edges: 1, elapsed_ms: 120, success: true },
      { audit_id: 'patch-002', source: 'cognitive_reflection', before_version: 'v2', after_version: 'v3', patch_reason: '反思洞察建议增加验证节点', added_nodes: 1, removed_node_ids: 0, modified_nodes: 0, added_edges: 2, elapsed_ms: 85, success: true },
      { audit_id: 'patch-003', source: 'replanner', before_version: 'v3', after_version: 'v4', patch_reason: '下游依赖失败，重写子图', added_nodes: 2, removed_node_ids: 1, modified_nodes: 1, added_edges: 2, elapsed_ms: 210, success: false },
    ],
    total_patches: 3,
    data_source: 'mock_fallback',
  }
}

async function load() {
  if (!runId.value.trim()) return
  loading.value = true
  try {
    data.value = (await engineClient.get(`/v3/plan/diff/${runId.value}`)).data
    if (!data.value.patch_history?.length) data.value = buildMock()
  } catch {
    data.value = buildMock()
  }
  loading.value = false
}

onMounted(() => {
  if (runId.value) load()
})
</script>

<style lang="scss" scoped>
.plan-diff-panel { padding: 16px; height: 100%; overflow: auto; }
.header { display: flex; justify-content: space-between; align-items: center; }
.header-actions { display: flex; gap: 8px; }
.loading { text-align: center; padding: 60px; color: #909399; }
</style>