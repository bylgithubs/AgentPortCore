<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted, computed } from 'vue'
import { ElMessage, ElMessageBox, ElBadge } from 'element-plus'
import { portApi } from '@agentportcore/shared-lib'
import { PlanStatusBadge, useAppI18n } from '@agentportcore/engine-ui-kit'
import type { PlanListItem, PlanDetailResponse, PlanState, PlanStepDetail } from '@agentportcore/shared-lib'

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

const PLAN_STATES: PlanState[] = ['pending', 'executing', 'paused', 'completed', 'failed', 'interrupted']
const planStateDraft = ref<PlanState>('pending')
const applyingState = ref(false)

const stepEditVisible = ref(false)
const editingStep = ref<Record<string, any> | null>(null)
const stepInsertVisible = ref(false)
const insertAfterStepId = ref<string | null>(null)
const insertForm = ref({ description: '', action: '', agent: '', wave: 1 })
const savingStep = ref(false)

const page = ref(1)
const pageSize = ref(20)
const total = ref(0)

const statusFilter = computed(() => selectedStatus.value || undefined)

async function loadPlans() {
  loading.value = true
  try {
    const resp = await portApi.listPlans({
      status: statusFilter.value,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    plans.value = resp.plans ?? []
    total.value = resp.total ?? plans.value.length
  } catch (e: any) {
    plans.value = []
    total.value = 0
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
    planStateDraft.value = (detail.value?.status as PlanState) || 'pending'
  } catch (e: any) {
  } finally {
    detailLoading.value = false
  }
}

async function reloadDetail() {
  if (!detail.value) return
  detailLoading.value = true
  try {
    detail.value = await portApi.getPlanDetail(detail.value.plan_id)
    planStateDraft.value = (detail.value?.status as PlanState) || 'pending'
  } catch (e: any) {
  } finally {
    detailLoading.value = false
  }
  loadPlans()
}

async function applyPlanState() {
  if (!detail.value) return
  applyingState.value = true
  try {
    await portApi.setPlanState(detail.value.plan_id, planStateDraft.value)
    ElMessage.success('计划状态已更新')
    reloadDetail()
  } catch (e: any) {
    ElMessage.error(e?.message || '更新状态失败')
  } finally {
    applyingState.value = false
  }
}

function openEditStep(step: PlanStepDetail) {
  editingStep.value = JSON.parse(JSON.stringify(step))
  stepEditVisible.value = true
}

async function saveEditStep() {
  if (!detail.value || !editingStep.value) return
  savingStep.value = true
  try {
    const stepId = editingStep.value.step_id
    await portApi.replacePlanStep(detail.value.plan_id, stepId, {
      step_id: stepId,
      step: editingStep.value,
    })
    ElMessage.success('步骤已更新')
    stepEditVisible.value = false
    reloadDetail()
  } catch (e: any) {
    ElMessage.error(e?.message || '更新步骤失败')
  } finally {
    savingStep.value = false
  }
}

async function deleteStep(step: PlanStepDetail) {
  if (!detail.value) return
  await ElMessageBox.confirm(`确认删除步骤 ${step.step_id}？此操作不可撤销。`, '删除步骤', { type: 'warning' })
  try {
    await portApi.deletePlanStep(detail.value.plan_id, step.step_id)
    ElMessage.success('步骤已删除')
    reloadDetail()
  } catch (e: any) {
    ElMessage.error(e?.message || '删除步骤失败')
  }
}

async function moveStep(index: number, direction: -1 | 1) {
  if (!detail.value) return
  const steps = detail.value.steps
  const target = index + direction
  if (target < 0 || target >= steps.length) return
  const order = steps.map((s) => s.step_id)
  ;[order[index], order[target]] = [order[target], order[index]]
  try {
    await portApi.reorderPlanSteps(detail.value.plan_id, order)
    reloadDetail()
  } catch (e: any) {
    ElMessage.error(e?.message || '重排失败')
  }
}

function openInsertStep(afterStepId: string | null) {
  insertAfterStepId.value = afterStepId
  insertForm.value = { description: '', action: '', agent: '', wave: 1 }
  stepInsertVisible.value = true
}

async function saveInsertStep() {
  if (!detail.value) return
  const f = insertForm.value
  if (!f.description.trim() && !f.action.trim()) {
    ElMessage.warning('请填写步骤描述或动作')
    return
  }
  savingStep.value = true
  try {
    const stepId = `step_${Date.now()}`
    const step: Record<string, any> = {
      step_id: stepId,
      description: f.description || null,
      action: f.action || null,
      agent: f.agent || null,
      wave: f.wave,
      status: 'pending',
      depends_on: [],
      result: {},
      metadata: {},
    }
    await portApi.insertPlanStep(detail.value.plan_id, {
      step_id: stepId,
      step,
      after_step_id: insertAfterStepId.value,
    })
    ElMessage.success('步骤已添加')
    stepInsertVisible.value = false
    reloadDetail()
  } catch (e: any) {
    ElMessage.error(e?.message || '添加步骤失败')
  } finally {
    savingStep.value = false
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

        <el-divider content-position="left">状态变更</el-divider>
        <div class="state-change">
          <el-select v-model="planStateDraft" style="width: 160px">
            <el-option v-for="s in PLAN_STATES" :key="s" :label="s" :value="s" />
          </el-select>
          <el-button type="primary" size="small" :loading="applyingState" @click="applyPlanState">应用</el-button>
        </div>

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

        <el-divider content-position="left">
          <div class="steps-divider">
            <span>Steps ({{ detail.steps.length }})</span>
            <el-button size="small" type="primary" link @click="openInsertStep(null)">+ 新增步骤</el-button>
          </div>
        </el-divider>
        <div class="steps-list">
          <div v-for="(step, idx) in detail.steps" :key="step.step_id" class="step-card">
            <div class="step-header">
              <span class="step-idx">#{{ idx + 1 }}</span>
              <PlanStatusBadge :status="step.status" variant="step" size="small" />
              <span class="step-id-code">{{ step.step_id }}</span>
              <div class="step-actions">
                <el-button size="small" link :disabled="idx === 0" @click="moveStep(idx, -1)">↑</el-button>
                <el-button size="small" link :disabled="idx === detail.steps.length - 1" @click="moveStep(idx, 1)">↓</el-button>
                <el-button size="small" link type="primary" @click="openEditStep(step)">编辑</el-button>
                <el-button size="small" link type="primary" @click="openInsertStep(step.step_id)">后插</el-button>
                <el-button size="small" link type="danger" @click="deleteStep(step)">删除</el-button>
              </div>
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

      <el-dialog v-model="stepEditVisible" title="编辑步骤" width="520px" append-to-body>
        <el-form v-if="editingStep" label-width="80px">
          <el-form-item label="Step ID">
            <el-input :model-value="editingStep.step_id" disabled />
          </el-form-item>
          <el-form-item label="描述">
            <el-input v-model="editingStep.description" type="textarea" :rows="3" />
          </el-form-item>
          <el-form-item label="动作">
            <el-input v-model="editingStep.action" />
          </el-form-item>
          <el-form-item label="Agent">
            <el-input v-model="editingStep.agent" />
          </el-form-item>
          <el-form-item label="Wave">
            <el-input-number v-model="editingStep.wave" :min="0" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="stepEditVisible = false">取消</el-button>
          <el-button type="primary" :loading="savingStep" @click="saveEditStep">保存</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="stepInsertVisible" :title="insertAfterStepId ? `在 ${insertAfterStepId} 后插入步骤` : '新增步骤'" width="520px" append-to-body>
        <el-form label-width="80px">
          <el-form-item label="描述" required>
            <el-input v-model="insertForm.description" type="textarea" :rows="3" placeholder="步骤要做什么" />
          </el-form-item>
          <el-form-item label="动作">
            <el-input v-model="insertForm.action" placeholder="可选：具体动作/工具" />
          </el-form-item>
          <el-form-item label="Agent">
            <el-input v-model="insertForm.agent" placeholder="可选：执行 Agent" />
          </el-form-item>
          <el-form-item label="Wave">
            <el-input-number v-model="insertForm.wave" :min="0" />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="stepInsertVisible = false">取消</el-button>
          <el-button type="primary" :loading="savingStep" @click="saveInsertStep">确定</el-button>
        </template>
      </el-dialog>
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
.state-change { display: flex; align-items: center; gap: 10px; padding: 0 2px; }
.steps-divider { display: flex; align-items: center; gap: 10px; }
.steps-list { display: flex; flex-direction: column; gap: 10px; }
.step-card { border: 1px solid #ebeef5; border-radius: 6px; padding: 10px 12px; }
.step-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
.step-idx { font-weight: 600; color: #909399; font-size: 12px; }
.step-id-code { font-size: 11px; color: #a0a4aa; font-family: monospace; }
.step-actions { margin-left: auto; display: flex; gap: 2px; }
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