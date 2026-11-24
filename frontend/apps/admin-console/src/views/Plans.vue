<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted, computed } from 'vue'
import { ElMessage, ElBadge } from 'element-plus'
import { portApi } from '@agentportcore/shared-lib'
import { PlanStatusBadge, useAppI18n } from '@agentportcore/engine-ui-kit'
import type { PlanListItem, PlanDetailResponse } from '@agentportcore/shared-lib'

const loading = ref(false)
const { t } = useAppI18n()
const plans = ref<PlanListItem[]>([])
const selectedStatus = ref<string>('')
const polling = ref<ReturnType<typeof setInterval> | null>(null)
const activeStreams = ref<Map<string, () => void>>(new Map())
const streamStatuses = ref<Map<string, 'connecting' | 'open' | 'closed' | 'error'>>(new Map())

const drawerVisible = ref(false)
const detailLoading = ref(false)
const detail = ref<PlanDetailResponse | null>(null)

const page = ref(1)
const pageSize = ref(20)
const total = ref(0)

const statusFilter = computed(() => selectedStatus.value || undefined)

function buildMockPlans(): PlanListItem[] {
  const now = new Date()
  return [
    { plan_id: 'plan_demo_001', status: 'executing', plan_type: 'multi_agent_research', complexity_level: 'medium', n_steps: 5, tenant_id: 'default-tenant', created_at: new Date(now.getTime() - 600000).toISOString(), updated_at: new Date(now.getTime() - 120000).toISOString() },
    { plan_id: 'plan_demo_002', status: 'completed', plan_type: 'code_generation', complexity_level: 'low', n_steps: 3, tenant_id: 'default-tenant', created_at: new Date(now.getTime() - 3600000).toISOString(), updated_at: new Date(now.getTime() - 3000000).toISOString() },
    { plan_id: 'plan_demo_003', status: 'failed', plan_type: 'data_pipeline', complexity_level: 'high', n_steps: 8, tenant_id: 'default-tenant', created_at: new Date(now.getTime() - 7200000).toISOString(), updated_at: new Date(now.getTime() - 7000000).toISOString() },
    { plan_id: 'plan_demo_004', status: 'pending', plan_type: 'document_review', complexity_level: 'low', n_steps: 2, tenant_id: 'default-tenant', created_at: new Date(now.getTime() - 60000).toISOString(), updated_at: new Date(now.getTime() - 60000).toISOString() },
  ]
}

