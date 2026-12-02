<script setup lang="ts">
import { ref, onMounted, computed, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi, portApi } from '@agentportcore/shared-lib'
import { RunBadge, useAppI18n } from '@agentportcore/engine-ui-kit'
import type { RunSummary, RunEventItem } from '@agentportcore/shared-lib'

const EVENT_TYPE_LABEL: Record<string, string> = {
  dag_plan: '📋 DAG规划',
  dag_node_start: '▶️ 节点启动',
  dag_node_completed: '✅ 节点完成',
  dag_node_failed: '❌ 节点失败',
  dag_replan_triggered: '🔄 重规划触发',
  dag_plan_complete: '🏁 DAG完成',
  run_started: '🚀 Run启动',
  run_completed: '💯 Run完成',
  run_failed: '💥 Run失败',
  run_cancelled: '⛔ Run取消',
}

const REPLAN_STRATEGY_LABEL: Record<string, { label: string; color: string }> = {
  s1_retry_same_agent: { label: 'S1 同Agent重试', color: '#409eff' },
  s2_switch_agent: { label: 'S2 切换Agent', color: '#67c23a' },
  s3_skip_node_verify: { label: 'S3 跳过节点', color: '#e6a23c' },
  s4_rewrite_subgraph: { label: 'S4 重写子图', color: '#f56c6c' },
  heuristic: { label: '启发式判定', color: '#909399' },
  llm: { label: 'LLM判定', color: '#909399' },
}

function eventTypeLabel(ev: RunEventItem): string {
  const raw = (ev.event_type || '').replace('dag_', '')
  return EVENT_TYPE_LABEL[ev.event_type || ''] || raw || 'event'
}

function replanStrategyTag(payload: any): { label: string; color: string } | null {
  if (!payload) return null
  const s = payload.replan_strategy || payload.strategy || ''
  if (!s) return null
  return REPLAN_STRATEGY_LABEL[s] || { label: s, color: '#909399' }
}

function formatDagPlanSummary(payload: any): string {
  if (!payload) return ''
  const totalNodes = (payload.nodes || []).length
  const totalWaves = payload.total_waves ?? payload.waves ?? '?'
  const primaryAgent = payload.primary_agent ?? '?'
  const complexity = payload.complexity_level ?? '?'
  const src = payload.complexity_source ?? 'heuristic'
  const conf = payload.complexity_confidence
  const planMemHit = payload.plan_memory_hit ? '⚡记忆命中' : ''
  const confStr = conf != null ? `(${src} conf=${(conf * 100).toFixed(0)}%)` : `(${src})`
  return `primary=${primaryAgent} complexity=${complexity}${confStr} nodes=${totalNodes} waves=${totalWaves} ${planMemHit}`.trim()
}

function formatReplanSummary(payload: any): string {
  if (!payload) return ''
  const round = payload.replan_round ?? payload.replan_count ?? '?'
  const failed = payload.failed_node ?? '?'
  const strategy = payload.replan_strategy ?? payload.strategy ?? '?'
  const newNodes = payload.new_plan?.nodes?.length ?? '?'
  return `round=${round} failed=${failed} strategy=${strategy} new_nodes=${newNodes}`
}

function eventSummary(ev: RunEventItem): string {
  const payload = typeof ev.payload === 'string' ? (() => { try { return JSON.parse(ev.payload) } catch { return null } })() : ev.payload
  switch (ev.event_type) {
    case 'dag_plan': return formatDagPlanSummary(payload)
    case 'dag_replan_triggered': return formatReplanSummary(payload)
    case 'dag_node_start':
    case 'dag_node_completed':
    case 'dag_node_failed': {
      const inst = payload?.instance_id ? ` inst=${payload.instance_id}` : ''
      const ab = payload?.assigned_by && payload.assigned_by !== 'default' ? ` by=${payload.assigned_by}` : ''
      return `${payload?.node_id ?? '?'} agent=${payload?.agent_slug ?? '?'}${inst}${ab}`
    }
    case 'dag_plan_complete':
      return `total_nodes=${payload?.total_nodes ?? '?'} completed=${payload?.completed ?? '?'} failed=${payload?.failed ?? '?'}`
    default:
      return typeof payload === 'object' ? JSON.stringify(payload).slice(0, 120) : String(payload || '').slice(0, 120)
  }
}

