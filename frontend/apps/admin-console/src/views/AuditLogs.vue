<template>
  <div class="audit-logs">
    <el-card shadow="never">
      <template #header>
        <div class="card-header">
          <span>{{ $t('admin.auditLogs') }}</span>
          <el-button :icon="Refresh" circle @click="load" :loading="loading" />
        </div>
      </template>

      <el-form :inline="true" :model="filters" class="filter-form" @submit.prevent>
        <el-form-item label="事件类型">
          <el-input v-model="filters.event_type" placeholder="event_type" clearable style="width: 160px" />
        </el-form-item>
        <el-form-item label="层">
          <el-select v-model="filters.layer" placeholder="全部" clearable style="width: 140px">
            <el-option v-for="l in layers" :key="l" :label="l" :value="l" />
          </el-select>
        </el-form-item>
        <el-form-item label="操作">
          <el-input v-model="filters.action" placeholder="action" clearable style="width: 140px" />
        </el-form-item>
        <el-form-item label="资源类型">
          <el-input v-model="filters.resource_type" placeholder="resource_type" clearable style="width: 140px" />
        </el-form-item>
        <el-form-item label="用户">
          <el-input v-model="filters.uid" placeholder="uid" clearable style="width: 180px" />
        </el-form-item>
        <el-form-item label="租户">
          <el-input v-model="filters.tenant_id" placeholder="tenant_id" clearable style="width: 180px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="search" :loading="loading">查询</el-button>
          <el-button @click="reset">重置</el-button>
        </el-form-item>
      </el-form>

      <el-table
        :data="rows"
        v-loading="loading"
        border
        stripe
        size="small"
        style="width: 100%"
        :row-key="(row: AuditLogItem) => row.id"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <pre class="meta-json">{{ formatMeta(row.metadata) }}</pre>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="180" show-overflow-tooltip />
        <el-table-column prop="event_type" label="事件类型" width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.event_type || '-' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="layer" label="层" width="90" align="center" />
        <el-table-column prop="action" label="操作" width="120" show-overflow-tooltip />
        <el-table-column prop="result" label="结果" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="resultTagType(row.result)" size="small">{{ row.result || '-' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="resource_type" label="资源类型" width="130" show-overflow-tooltip />
        <el-table-column prop="resource_id" label="资源 ID" min-width="160" show-overflow-tooltip />
        <el-table-column prop="uid" label="用户" width="150" show-overflow-tooltip />
        <el-table-column prop="tenant_id" label="租户" width="150" show-overflow-tooltip />
        <el-table-column prop="ip" label="IP" width="140" show-overflow-tooltip />
      </el-table>

      <div class="pagination">
        <el-pagination
          background
          layout="total, prev, pager, next, jumper"
          :total="total"
          :page-size="pageSize"
          :current-page="currentPage"
          @current-change="onPageChange"
        />
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { auditApi } from '@agentportcore/shared-lib'
import type { AuditLogItem } from '@agentportcore/shared-lib'

const layers = ['rbac', 'rebac', 'abac', 'infra']

const loading = ref(false)
const rows = ref<AuditLogItem[]>([])
const total = ref(0)
const pageSize = ref(20)
const currentPage = ref(1)

const filters = reactive({
  tenant_id: '',
  uid: '',
  event_type: '',
  layer: '',
  resource_type: '',
  action: '',
})

function buildParams() {
  const offset = (currentPage.value - 1) * pageSize.value
  const params: Record<string, string | number> = { limit: pageSize.value, offset }
  for (const k of Object.keys(filters) as (keyof typeof filters)[]) {
    const v = filters[k]
    if (v) params[k] = v
  }
  return params
}

async function load() {
  loading.value = true
  try {
    const res = await auditApi.listLogs(buildParams())
    rows.value = res.items || []
    total.value = res.total || 0
  } finally {
    loading.value = false
  }
}

function search() {
  currentPage.value = 1
  load()
}

function reset() {
  filters.tenant_id = ''
  filters.uid = ''
  filters.event_type = ''
  filters.layer = ''
  filters.resource_type = ''
  filters.action = ''
  currentPage.value = 1
  load()
}

function onPageChange(p: number) {
  currentPage.value = p
  load()
}

function resultTagType(r?: string | null) {
  if (!r) return 'info'
  const v = r.toLowerCase()
  if (v === 'success' || v === 'allow' || v === 'ok') return 'success'
  if (v === 'deny' || v === 'denied' || v === 'fail' || v === 'failed' || v === 'error') return 'danger'
  return 'warning'
}

function formatMeta(m: Record<string, unknown> | null) {
  if (!m || !Object.keys(m).length) return '-'
  try {
    return JSON.stringify(m, null, 2)
  } catch {
    return String(m)
  }
}

onMounted(load)
</script>

<style lang="scss" scoped>
.audit-logs {
  padding: 16px;
  height: 100%;
  overflow: auto;
  .card-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .filter-form {
    margin-bottom: 8px;
    :deep(.el-form-item) {
      margin-bottom: 12px;
    }
  }
  .meta-json {
    margin: 0;
    padding: 10px 12px;
    background: #f5f7fa;
    border-radius: 4px;
    font-size: 12px;
    line-height: 1.5;
    white-space: pre-wrap;
    word-break: break-all;
    color: #303133;
    max-height: 260px;
    overflow: auto;
  }
  .pagination {
    margin-top: 12px;
    display: flex;
    justify-content: flex-end;
  }
}
</style>