async function loadPlans() {
  loading.value = true
  try {
    const resp = await portApi.listPlans({
      status: statusFilter.value,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    const list = resp.plans
    if (!statusFilter.value && (!list || list.length === 0)) {
      plans.value = buildMockPlans()
      total.value = plans.value.length
    } else {
      plans.value = list
      total.value = resp.total
    }
  } catch (e: any) {
    plans.value = buildMockPlans()
    total.value = plans.value.length
  } finally {
    loading.value = false
  }
}

function startStream(planId: string) {
  if (activeStreams.value.has(planId)) return
  streamStatuses.value.set(planId, 'connecting')
  const close = portApi.streamPlanEvents(
    planId,
    () => {
      loadPlans()
    },
    undefined,
    {
      maxRetries: 10,
      onStatus: (s) => {
        streamStatuses.value.set(planId, s)
        if (s === 'closed') {
          activeStreams.value.delete(planId)
          streamStatuses.value.delete(planId)
        }
      },
    }
  )
  activeStreams.value.set(planId, close)
}

function stopAllStreams() {
  activeStreams.value.forEach((close) => close())
  activeStreams.value.clear()
  streamStatuses.value.clear()
}

function streamStatusOf(planId: string) {
  return streamStatuses.value.get(planId)
}

function streamStatusBadge(status: string | undefined): { text: string; type: string } {
  switch (status) {
    case 'connecting': return { text: t('plan.streamConnecting'), type: 'info' }
    case 'open': return { text: t('plan.streamOpen'), type: 'success' }
    case 'error': return { text: t('plan.streamReconnecting'), type: 'warning' }
    case 'closed': return { text: t('plan.streamClosed'), type: 'danger' }
    default: return { text: t('plan.streamNone'), type: 'info' }
  }
}

async function openDetail(planId: string) {
  drawerVisible.value = true
  detailLoading.value = true
  try {
    detail.value = await portApi.getPlanDetail(planId)
  } catch (e: any) {
  } finally {
    detailLoading.value = false
  }
}

function formatTime(ts: string | null | undefined) {
  if (!ts) return '-'
  const d = new Date(ts)
  return d.toLocaleString()
}

watch(selectedStatus, () => { page.value = 1; loadPlans() })
watch([page, pageSize], () => { loadPlans() })

onMounted(async () => {
  await loadPlans()
  polling.value = setInterval(loadPlans, 15000)
})

onUnmounted(() => {
  if (polling.value) clearInterval(polling.value)
  stopAllStreams()
})
</script>

<template>
  <div class="plans-view">
    <div class="toolbar">
      <div class="filters">
        <el-select v-model="selectedStatus" :placeholder="$t('plan.allStatus')" clearable style="width: 160px" @change="loadPlans">
          <el-option :label="$t('plan.pending')" value="pending" />
          <el-option :label="$t('plan.executing')" value="executing" />
          <el-option :label="$t('plan.paused')" value="paused" />
          <el-option :label="$t('plan.completed')" value="completed" />
          <el-option :label="$t('plan.failed')" value="failed" />
          <el-option :label="$t('plan.interrupted')" value="interrupted" />
        </el-select>
      </div>
      <el-button :loading="loading" @click="loadPlans">{{ $t('common.refresh') }}</el-button>
    </div>

    <el-table :data="plans" v-loading="loading" stripe style="width: 100%" row-key="plan_id">
      <el-table-column prop="plan_id" label="Plan ID" min-width="200">
        <template #default="{ row }">
          <code class="plan-id">{{ row.plan_id }}</code>
        </template>
      </el-table-column>
      <el-table-column :label="$t('common.status')" width="120">
        <template #default="{ row }">
          <PlanStatusBadge :status="row.status" variant="plan" />
        </template>
      </el-table-column>
      <el-table-column prop="plan_type" :label="$t('common.type')" width="200" show-overflow-tooltip />
      <el-table-column prop="complexity_level" :label="$t('plan.complexity')" width="100" align="center" />
      <el-table-column label="Steps" width="100" align="center">
        <template #default="{ row }">
          <el-badge :value="row.n_steps" type="primary" />
        </template>
      </el-table-column>
      <el-table-column prop="tenant_id" :label="$t('common.tenant')" width="120" />
      <el-table-column :label="$t('common.createTime')" width="180">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column :label="$t('common.updateTime')" width="180">
        <template #default="{ row }">{{ formatTime(row.updated_at) }}</template>
      </el-table-column>
      <el-table-column :label="$t('plan.realtimeStream')" width="130" align="center">
  <template #default="{ row }">
    <template v-if="streamStatusOf(row.plan_id)">
      <el-tag
        :type="streamStatusBadge(streamStatusOf(row.plan_id)).type as any"
        size="small"
        effect="light"
      >
        {{ streamStatusBadge(streamStatusOf(row.plan_id)).text }}
      </el-tag>
      <el-button
        size="small"
        link
        type="danger"
        style="margin-left: 4px;"
        @click="() => { const c = activeStreams.get(row.plan_id); c?.(); activeStreams.delete(row.plan_id); streamStatuses.delete(row.plan_id); }"
      >
        {{ $t('plan.streamStop') }}
      </el-button>
    </template>
    <el-button
      v-else-if="row.status === 'executing' || row.status === 'paused'"
      size="small"
      link
      type="primary"
      @click="startStream(row.plan_id)"
    >
      {{ $t('plan.streamListen') }}
    </el-button>
    <span v-else class="muted">-</span>
  </template>
</el-table-column>
      <el-table-column :label="$t('common.operation')" width="80" align="center">
        <template #default="{ row }">
          <el-button size="small" link type="primary" @click="openDetail(row.plan_id)">{{ $t('common.detail') }}</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-empty v-if="!loading && plans.length === 0" :description="$t('plan.noPlanData')" />

        <div class="pagination-wrap" v-if="total > 0">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50, 100]"
            :total="total"
            layout="total, sizes, prev, pager, next, jumper"
            background
          />
        </div>

        <el-drawer v-model="drawerVisible" size="520px" :title="detail?.plan_id ? `${$t('plan.planDetails')} — ${detail.plan_id.slice(-12)}` : $t('plan.planDetails')" direction="rtl">
      <div v-loading="detailLoading" class="drawer-content" v-if="detail">
        <el-descriptions :column="1" border>
          <el-descriptions-item :label="$t('common.type')">{{ detail.plan_type }}</el-descriptions-item>
          <el-descriptions-item :label="$t('common.status')">
        <PlanStatusBadge :status="detail.status" variant="plan" />
      </el-descriptions-item>
          <el-descriptions-item :label="$t('plan.complexity')">{{ detail.complexity_level }}</el-descriptions-item>
          <el-descriptions-item :label="$t('common.tenant')">{{ detail.tenant_id }}</el-descriptions-item>
          <el-descriptions-item :label="$t('common.createTime')">{{ formatTime(detail.created_at) }}</el-descriptions-item>
          <el-descriptions-item :label="$t('common.updateTime')">{{ formatTime(detail.updated_at) }}</el-descriptions-item>
        </el-descriptions>

        <el-divider content-position="left">Phase 6 Planner Info</el-divider>
        <div class="planner-info" v-if="detail.planner_source || detail.planner_reasoning || detail.baseline_plan_id">
          <div class="planner-tags">
            <el-tag :type="detail.planner_source === 'native_llm' ? 'success' : 'info'" effect="dark" size="small">
              Source: {{ detail.planner_source || 'legacy' }}
            </el-tag>
            <el-tag v-if="detail.build_strategy" type="warning" effect="plain" size="small">
              Strategy: {{ detail.build_strategy }}
            </el-tag>
            <el-tag v-if="detail.baseline_plan_id" type="primary" effect="plain" size="small">
              Baseline: {{ detail.baseline_similarity?.toFixed(3) || '-' }}
            </el-tag>
          </div>
          <div v-if="detail.planner_reasoning" class="planner-reasoning">
            <div class="reasoning-label">LLM Reasoning Chain</div>
            <pre class="reasoning-body">{{ detail.planner_reasoning }}</pre>
          </div>
        </div>
        <el-empty v-else description="Legacy Plan (no native planner)" :image-size="40" />

        <el-divider content-position="left">Steps ({{ detail.steps.length }})</el-divider>
        <div class="steps-list">
          <div v-for="(step, idx) in detail.steps" :key="step.step_id" class="step-card">
            <div class="step-header">
              <span class="step-idx">#{{ idx + 1 }}</span>
              <PlanStatusBadge :status="step.status" variant="step" size="small" />
            </div>
            <div class="step-title">{{ step.description || step.action || step.step_id }}</div>
            <div class="step-meta">
              <el-tag size="small" type="info" effect="plain" v-if="step.agent">Agent: {{ step.agent }}</el-tag>
              <el-tag size="small" type="info" effect="plain">Wave: {{ step.wave }}</el-tag>
            </div>
          </div>
          <el-empty v-if="detail.steps.length === 0" :description="$t('plan.noSteps')" :image-size="60" />
        </div>
      </div>
      <el-empty v-else-if="!detailLoading" :description="$t('run.loadFailed')" />
    </el-drawer>
  </div>
</template>

<style scoped>
.plans-view {
  padding: 16px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.toolbar { display: flex; gap: 12px; margin-bottom: 16px; align-items: center; }
.filters { display: flex; gap: 8px; flex: 1; }
.plan-id { font-size: 12px; color: #606266; }
.muted { color: #c0c4cc; font-size: 12px; }
.drawer-content { padding: 4px; }
.steps-list { display: flex; flex-direction: column; gap: 10px; }
.step-card { border: 1px solid #ebeef5; border-radius: 6px; padding: 10px 12px; }
.step-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.step-idx { font-weight: 600; color: #909399; font-size: 12px; }
.step-title { font-size: 13px; color: #303133; margin-bottom: 6px; }
.step-meta { display: flex; gap: 6px; }
.pagination-wrap { display: flex; justify-content: flex-end; margin-top: 12px; }
.planner-info { display: flex; flex-direction: column; gap: 10px; }
.planner-tags { display: flex; gap: 6px; flex-wrap: wrap; }
.planner-reasoning {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 10px 12px;
  background: #fafbfc;
}
.reasoning-label { font-size: 12px; color: #909399; margin-bottom: 6px; }
.reasoning-body {
  font-size: 12px;
  color: #606266;
  white-space: pre-wrap;
  word-break: break-all;
  margin: 0;
  max-height: 200px;
  overflow-y: auto;
}
</style>