const threadId = ref('')
const loading = ref(false)
const runs = ref<RunSummary[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const { t } = useAppI18n()
const eventsModal = ref<RunEventItem[]>([])
const eventsNamespaceFilter = ref<string>('all')
const eventsLoading = ref(false)
const showEventsDialog = ref(false)
const inspectRunId = ref('')

const namespaceFilters = [
  { value: 'all', label: '全部' },
  { value: 'wf', label: '外壳 wf' },
  { value: 'kernel', label: '内核 kernel' },
  { value: 'subflow', label: '子流程 subflow' },
]

function eventNamespace(eventType: string): string {
  if (!eventType) return 'wf'
  if (eventType.startsWith('kernel.')) return 'kernel'
  if (eventType.includes('.subflow.') || eventType.startsWith('subflow.')) return 'subflow'
  return 'wf'
}

const filteredEvents = computed(() => {
  if (eventsNamespaceFilter.value === 'all') return eventsModal.value
  return eventsModal.value.filter((e: any) => eventNamespace(e.event_type) === eventsNamespaceFilter.value)
})

function namespaceTagType(ns: string): string {
  switch (ns) {
    case 'kernel': return 'warning'
    case 'subflow': return 'info'
    default: return 'primary'
  }
}

function namespaceLabel(ns: string): string {
  switch (ns) {
    case 'kernel': return 'kernel'
    case 'subflow': return 'subflow'
    default: return 'wf'
  }
}

const dagPlanEvents = computed(() =>
  eventsModal.value.filter((e: any) => e.event_type === 'dag_plan')
)

const queryTick = ref(0)

async function loadRuns() {
  loading.value = true
  try {
    const resp = await engineApi.listAllRuns({
      thread_id: threadId.value || undefined,
      limit: pageSize.value,
      offset: (page.value - 1) * pageSize.value,
    })
    runs.value = (resp.runs ?? []) as RunSummary[]
    total.value = resp.total ?? runs.value.length
  } catch (e: any) {
    runs.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function onQuery() {
  page.value = 1
  queryTick.value++
}

function onSizeChange() {
  page.value = 1
}

function filterByThread(tid: string) {
  threadId.value = tid
  onQuery()
}

watch([page, pageSize, queryTick], () => {
  loadRuns()
})

async function handleCancel(run: RunSummary) {
  await ElMessageBox.confirm(`${t('run.confirmCancelRun', { id: run.id })}`, t('run.confirmTitle'), { type: 'warning' })
  try {
    await engineApi.cancelRun(run.id, 'manual')
    ElMessage.success(t('run.cancelRequested'))
    loadRuns()
  } catch (e: any) {
  }
}

async function handleResume(run: RunSummary) {
  await ElMessageBox.confirm(
    `确认恢复运行 ${run.id.slice(0, 16)}…？将从最近的 checkpoint 重新入队执行。`,
    '恢复运行',
    { type: 'warning' }
  )
  try {
    const res = await engineApi.resumeRun(run.id)
    if (res?.resumed) {
      ElMessage.success(res.from_checkpoint ? '已从 checkpoint 恢复运行' : '已重新入队运行')
    } else {
      ElMessage.warning('当前状态不可恢复（仅 failed / interrupted 可恢复）')
    }
    loadRuns()
  } catch (e: any) {
    ElMessage.error(e?.message || '恢复运行失败')
  }
}

async function inspectEvents(runId: string) {
  inspectRunId.value = runId
  eventsLoading.value = true
  showEventsDialog.value = true
  try {
    eventsModal.value = await engineApi.listRunEvents(runId, 50)
  } catch (e: any) {
  } finally {
    eventsLoading.value = false
  }
}

const traceModal = ref<any>({})
const traceLoading = ref(false)
const showTraceDialog = ref(false)
const traceSessionId = ref('')

const expandedSubflowRunId = ref<string | null>(null)
const subflowEvents = ref<RunEventItem[]>([])
const subflowEventsLoading = ref(false)

async function toggleSubflowExpand(row: any) {
  const payload = typeof row.payload === 'string' ? (() => { try { return JSON.parse(row.payload) } catch { return null } })() : row.payload
  const subflowRunId = payload?.subflow_run_id
  if (!subflowRunId) return
  if (expandedSubflowRunId.value === subflowRunId) {
    expandedSubflowRunId.value = null
    return
  }
  expandedSubflowRunId.value = subflowRunId
  subflowEventsLoading.value = true
  try {
    subflowEvents.value = await engineApi.listRunEvents(subflowRunId, 100)
  } catch (e: any) {
    subflowEvents.value = []
  } finally {
    subflowEventsLoading.value = false
  }
}

function isSubflowRow(row: any): boolean {
  return row.event_type === 'subflow_started' || row.event_type === 'subflow_completed'
}

function getSubflowRunId(row: any): string | null {
  const payload = typeof row.payload === 'string' ? (() => { try { return JSON.parse(row.payload) } catch { return null } })() : row.payload
  return payload?.subflow_run_id || null
}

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

const extLinksCache = ref<Record<string, Record<string, string>>>({})

async function openTraceExternal(runId: string, target: string) {
  if (!extLinksCache.value[runId]) {
    try {
      const res = await portApi.getTraceViewLinks(runId)
      extLinksCache.value[runId] = res.links || {}
    } catch (e: any) {
      ElMessage.error(e?.message || '获取跳转链接失败')
      return
    }
  }
  const url = extLinksCache.value[runId][target]
  if (url) window.open(url, '_blank', 'noopener')
  else ElMessage.warning('该系统未配置跳转链接')
}

async function handleRollback(runId: string) {
  await ElMessageBox.confirm(`${t('run.confirmRollbackRun', { id: runId.slice(0, 16) })}…`, t('run.confirmTitle'), { type: 'warning' })
  try {
    await portApi.rollback({ plan_id: runId, checkpoint: 'manual-rollback' })
    ElMessage.success(t('run.rollbackSubmitted'))
  } catch (e: any) {
  }
}

const feedbackRunId = ref('')
const feedbackScore = ref(0.8)
const feedbackComment = ref('')
const showFeedbackDialog = ref(false)
const feedbackLoading = ref(false)

async function handleFeedback(run: RunSummary) {
  feedbackRunId.value = run.id
  feedbackScore.value = 0.8
  feedbackComment.value = ''
  showFeedbackDialog.value = true
}

async function submitFeedback() {
  feedbackLoading.value = true
  try {
    await portApi.applyPlanFeedback({
      plan_id: feedbackRunId.value,
      score: feedbackScore.value,
      comment: feedbackComment.value || undefined,
    })
    ElMessage.success('✅ Feedback 已提交，将影响后续相似 Plan 的推荐排序')
    showFeedbackDialog.value = false
  } catch (e: any) {
  } finally {
    feedbackLoading.value = false
  }
}

onMounted(() => {
  const params = new URLSearchParams(window.location.search)
  threadId.value = params.get('thread') || ''
  const traceId = params.get('trace_id')
  if (traceId) inspectTrace(traceId)
  loadRuns()
})
</script>

<template>
  <div class="runs-page">
    <el-card>
      <template #header>
        <div class="toolbar">
          <el-input v-model="threadId" placeholder="thread_id" style="width: 320px" clearable />
          <el-button type="primary" @click="onQuery" :loading="loading">{{ $t('common.query') }}</el-button>
        </div>
      </template>

      <el-table :data="runs" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="Run ID" width="220" show-overflow-tooltip />
        <el-table-column prop="thread_id" label="Thread ID" width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="thread-id-cell" :title="row.thread_id" @click="filterByThread(row.thread_id)">
              {{ row.thread_id }}
            </span>
          </template>
        </el-table-column>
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
        <el-table-column :label="$t('common.operation')" width="400">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="inspectEvents(row.id)">
              {{ $t('common.event') }}
            </el-button>
            <el-button size="small" link type="info" @click="inspectTrace(row.id)">Trace</el-button>
            <el-dropdown trigger="click">
              <el-button size="small" link type="primary">外链</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item @click="openTraceExternal(row.id, 'grafana_tempo')">Grafana 链路</el-dropdown-item>
                  <el-dropdown-item @click="openTraceExternal(row.id, 'langfuse')">Langfuse 语义</el-dropdown-item>
                  <el-dropdown-item @click="openTraceExternal(row.id, 'audit_console')">自研审计</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-button size="small" link type="warning" @click="handleRollback(row.id)">Rollback</el-button>
            <el-button
              size="small" link type="success"
              :disabled="!['failed', 'interrupted'].includes(row.status)"
              @click="handleResume(row)"
            >恢复</el-button>
            <el-button
              size="small" link type="success"
              :disabled="row.status !== 'completed' && row.status !== 'failed'"
              @click="handleFeedback(row)"
            >👍Feedback</el-button>
            <el-button
              size="small" link type="danger"
              :disabled="['completed', 'failed', 'cancelled'].includes(row.status)"
              @click="handleCancel(row)"
            >{{ $t('common.cancel') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && runs.length === 0" :description="$t('run.noRunRecords')" />

      <div v-if="total > 0" style="margin-top: 16px; display: flex; justify-content: flex-end;">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          background
          @size-change="onSizeChange"
        />
      </div>
    </el-card>

    <el-dialog v-model="showEventsDialog" :title="`${$t('run.runEvents')} — ${inspectRunId.slice(0, 16)}…`" width="1000px">
      <div class="events-ns-filter">
        <el-radio-group v-model="eventsNamespaceFilter" size="small">
          <el-radio-button
            v-for="f in namespaceFilters"
            :key="f.value"
            :value="f.value"
          >{{ f.label }}</el-radio-button>
        </el-radio-group>
        <span class="events-count-hint">{{ filteredEvents.length }} / {{ eventsModal.length }} 事件</span>
      </div>
      <el-table :data="filteredEvents" v-loading="eventsLoading" style="width: 100%" max-height="500" row-key="seq">
        <el-table-column prop="seq" label="Seq" width="60" />
        <el-table-column label="命名空间" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="namespaceTagType(eventNamespace(row.event_type))" size="small" effect="plain">
              {{ namespaceLabel(eventNamespace(row.event_type)) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="$t('run.eventType')" width="200">
          <template #default="{ row }">
            <div class="event-type-cell">
              <span class="event-type-label">{{ eventTypeLabel(row) }}</span>
              <el-button
                v-if="isSubflowRow(row)"
                link
                type="primary"
                size="small"
                @click.stop="toggleSubflowExpand(row)"
              >{{ expandedSubflowRunId === getSubflowRunId(row) ? '收起' : '展开子流程' }}</el-button>
              <el-tag
                v-if="row.event_type === 'dag_replan_triggered' && replanStrategyTag(row.payload)"
                :style="{ backgroundColor: replanStrategyTag(row.payload)!.color + '20', borderColor: replanStrategyTag(row.payload)!.color, color: replanStrategyTag(row.payload)!.color }"
                effect="plain"
                size="small"
                class="replan-strategy-tag"
              >
                {{ replanStrategyTag(row.payload)!.label }}
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="详情" min-width="380">
          <template #default="{ row }">
            <div class="event-summary">{{ eventSummary(row) }}</div>
            <div v-if="row.event_type === 'dag_plan' && row.payload?.nodes" class="dag-nodes-preview">
              <el-table :data="row.payload.nodes" size="small" border style="margin-top: 6px; font-size: 12px">
                <el-table-column prop="id" label="节点ID" width="160" show-overflow-tooltip />
                <el-table-column prop="agent_slug" label="Agent" width="140" />
                <el-table-column label="意图" min-width="200">
                  <template #default="{ nodeRow }">
                    <span class="node-task-desc">
                      {{ nodeRow.task_description || nodeRow.label || nodeRow.id }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column prop="wave" label="波次" width="50" align="center" />
                <el-table-column label="来源" width="120">
                  <template #default="{ nodeRow }">
                    <el-tag v-if="nodeRow.assigned_by" size="small" type="success">{{ nodeRow.assigned_by }}</el-tag>
                    <span v-if="nodeRow.config_instance_id" class="instance-id">·{{ String(nodeRow.config_instance_id).slice(0, 8) }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
            <div v-if="isSubflowRow(row) && expandedSubflowRunId === getSubflowRunId(row)" class="subflow-expand-content" v-loading="subflowEventsLoading">
              <div v-if="subflowEvents.length === 0 && !subflowEventsLoading" style="padding: 12px; color: #909399; font-size: 12px;">子流程暂无事件记录</div>
              <el-table v-else :data="subflowEvents" size="small" border style="margin-top: 6px; font-size: 12px" max-height="300">
                <el-table-column prop="seq" label="Seq" width="50" />
                <el-table-column :label="$t('run.eventType')" width="160">
                  <template #default="{ row: sfRow }">{{ eventTypeLabel(sfRow) }}</template>
                </el-table-column>
                <el-table-column label="详情" min-width="280">
                  <template #default="{ row: sfRow }">{{ eventSummary(sfRow) }}</template>
                </el-table-column>
                <el-table-column prop="created_at" :label="$t('run.time')" width="160" />
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('run.time')" width="180" />
      </el-table>
    </el-dialog>

    <el-dialog v-model="showTraceDialog" :title="`Execution Trace — ${traceSessionId.slice(0, 16)}…`" width="700px">
      <div v-loading="traceLoading" style="min-height: 200px">
        <pre v-if="traceModal && Object.keys(traceModal).length > 0" style="font-size: 12px; background: #f5f7fa; padding: 12px; border-radius: 4px; overflow: auto; max-height: 400px;">{{ JSON.stringify(traceModal, null, 2) }}</pre>
        <el-empty v-else :description="$t('run.noTraceData')" />
      </div>
    </el-dialog>

    <el-dialog v-model="showFeedbackDialog" title="👍 运行反馈" width="480px">
      <div class="feedback-dialog-content">
        <div class="feedback-hint">
          <el-icon :size="16"><LightBulb /></el-icon>
          <span>您的评分会写入 PlanMemory，影响后续相似查询的 Plan 推荐排序</span>
        </div>
        <el-form-item label="评分">
          <el-slider
            v-model="feedbackScore"
            :min="0" :max="1" :step="0.1"
            show-input show-input-stops
            :marks="{ 0: '👎很差', 0.5: '🙂一般', 1: '👍很好' }"
          />
        </el-form-item>
        <el-form-item label="备注（可选）">
          <el-input
            v-model="feedbackComment"
            type="textarea"
            :rows="3"
            placeholder="描述这次运行的好坏体验，帮助系统学习..."
            maxlength="500"
            show-word-limit
          />
        </el-form-item>
      </div>
      <template #footer>
        <el-button @click="showFeedbackDialog = false">取消</el-button>
        <el-button type="primary" :loading="feedbackLoading" @click="submitFeedback">提交反馈</el-button>
      </template>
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
.thread-id-cell {
  color: #409eff;
  cursor: pointer;
  user-select: all;
}
.thread-id-cell:hover { text-decoration: underline; }
.events-ns-filter {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.events-count-hint {
  font-size: 12px;
  color: #909399;
}
.payload { font-size: 11px; color: #909399; }
.event-type-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.event-type-label { font-weight: 500; font-size: 13px; }
.replan-strategy-tag { font-size: 11px; width: fit-content; }
.event-summary {
  font-family: 'SF Mono', Monaco, 'Courier New', monospace;
  font-size: 12px;
  color: #606266;
  line-height: 1.5;
  word-break: break-all;
}
.dag-nodes-preview {
  max-height: 280px;
  overflow: auto;
}
.subflow-expand-content {
  margin-top: 8px;
  padding: 8px 12px;
  background: #f5f7fa;
  border-radius: 4px;
  border-left: 3px solid #409eff;
}
.node-task-desc {
  font-size: 12px;
  color: #303133;
  line-height: 1.4;
}
.node-task-desc:not(.has-task) { color: #909399; font-style: italic; }
.instance-id {
  font-size: 11px;
  color: #909399;
  margin-left: 4px;
}
.feedback-dialog-content {
  padding: 0 12px;
}
.feedback-hint {
  display: flex;
  gap: 8px;
  align-items: center;
  background: #f0f9eb;
  border: 1px solid #e1f3d8;
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 16px;
  font-size: 12px;
  color: #67c23a;
}
</style>