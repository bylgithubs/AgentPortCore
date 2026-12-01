<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElNotification, ElMessageBox } from 'element-plus'
import { marked } from 'marked'
import { engineApi, knowledgeApi } from '@agentportcore/shared-lib'
import type { AgentConfigInstance, KnowledgeBase } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import { useAuthStore } from '../stores/auth'

marked.setOptions({ breaks: true, gfm: true })

function renderMarkdown(text: string): string {
  if (!text) return ''
  try {
    return marked.parse(text) as string
  } catch {
    return text.replace(/\n/g, '<br>')
  }
}

const auth = useAuthStore()

interface CreateRunResponse {
  run_id: string
  thread_id: string
  created: boolean
  user_message_id?: number
}

type RunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'

interface DagNodeProgress {
  id: string
  agent_slug: string
  label: string
  wave_idx: number
  status: 'pending' | 'running' | 'completed' | 'failed'
  duration_ms?: number
  error?: string
  instance_id?: string | null
  assigned_by?: string
  execution_mode?: string | null
}

interface DagPlanProgress {
  plan_status: 'planning' | 'executing' | 'completed' | 'failed'
  primary_agent?: string
  plan_type?: string
  complexity_level?: string
  plan_debug?: string
  wave_count?: number
  waves: DagNodeProgress[][]
  total_nodes: number
  completed_nodes: number
  replan_count?: number
  replan_reason?: string
}

interface GroupChatRound {
  round: number
  speaker: string
  orchestrator?: string
}

interface GroupChatInfo {
  status: 'running' | 'completed' | 'failed'
  participants: string[]
  rounds: number
  orchestrator: string
  currentRound?: number
  currentSpeaker?: string
  speakers: GroupChatRound[]
}

interface HandoffTransfer {
  from: string
  to: string
  reason: string
}

interface HandoffInfo {
  start_agent?: string
  final_agent?: string
  count: number
  transfers: HandoffTransfer[]
}

interface ProcessStep {
  id: string
  type: 'tool' | 'info'
  title: string
  detail?: string
  status: 'running' | 'done' | 'error'
  startedAt: number
  durationMs?: number
}

interface ChatMessage {
  id?: number
  role: 'user' | 'assistant'
  content: string
  content_blocks?: Array<{ type: string; url: string; mime_type?: string; metadata?: Record<string, unknown> }>
  runId?: string
  status?: 'pending' | 'running' | 'streaming' | 'completed' | 'failed' | 'cancelled' | 'loaded'
  dagPlan?: DagPlanProgress
  groupChat?: GroupChatInfo
  handoff?: HandoffInfo
  approval?: ApprovalInfo
  error?: string
  createdAt: number
  thinking?: string
  processSteps?: ProcessStep[]
  startedAt?: number
  elapsedMs?: number
  durationMs?: number
  processCollapsed?: boolean
}

interface ApprovalInfo {
  request_id: string
  tool: string
  risk: string
  step_id: string
  status: 'pending' | 'approved' | 'rejected'
}

const { t } = useAppI18n()
const route = useRoute()
const router = useRouter()

const agentSlug = ref<string | null>(null)
const selectedInstanceId = ref<string | null>(null)
const LS_THREAD_ID = 'agentportcore:productA:threadId'
const LS_SELECTED_KB = 'agentportcore:selectedKbId'
const threadId = ref(
  (route.query.thread as string)
  || localStorage.getItem(LS_THREAD_ID)
  || `thread-product-a-${Date.now()}`,
)
const uid = computed(() => auth.user.value?.uid ?? 'default-user')
const inputText = ref('')
const sending = ref(false)
const messages = ref<ChatMessage[]>([])
const loadingHistory = ref(false)

const elapsedTimers = new Map<string, ReturnType<typeof setInterval>>()

function formatElapsed(ms: number | undefined): string {
  if (!ms || ms < 0) return '0s'
  const totalSec = Math.floor(ms / 1000)
  const m = Math.floor(totalSec / 60)
  const s = totalSec % 60
  return m > 0 ? `${m}m ${s}s` : `${s}s`
}

function startElapsedTimer(runId: string, getMsg: () => ChatMessage | undefined) {
  stopElapsedTimer(runId)
  const timer = setInterval(() => {
    const msg = getMsg()
    if (!msg) return
    const base = msg.startedAt || msg.createdAt
    msg.elapsedMs = Date.now() - base
  }, 1000)
  elapsedTimers.set(runId, timer)
}

function stopElapsedTimer(runId: string) {
  const timer = elapsedTimers.get(runId)
  if (timer) {
    clearInterval(timer)
    elapsedTimers.delete(runId)
  }
}

interface PendingAttachment {
  type: string
  url: string
  backendUrl: string
  mime_type: string
  name: string
  status: 'uploading' | 'ready' | 'error'
}
const pendingAttachments = ref<PendingAttachment[]>([])
const fileInputRef = ref<HTMLInputElement | null>(null)
const uploadingAttachment = ref(false)
const isDragging = ref(false)
const availableInstances = ref<AgentConfigInstance[]>([])
const currentInstance = computed(() =>
  availableInstances.value.find((i) => i.instance_id === selectedInstanceId.value),
)
const selectedInstanceDisplay = computed(() => {
  const inst = currentInstance.value
  if (!inst) return t('productA.autoRoute')
  return inst.description || inst.manifest_name || inst.manifest_slug
})
const availableKBs = ref<KnowledgeBase[]>([])
const selectedKbs = ref<string[]>([])
const scrollRef = ref<HTMLElement | null>(null)
const isUserAtBottom = ref(true)
const SCROLL_THRESHOLD = 80

function handleScroll() {
  const el = scrollRef.value
  if (!el) return
  const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
  isUserAtBottom.value = distanceFromBottom <= SCROLL_THRESHOLD
}

function scrollToBottomIfAtBottom() {
  if (isUserAtBottom.value) {
    scrollToBottom()
  }
}
const videoPosters = ref<Record<string, string>>({})
const audioWaveCanvases = new Map<string, HTMLCanvasElement>()
let closeStream: (() => void) | null = null
let activeRunId: string | null = null
let activePendingIdx = -1

function handleCancelRun() {
  if (!sending.value || !activeRunId) return
  sending.value = false
  closeStream?.()
  closeStream = null
  const runId = activeRunId
  const idx = activePendingIdx
  activeRunId = null
  activePendingIdx = -1
  void engineApi.cancelRun(runId, 'user_stop').catch(() => {})
  stopElapsedTimer(runId)
  if (idx >= 0 && messages.value[idx]) {
    const m = messages.value[idx]
    m.status = 'cancelled'
    m.error = '用户已取消'
    if (!m.content) m.content = '用户已取消'
    if (m.durationMs == null && m.startedAt) {
      m.durationMs = Date.now() - m.startedAt
      m.elapsedMs = m.durationMs
    }
  }
}

function copyMessage(msg: ChatMessage) {
  navigator.clipboard.writeText(msg.content || '').then(() => {
    ElNotification.success({ message: '已复制到剪贴板', duration: 1500 })
  }).catch(() => {
    ElNotification.error({ message: '复制失败', duration: 1500 })
  })
}

async function deleteMessage(msg: ChatMessage) {
  if (!msg.id) return
  try {
    await ElMessageBox.confirm('确定要删除这条消息吗？', '提示', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await engineApi.deleteThreadMessage(threadId.value, msg.id, uid.value)
    const idx = messages.value.indexOf(msg)
    if (idx >= 0) messages.value.splice(idx, 1)
  } catch {
    ElNotification.error({ message: '删除失败', duration: 1500 })
  }
}

async function rollbackToMessage(msg: ChatMessage) {
  if (!msg.id) return
  try {
    await ElMessageBox.confirm('回退将删除本条及之后的所有消息，确定要回退吗？', '提示', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await engineApi.rollbackThread(threadId.value, msg.id, uid.value)
    const idx = messages.value.indexOf(msg)
    if (idx >= 0) {
      messages.value = messages.value.slice(0, idx)
    }
  } catch {
    ElNotification.error({ message: '回退失败', duration: 1500 })
  }
}

const isNewThread = computed(() => !route.query.thread || route.query._new === '1')

function regenerateThread() {
  const id = `thread-product-a-${Date.now()}`
  if (closeStream) { closeStream(); closeStream = null }
  elapsedTimers.forEach(t => clearInterval(t))
  elapsedTimers.clear()
  activeRunId = null
  activePendingIdx = -1
  threadId.value = id
  messages.value = []
  localStorage.setItem(LS_THREAD_ID, id)
  router.replace({ name: 'Chat', query: { thread: id, _new: '1' } })
}

watch(selectedKbs, (ids) => {
  if (ids.length) {
    localStorage.setItem(LS_SELECTED_KB, ids[0])
  } else {
    localStorage.removeItem(LS_SELECTED_KB)
  }
})

watch(
  () => route.query.thread,
  async () => {
    const newId = (route.query.thread as string) || `thread-product-a-${Date.now()}`
    if (newId === threadId.value) return
    threadId.value = newId
    messages.value = []
    clearAttachments()
    if (route.query._new !== '1') {
      await loadHistory()
    }
  },
)

async function loadInstances() {
  try {
    const instances = await engineApi.listVisibleInstances(
      'default-tenant',
      uid.value,
      'default-group',
    )
    availableInstances.value = instances.filter((i) => !i.is_subagent)
  } catch {
    availableInstances.value = []
    selectedInstanceId.value = null
  }
}

async function loadKBs() {
  try {
    availableKBs.value = await knowledgeApi.listKBs(uid.value)
  } catch {
    availableKBs.value = []
  }
}

async function loadHistory() {
  loadingHistory.value = true
  try {
    const data = await engineApi.listThreadMessages(threadId.value, uid.value)
    const msgs: ChatMessage[] = (data?.messages || []).map((m: any) => {
      const meta: Record<string, any> = m.extra_metadata || {}
      const processSteps: ProcessStep[] = Array.isArray(meta.process_steps)
        ? meta.process_steps.map((s: any, i: number): ProcessStep => ({
            id: `${m.id}-ps-${i}`,
            type: s.type === 'info' ? 'info' : 'tool',
            title: s.title || 'tool',
            detail: typeof s.detail === 'string' ? s.detail : undefined,
            status: s.status === 'error' ? 'error' : 'done',
            startedAt: new Date(m.created_at || Date.now()).getTime(),
            durationMs: typeof s.duration_ms === 'number' ? s.duration_ms : undefined,
          }))
        : []
      return {
        id: m.id,
        role: (m.role === 'assistant' ? 'assistant' : 'user') as 'user' | 'assistant',
        content: m.content || '',
        createdAt: new Date(m.created_at || Date.now()).getTime(),
        status: 'loaded' as const,
        thinking: typeof meta.thinking === 'string' ? meta.thinking : '',
        processSteps,
        durationMs: typeof meta.duration_ms === 'number' ? meta.duration_ms : undefined,
      }
    })
    messages.value = msgs
    scrollToBottom()
  } catch {
    messages.value = []
  } finally {
    loadingHistory.value = false
  }
}

const attachmentIngesting = ref<Record<number, boolean>>({})

async function sendAttachmentToKB(idx: number) {
  if (!selectedKbs.value.length) return
  const attach = pendingAttachments.value[idx]
  if (!attach || attach.status !== 'ready') return

  const targetKbId = selectedKbs.value[0]
  attachmentIngesting.value[idx] = true
  try {
    const blob = await fetch(attach.url).then((r) => r.blob())
    const file = new File([blob], attach.name, { type: attach.mime_type })
    const up = await knowledgeApi.uploadFile(targetKbId, file, undefined, undefined, uid.value)
    const taskId = (up as any)?.task_id
    if (taskId) {
      const result = await pollIngestTask(targetKbId, taskId, 120000, 2000)
      if (result.status === 'done') {
        attach.status = 'ready'
        attach.name += ' ✓'
      } else if (result.status === 'failed') {
        attach.name += ` ✗ ingest failed`
      } else {
        attach.name += ` ⏳ ${result.status}`
      }
    } else {
      attach.status = 'ready'
      attach.name += ' ✓'
    }
  } catch (e: any) {
    attach.name += ` ✗ ${e?.message || ''}`
  } finally {
    attachmentIngesting.value[idx] = false
  }
}

function pollIngestTask(
  kbId: string,
  taskId: string,
  timeoutMs = 120000,
  intervalMs = 2000,
): Promise<{ status: string }> {
  const start = Date.now()
  return new Promise((resolve) => {
    const tick = async () => {
      const elapsed = Date.now() - start
      if (elapsed > timeoutMs) {
        resolve({ status: 'timeout' })
        return
      }
      try {
        const tasks = await knowledgeApi.listIngestTasks(kbId, undefined, uid.value, 50)
        const t = (tasks as any[]).find((x) => x.id === taskId || x.task_id === taskId)
        if (t) {
          const s = String(t.status || '').toLowerCase()
          if (['done', 'completed', 'failed', 'error', 'cancelled'].includes(s)) {
            resolve({ status: s })
            return
          }
        }
      } catch {
        /* ignore poll error */
      }
      setTimeout(tick, intervalMs)
    }
    tick()
  })
}

async function scrollToBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

function openInNewTab(url: string) {
  window.open(url, '_blank')
}

function extractAssistantText(data: any): string {
  if (!data) return ''
  if (typeof data === 'string') return data
  const payload = data.payload || data
  if (typeof payload === 'string') return payload
  if (typeof payload.content === 'string') return payload.content
  if (typeof payload.result === 'string') return payload.result
  if (Array.isArray(payload.messages)) {
    const last = payload.messages.filter((m: any) => m?.role === 'assistant').pop()
    if (typeof last?.content === 'string') return last.content
  }
  if (typeof payload.output === 'string') return payload.output
  return ''
}

function buildEmptyDagPlan(): DagPlanProgress {
  return { plan_status: 'planning', waves: [], total_nodes: 0, completed_nodes: 0 }
}

function handleGroupChatEvent(info: GroupChatInfo, eventName: string, data: any): GroupChatInfo {
  if (eventName === 'group_chat_speaker') {
    info.status = 'running'
    info.currentRound = data?.round
    info.currentSpeaker = data?.speaker
    info.rounds = data?.total_rounds ?? info.rounds
    if (data?.orchestrator) info.orchestrator = data.orchestrator
    info.speakers.push({
      round: data?.round ?? info.speakers.length,
      speaker: data?.speaker ?? '',
      orchestrator: data?.orchestrator,
    })
  } else if (eventName === 'group_chat_complete') {
    info.status = 'completed'
    info.participants = data?.participants ?? info.participants
    info.rounds = data?.total_rounds ?? info.rounds
  }
  return info
}

function handleHandoffEvent(info: HandoffInfo, eventName: string, data: any): HandoffInfo {
  if (eventName === 'handoff_start') {
    info.start_agent = data?.start_agent
  } else if (eventName === 'handoff_transfer') {
    info.count = info.count + 1
    info.transfers.push({
      from: data?.from ?? '',
      to: data?.to ?? '',
      reason: data?.reason ?? '',
    })
  } else if (eventName === 'handoff_complete') {
    info.final_agent = data?.final_agent
    info.count = data?.handoff_count ?? info.count
  } else if (eventName === 'handoff_failed') {
    info.count = -1
  }
  return info
}

function ensureWave(plan: DagPlanProgress, waveIdx: number): DagNodeProgress[] {
  while (plan.waves.length <= waveIdx) plan.waves.push([])
  return plan.waves[waveIdx]
}

function handleDagEvent(plan: DagPlanProgress, eventName: string, data: any): DagPlanProgress {
  if (eventName === 'dag_plan_built') {
    plan.plan_status = 'planning'
    plan.primary_agent = data?.primary_agent
    plan.plan_type = data?.plan_type
    plan.complexity_level = data?.complexity_level
    const src = data?.complexity_source ?? 'heuristic'
    const conf = data?.complexity_confidence
    plan.plan_debug = `${src}${conf != null ? ` conf=${(conf * 100).toFixed(0)}%` : ''}`
    plan.total_nodes = data?.nodes ?? 0
    plan.wave_count = data?.waves ?? 0
  } else if (eventName === 'dag_plan') {
    plan.plan_status = 'executing'
    plan.primary_agent = data?.primary_agent
    const rawNodes: any[] = data?.nodes || []
    const waveGroups = new Map<number, DagNodeProgress[]>()
    for (const n of rawNodes) {
      const wave = n.wave ?? 0
      if (!waveGroups.has(wave)) waveGroups.set(wave, [])
      waveGroups.get(wave)!.push({
        id: n.id,
        agent_slug: n.agent_slug,
        label: n.label || n.id,
        wave_idx: wave,
        status: 'pending',
      })
    }
    plan.waves = Array.from(waveGroups.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([, nodes]) => nodes)
    plan.total_nodes = rawNodes.length
    plan.completed_nodes = 0
  } else if (eventName === 'dag_wave_start') {
    plan.plan_status = 'executing'
    const waveIdx = data?.wave_idx ?? 0
    const wave = ensureWave(plan, waveIdx)
    for (const n of wave) if (n.status === 'pending') n.status = 'running'
  } else if (eventName === 'dag_node_start') {
    const waveIdx = data?.wave_idx ?? 0
    const wave = ensureWave(plan, waveIdx)
    const node = wave.find(n => n.id === data?.node_id)
    if (node) {
      node.status = 'running'
      node.instance_id = data?.instance_id
      node.assigned_by = data?.assigned_by
      node.execution_mode = data?.execution_mode
    }
  } else if (eventName === 'dag_node_completed') {
    const waveIdx = data?.wave_idx ?? 0
    const wave = ensureWave(plan, waveIdx)
    const node = wave.find(n => n.id === data?.node_id)
    if (node) {
      node.status = data?.error ? 'failed' : 'completed'
      node.duration_ms = data?.duration_ms
    }
    plan.completed_nodes = plan.waves.flat().filter(n => n.status === 'completed' || n.status === 'failed').length
  } else if (eventName === 'dag_node_failed') {
    for (const wave of plan.waves) {
      const node = wave.find(n => n.id === data?.node_id)
      if (node) {
        node.status = 'failed'
        node.error = data?.error?.toString()?.slice(0, 100)
        break
      }
    }
    plan.completed_nodes = plan.waves.flat().filter(n => n.status === 'completed' || n.status === 'failed').length
  } else if (eventName === 'dag_replan') {
    const failedId = data?.failed_node
    if (failedId) {
      for (const wave of plan.waves) {
        const idx = wave.findIndex(n => n.id === failedId)
        if (idx >= 0) { wave.splice(idx, 1); break }
      }
    }
    plan.replan_count = (plan.replan_count ?? 0) + 1
    plan.replan_reason = data?.reason
    const remaining = plan.waves.flat()
    plan.waves = remaining.length ? [remaining] : []
  } else if (eventName === 'dag_completed' || eventName === 'dag_plan_complete') {
    plan.plan_status = data?.success === false ? 'failed' : 'completed'
    for (const n of plan.waves.flat()) {
      if (n.status === 'running') n.status = data?.success === false ? 'failed' : 'completed'
    }
    plan.completed_nodes = plan.waves.flat().filter(n => n.status === 'completed' || n.status === 'failed').length
  }
  return plan
}

function startSSE(
  runId: string,
  onDelta: (chunk: string) => void,
  onDone: () => void,
  onFullReplace?: (full: string) => void,
  onDagPlan?: (plan: DagPlanProgress) => void,
  onGroupChat?: (info: GroupChatInfo) => void,
  onHandoff?: (info: HandoffInfo) => void,
  onApproval?: (info: ApprovalInfo) => void,
  onProcessStep?: (steps: ProcessStep[]) => void,
  onThinking?: (delta: string) => void,
  onRunTiming?: (timing: { startedAt?: number; durationMs?: number }) => void,
) {
  let fullReceived = false
  const dagPlan = buildEmptyDagPlan()
  const groupChatInfo: GroupChatInfo = { status: 'running', participants: [], rounds: 0, orchestrator: 'rule', speakers: [] }
  const handoffInfo: HandoffInfo = { count: 0, transfers: [] }
  const processSteps: ProcessStep[] = []
  let stepSeq = 0
  const truncateDetail = (s: string, n = 180) => (s.length > n ? `${s.slice(0, n)}…` : s)
  const emitProcess = () => { if (onProcessStep) onProcessStep([...processSteps]) }
  try {
    return engineApi.streamRun(
      runId,
      (data: any, eventName?: string) => {
        if (!eventName) return
        const terminalEvents = ['run_completed', 'run_failed', 'run_cancelled', 'run_interrupted']
        if (terminalEvents.includes(eventName)) {
          const p = data?.payload || data || {}
          if (typeof p.duration_ms === 'number' && onRunTiming) onRunTiming({ durationMs: p.duration_ms })
          for (const s of processSteps) {
            if (s.status === 'running') { s.status = 'done'; s.durationMs = Date.now() - s.startedAt }
          }
          emitProcess()
          onDone()
          return
        }
        if (eventName === 'run_started') {
          const p = data?.payload || data || {}
          if (typeof p.started_at === 'number' && onRunTiming) onRunTiming({ startedAt: p.started_at })
          return
        }
        if (eventName === 'reasoning_stream') {
          const p = data?.payload || data || {}
          const delta = typeof p.content === 'string' ? p.content : ''
          if (delta && onThinking) onThinking(delta)
          return
        }
        if (eventName === 'tool_start') {
          const p = data?.payload || data || {}
          const name = String(p.tool_name || 'tool')
          let detail = ''
          try { detail = truncateDetail(JSON.stringify(p.args || {})) } catch { /* ignore */ }
          processSteps.push({ id: `ps-${++stepSeq}`, type: 'tool', title: name, detail, status: 'running', startedAt: Date.now() })
          emitProcess()
          return
        }
        if (eventName === 'tool_end') {
          const p = data?.payload || data || {}
          const name = String(p.tool_name || 'tool')
          let detail = ''
          try {
            const out = p.output
            detail = truncateDetail(typeof out === 'string' ? out : JSON.stringify(out))
          } catch { /* ignore */ }
          const runningIdx = processSteps.map((s, i) => ({ s, i })).filter(x => x.s.title === name && x.s.status === 'running')
          const target = runningIdx[runningIdx.length - 1]
          if (target) {
            processSteps[target.i].status = 'done'
            processSteps[target.i].durationMs = Date.now() - processSteps[target.i].startedAt
            if (detail) processSteps[target.i].detail = detail
          } else {
            processSteps.push({ id: `ps-${++stepSeq}`, type: 'tool', title: name, detail, status: 'done', startedAt: Date.now(), durationMs: 0 })
          }
          emitProcess()
          return
        }
        if (eventName === 'approval_required') {
          const p = data.payload || data
          if (onApproval) onApproval({
            request_id: p.request_id,
            tool: p.tool,
            risk: p.risk,
            step_id: p.step_id,
            status: 'pending',
          })
          return
        }
        if (eventName === 'approval_resumed') {
          const p = data.payload || data
          if (onApproval) onApproval({
            request_id: p.request_id,
            tool: p.tool,
            risk: p.risk || 'L2_APPROVAL',
            step_id: p.step_id || '',
            status: 'approved',
          })
          return
        }
        if (eventName.startsWith('dag_')) {
      handleDagEvent(dagPlan, eventName, data)
      if (onDagPlan) onDagPlan({ ...dagPlan, waves: dagPlan.waves.map(w => [...w]) })
      return
    }
    if (eventName.startsWith('group_chat_')) {
      handleGroupChatEvent(groupChatInfo, eventName, data)
      if (onGroupChat) onGroupChat({ ...groupChatInfo, speakers: [...groupChatInfo.speakers] })
      return
    }
    if (eventName.startsWith('handoff_')) {
      handleHandoffEvent(handoffInfo, eventName, data)
      if (onHandoff) onHandoff({ ...handoffInfo, transfers: [...handoffInfo.transfers] })
      return
    }
        if (eventName === 'assistant_message') {
          const full = extractAssistantText(data)
          if (full) {
            fullReceived = true
            if (onFullReplace) {
              onFullReplace(full)
            } else {
              onDelta(full)
            }
          }
        } else if (!fullReceived && (eventName === 'chat_model_stream' || eventName === 'loading')) {
          const chunk = extractAssistantText(data)
          if (chunk) onDelta(chunk)
        }
      },
    )
  } catch {
    return null
  }
}

async function approveTool(approval: ApprovalInfo) {
  try {
    await engineApi.approveApproval(approval.request_id)
    approval.status = 'approved'
  } catch { /* ignore */ }
}

async function rejectTool(approval: ApprovalInfo) {
  try {
    await engineApi.rejectApproval(approval.request_id)
    approval.status = 'rejected'
  } catch { /* ignore */ }
}

function guessBlockType(filename: string, mime: string): string {
  if (mime.startsWith('image/')) return 'image'
  if (mime.startsWith('audio/')) return 'audio'
  if (mime.startsWith('video/')) return 'video'
  const ext = filename.split('.').pop()?.toLowerCase() || ''
  if (['pdf', 'doc', 'docx', 'md', 'txt', 'html', 'csv', 'json'].includes(ext)) return 'document'
  return 'document'
}

async function uploadFromFiles(files: FileList | File[]) {
  const arr = Array.from(files)
  if (!arr.length) return
  uploadingAttachment.value = true
  try {
    for (const f of arr) {
      const localUrl = URL.createObjectURL(f)
      pendingAttachments.value.push({
        type: guessBlockType(f.name, f.type),
        url: localUrl,
        backendUrl: '',
        mime_type: f.type || '',
        name: f.name,
        status: 'uploading',
      })
      const idx = pendingAttachments.value.length - 1
      try {
        const j = await engineApi.uploadMultimodal(f, uid.value)
        const displayUrl = j.key
          ? engineApi.getMultimodalObjectUrl(j.key, uid.value)
          : j.url || localUrl
        pendingAttachments.value[idx].url = displayUrl
        pendingAttachments.value[idx].backendUrl = j.url || ''
        pendingAttachments.value[idx].status = 'ready'
      } catch (e: any) {
        pendingAttachments.value[idx].status = 'error'
        pendingAttachments.value[idx].name += ' ✗'
      }
    }
  } finally {
    uploadingAttachment.value = false
    if (fileInputRef.value) fileInputRef.value.value = ''
  }
}

function handleFileAttach(e: Event | undefined) {
  const input = (e?.target || e) as HTMLInputElement
  const files = input?.files
  if (!files || files.length === 0) return
  void uploadFromFiles(files)
}

function onDragOver(e: DragEvent) {
  e.preventDefault()
  isDragging.value = true
}

function onDragLeave(e: DragEvent) {
  e.preventDefault()
  isDragging.value = false
}

function onDrop(e: DragEvent) {
  e.preventDefault()
  isDragging.value = false
  const dt = e.dataTransfer
  if (!dt || !dt.files.length) return
  void uploadFromFiles(dt.files)
}

function clearAttachments() {
  for (const a of pendingAttachments.value) {
    if (a.url.startsWith('blob:')) URL.revokeObjectURL(a.url)
  }
  pendingAttachments.value = []
}

function setAudioCanvas(url: string, canvas: HTMLCanvasElement | null) {
  if (canvas) audioWaveCanvases.set(url, canvas)
  else audioWaveCanvases.delete(url)
}

async function hydrateMediaPreviews(blocks: ChatMessage['content_blocks']) {
  if (!blocks?.length) return
  for (const block of blocks) {
    if (!block?.url) continue
    if (block.type === 'video' && !videoPosters.value[block.url]) {
      const poster = await extractVideoPoster(block.url, 240)
      if (poster) videoPosters.value[block.url] = poster
    }
    if (block.type === 'audio') {
      const canvas = audioWaveCanvases.get(block.url)
      if (canvas && !canvas.dataset.drawn) {
        canvas.dataset.drawn = '1'
        void drawAudioWaveform(block.url, canvas, 80)
      }
    }
  }
}

function extractVideoPoster(videoUrl: string, maxW = 240): Promise<string> {
  return new Promise((resolve) => {
    const video = document.createElement('video')
    video.src = videoUrl
    video.preload = 'metadata'
    video.muted = true
    video.crossOrigin = 'anonymous'
    let settled = false
    video.onloadedmetadata = () => {
      if (settled) return
      settled = true
      video.currentTime = Math.min(0.1, (video.duration || 1) / 4)
    }
    video.onseeked = () => {
      if (settled !== true && settled !== false) return
      const w = Math.min(video.videoWidth || maxW, maxW)
      const h = video.videoHeight ? Math.round((video.videoHeight / video.videoWidth) * w) : Math.round(w * 9 / 16)
      const canvas = document.createElement('canvas')
      canvas.width = w
      canvas.height = h
      const ctx = canvas.getContext('2d')
      if (!ctx) { resolve(''); return }
      ctx.drawImage(video, 0, 0, w, h)
      try { resolve(canvas.toDataURL('image/jpeg', 0.7)) } catch { resolve('') }
    }
    video.onerror = () => { if (!settled) { settled = true; resolve('') } }
    setTimeout(() => { if (!settled) { settled = true; resolve('') } }, 8000)
  })
}

function drawAudioWaveform(
  audioUrl: string,
  canvas: HTMLCanvasElement,
  barCount = 64,
  color = '#409eff',
): Promise<void> {
  return new Promise((resolve) => {
    const audioCtx = new (window.AudioContext || (window as any).webkitAudioContext)()
    const source = audioCtx.createMediaElementSource
    const audioEl = document.createElement('audio')
    audioEl.crossOrigin = 'anonymous'
    audioEl.src = audioUrl
    let settled = false
    audioEl.addEventListener('loadedmetadata', async () => {
      if (settled) return
      settled = true
      try {
        const buf = await audioCtx.decodeAudioData(
          await (await fetch(audioUrl)).arrayBuffer(),
        )
        const channel = buf.getChannelData(0)
        const w = canvas.width
        const h = canvas.height
        const ctx = canvas.getContext('2d')!
        ctx.clearRect(0, 0, w, h)
        const step = Math.floor(channel.length / barCount)
        ctx.fillStyle = color
        for (let i = 0; i < barCount; i++) {
          let sum = 0
          for (let j = 0; j < step; j++) sum += Math.abs(channel[i * step + j] || 0)
          const amp = Math.max(0.02, sum / step)
          const bh = Math.round(amp * h * 0.9)
          ctx.fillRect(Math.round((w / barCount) * i + 1), Math.round((h - bh) / 2), Math.max(1, Math.round(w / barCount) - 2), bh)
        }
      } catch { /* decodeAudioData failed → leave blank */ }
      audioCtx.close()
      resolve()
    }, { once: true } as any)
    audioEl.addEventListener('error', () => { if (!settled) { settled = true; audioCtx.close(); resolve() } })
    setTimeout(() => { if (!settled) { settled = true; audioCtx.close(); resolve() } }, 8000)
  })
}

async function sendMessage() {
  const text = inputText.value.trim()
  const mediaReady = pendingAttachments.value.filter((a) => a.status === 'ready')
  if (!text && mediaReady.length === 0) {
    if (!text) return
  }
  if (sending.value) return

  const content_blocks = mediaReady.map((a) => ({
    type: a.type,
    url: a.backendUrl || a.url,
    mime_type: a.mime_type,
    metadata: { filename: a.name },
  }))

  const userContent = text + (mediaReady.length ? `\n\n📎 ${mediaReady.map((a) => a.name).join(', ')}` : '')
  messages.value.push({ role: 'user', content: userContent, content_blocks: content_blocks.length ? content_blocks : undefined, createdAt: Date.now() })
  void nextTick().then(() => hydrateMediaPreviews(content_blocks.length ? content_blocks : []))
  inputText.value = ''
  clearAttachments()
  sending.value = true

  const pendingMsg: ChatMessage = {
    role: 'assistant', content: '', status: 'pending', createdAt: Date.now(),
  }
  messages.value.push(pendingMsg)
  const pendingIdx = messages.value.length - 1
  isUserAtBottom.value = true
  scrollToBottom()

  let resp: CreateRunResponse | undefined
  try {
    const kbIds = selectedKbs.value
    const req: any = {
      thread_id: threadId.value,
      uid: uid.value,
      message: text || t('productA.pleaseAnalyzeAttachment'),
    }
    if (selectedInstanceId.value) {
      req.instance_id = selectedInstanceId.value
    } else if (agentSlug.value) {
      req.agent_slug = agentSlug.value
    }
    if (content_blocks.length) req.content_blocks = content_blocks
    if (kbIds.length) req.metadata = { ...(req.metadata || {}), kb_ids: kbIds }

    resp = await engineApi.createRun(req) as unknown as CreateRunResponse
    if (resp.thread_id && resp.thread_id !== threadId.value) {
      threadId.value = resp.thread_id
    }
    if (resp.user_message_id && pendingIdx > 0) {
      messages.value[pendingIdx - 1].id = resp.user_message_id
    }

    const runId = resp.run_id
    messages.value[pendingIdx].runId = runId
    messages.value[pendingIdx].status = 'running'
    messages.value[pendingIdx].startedAt = Date.now()
    activeRunId = runId
    activePendingIdx = pendingIdx
    startElapsedTimer(runId, () => messages.value[pendingIdx])

    const streamCloser = startSSE(resp.run_id,
      (delta) => {
        if (messages.value[pendingIdx].status !== 'streaming') {
          messages.value[pendingIdx].status = 'streaming'
        }
        messages.value[pendingIdx].content += delta
        scrollToBottomIfAtBottom()
      },
      () => {
        messages.value[pendingIdx].status = 'completed'
      },
      (full) => {
        messages.value[pendingIdx].status = 'streaming'
        messages.value[pendingIdx].content = full
        scrollToBottomIfAtBottom()
      },
      (dagPlan) => {
    messages.value[pendingIdx].dagPlan = dagPlan
  },
  (groupChat) => {
    messages.value[pendingIdx].groupChat = groupChat
  },
  (handoff) => {
    messages.value[pendingIdx].handoff = handoff
  },
  (approvalInfo) => {
    const msg = messages.value[pendingIdx]
    if (approvalInfo.status === 'approved') {
      if (msg.approval && msg.approval.request_id === approvalInfo.request_id) {
        msg.approval.status = 'approved'
      }
    } else {
      msg.approval = approvalInfo
      msg.status = 'running'
    }
  },
  (steps) => { messages.value[pendingIdx].processSteps = steps },
  (delta) => {
    const msg = messages.value[pendingIdx]
    msg.thinking = (msg.thinking || '') + delta
    scrollToBottomIfAtBottom()
  },
  (timing) => {
    const msg = messages.value[pendingIdx]
    if (timing.startedAt) {
      msg.startedAt = timing.startedAt
      msg.elapsedMs = Date.now() - timing.startedAt
    }
    if (typeof timing.durationMs === 'number') {
      msg.durationMs = timing.durationMs
      msg.elapsedMs = timing.durationMs
      stopElapsedTimer(runId)
    }
  },
)
    if (streamCloser) closeStream = streamCloser

    let run: any = await engineApi.getRun(resp.run_id)
    while ((run.status === 'queued' || run.status === 'running') && sending.value) {
      await new Promise((r) => setTimeout(r, 1500))
      run = await engineApi.getRun(resp.run_id)
    }

    if (streamCloser) { streamCloser(); closeStream = null }

    if (run.status === 'completed') {
      if (!messages.value[pendingIdx].content) {
        messages.value[pendingIdx].content = t('productA.runCompletedNoOutput')
      }
      messages.value[pendingIdx].status = 'completed'
    } else if (run.status === 'cancelled' || run.status === 'interrupted') {
      if ((messages.value[pendingIdx].status as string) !== 'cancelled') {
        messages.value[pendingIdx].status = 'cancelled'
        messages.value[pendingIdx].error = '用户已取消'
        if (!messages.value[pendingIdx].content) {
          messages.value[pendingIdx].content = '用户已取消'
        }
      }
    } else if (run.status === 'failed') {
      messages.value[pendingIdx].status = 'failed'
      messages.value[pendingIdx].error = run.error_message || run.status
      messages.value[pendingIdx].content = t('productA.runFailed', { message: run.error_message || 'unknown error' })
    }
  } catch (e: any) {
    messages.value[pendingIdx].status = 'failed'
    messages.value[pendingIdx].content = t('productA.requestFailed', { message: e?.message || 'unknown error' })
  } finally {
    sending.value = false
    if (resp) {
      stopElapsedTimer(resp.run_id)
      const m = messages.value[pendingIdx]
      if (m && m.durationMs == null && m.startedAt) {
        m.durationMs = Date.now() - m.startedAt
        m.elapsedMs = m.durationMs
      }
    }
    if (resp && activeRunId === resp.run_id) { activeRunId = null; activePendingIdx = -1 }
    scrollToBottomIfAtBottom()
    localStorage.setItem(LS_THREAD_ID, threadId.value)
    router.replace({ name: 'Chat', query: { ...(route.query || {}), thread: threadId.value } })
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    sendMessage()
  }
}

const statusText = (s?: string) => {
  switch (s) {
    case 'pending': return t('run.queued')
    case 'running': return t('run.running')
    case 'streaming': return t('run.streaming')
    case 'completed': return t('run.completed')
    case 'loaded': return ''
    case 'failed': return t('run.failed')
    case 'cancelled': return '已取消'
    default: return ''
  }
}

function applySmartKB() {
  if (!availableKBs.value.length) return
  const queryKbId = (route.query.kb_id as string) || ''
  const savedKbId = localStorage.getItem(LS_SELECTED_KB) || ''
  if (queryKbId && availableKBs.value.some((k) => k.id === queryKbId)) {
    selectedKbs.value = [queryKbId]
  } else if (savedKbId && availableKBs.value.some((k) => k.id === savedKbId)) {
    selectedKbs.value = [savedKbId]
  } else {
    selectedKbs.value = []
  }
}

window.addEventListener('storage', (e) => {
  if (e.key === LS_SELECTED_KB && e.newValue) {
    if (availableKBs.value.some((k) => k.id === e.newValue)) {
      selectedKbs.value = [e.newValue]
    }
  }
})

onMounted(async () => {
  await loadInstances()
  await loadKBs()
  applySmartKB()
  if (route.query._new !== '1') {
    await loadHistory()
  }
})
onBeforeUnmount(() => {
  if (closeStream) closeStream()
  elapsedTimers.forEach(t => clearInterval(t))
  elapsedTimers.clear()
})
</script>
<template>
  <div class="chat-page" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <div class="chat-main">
      <div ref="scrollRef" class="chat-body" @scroll="handleScroll">
        <div v-if="messages.length === 0" class="empty-state">
          <template v-if="currentInstance">
            <div class="agent-intro-card">
              <div class="agent-intro-header">
                <span class="agent-intro-name">{{ currentInstance.manifest_name }}</span>
                <span class="agent-intro-slug">{{ currentInstance.manifest_slug }}</span>
                <span style="flex: 1"></span>
                <el-tag v-if="currentInstance.is_default" size="small" type="primary">{{ $t("productA.defaultTag") }}</el-tag>
              </div>
              <div v-if="currentInstance.description" class="agent-intro-desc">
                {{ currentInstance.description }}
              </div>
              <div v-if="currentInstance.supported_plan_levels?.length" class="agent-intro-tags">
                <el-tag
                  v-for="lv in currentInstance.supported_plan_levels"
                  :key="lv"
                  size="small"
                  effect="plain"
                >{{ lv }}</el-tag>
                <el-tag v-if="currentInstance.can_orchestrate" size="small" type="success" effect="dark">Orchestrator</el-tag>
                <el-tag v-if="currentInstance.exposes_as_tool" size="small" type="warning" effect="plain">AsTool</el-tag>
              </div>
            </div>
          </template>
          <template v-else>
            <div class="empty-icon">💬</div>
            <div class="empty-title">{{ $t('chat.placeholder') }}</div>
          </template>
          <div class="quick-prompts" v-if="currentInstance">
            <el-button
              v-for="p in ($t('productA.promptSuggestions') as unknown as string[])"
              :key="p"
              size="small"
              round
              @click="inputText = p"
            >{{ p }}</el-button>
          </div>
        </div>

        <div
          v-for="(msg, i) in messages"
          :key="i"
          class="message"
          :class="msg.role"
        >
          <div class="avatar">{{ msg.role === 'user' ? '👤' : '🤖' }}</div>
          <div class="bubble">
            <div
              v-if="msg.role === 'assistant' && (msg.elapsedMs != null || msg.durationMs != null)"
              class="reply-timing"
            >⏱ {{ formatElapsed(msg.durationMs ?? msg.elapsedMs) }}</div>
            <div
              v-if="msg.role === 'assistant' && ((msg.thinking && msg.thinking.trim()) || (msg.processSteps && msg.processSteps.length))"
              class="process-panel"
              :class="{ collapsed: msg.processCollapsed }"
            >
              <div class="process-header" @click="msg.processCollapsed = !msg.processCollapsed">
                <el-icon :size="13"><MagicStick /></el-icon>
                <span class="process-title">思考 / 执行过程</span>
                <el-icon class="process-toggle" :size="12"><ArrowDown v-if="msg.processCollapsed" /><ArrowUp v-else /></el-icon>
              </div>
              <div v-show="!msg.processCollapsed" class="process-body">
                <div v-if="msg.thinking && msg.thinking.trim()" class="process-thinking">{{ msg.thinking }}</div>
                <div v-if="msg.processSteps && msg.processSteps.length" class="process-steps">
                  <div v-for="step in msg.processSteps" :key="step.id" class="process-step" :class="step.status">
                    <span class="step-icon">
                      <el-icon v-if="step.status === 'running'" class="is-loading" :size="12"><Loading /></el-icon>
                      <el-icon v-else-if="step.status === 'done'" :size="12"><CircleCheck /></el-icon>
                      <el-icon v-else :size="12"><CircleClose /></el-icon>
                    </span>
                    <span class="step-title">{{ step.title }}</span>
                    <span v-if="step.durationMs != null" class="step-dur">{{ (step.durationMs / 1000).toFixed(1) }}s</span>
                    <div v-if="step.detail" class="step-detail">{{ step.detail }}</div>
                  </div>
                </div>
              </div>
            </div>
            <div v-if="msg.status === 'pending'" class="typing">
              <span></span><span></span><span></span>
            </div>
            <div v-else-if="msg.status === 'running'" class="running">
              <el-icon class="is-loading"><Loading /></el-icon>
              <span>{{ statusText(msg.status) }}…</span>
            </div>
            <div v-else class="content">
  <div v-if="msg.content_blocks?.length" class="message-attachments">
    <template v-for="(block, bi) in msg.content_blocks" :key="bi">
      <img
        v-if="block.type === 'image'"
        :src="block.url"
        class="msg-image"
        :title="(block.metadata as any)?.filename || 'image'"
        @click="openInNewTab(block.url)"
      />
      <div v-else-if="block.type === 'audio'" class="msg-audio-wrap">
        <audio :src="block.url" controls class="msg-audio" />
        <canvas :ref="(el) => setAudioCanvas(block.url, el as HTMLCanvasElement | null)" class="audio-wave" width="280" height="40" />
      </div>
      <video v-else-if="block.type === 'video'" :src="block.url" :poster="videoPosters[block.url]" preload="metadata" playsinline controls class="msg-video" />
      <a v-else-if="block.type === 'document'" :href="block.url" target="_blank" class="msg-doc">
        📄 {{ (block.metadata as any)?.filename || 'document' }}
      </a>
    </template>
  </div>
  <div v-if="msg.content" class="msg-text" :class="{ 'markdown-body': msg.role === 'assistant' }">
    <span v-if="msg.role === 'assistant'" v-html="renderMarkdown(msg.content)"></span>
    <span v-else>{{ msg.content }}</span>
  </div>
</div>
            <div
              v-if="msg.role === 'assistant' && msg.approval"
              class="approval-card"
            >
              <div class="approval-header">
                <el-icon :size="14" :class="msg.approval.status === 'pending' ? 'is-loading' : ''"><Warning /></el-icon>
                <span v-if="msg.approval.status === 'pending'">工具调用需要审批</span>
                <span v-else-if="msg.approval.status === 'approved'" class="approved">已通过</span>
                <span v-else-if="msg.approval.status === 'rejected'" class="rejected">已拒绝</span>
                <el-tag size="small" :type="msg.approval.status === 'approved' ? 'success' : msg.approval.status === 'rejected' ? 'danger' : 'warning'">
                  {{ msg.approval.risk }}
                </el-tag>
              </div>
              <div class="approval-body">
                <code class="approval-tool">{{ msg.approval.tool }}</code>
                <span class="approval-desc">该工具可能涉及高风险操作，请确认是否允许执行</span>
              </div>
              <div v-if="msg.approval.status === 'pending'" class="approval-actions">
                <el-button size="small" type="danger" @click="rejectTool(msg.approval)">拒绝</el-button>
                <el-button size="small" type="success" @click="approveTool(msg.approval)">批准执行</el-button>
              </div>
            </div>
            <div
              v-if="msg.role === 'assistant' && msg.dagPlan && msg.dagPlan.total_nodes > 0"
              class="dag-progress"
            >
              <div class="dag-header">
                <el-icon :size="14"><Connection /></el-icon>
                <span>{{ $t('chat.dagProgress') }}</span>
                <el-tag
                  size="small"
                  :type="msg.dagPlan.plan_status === 'failed' ? 'danger' : msg.dagPlan.plan_status === 'completed' ? 'success' : 'warning'"
                >
                  {{ msg.dagPlan.completed_nodes }}/{{ msg.dagPlan.total_nodes }}
                </el-tag>
                <el-tag
                  v-if="msg.dagPlan.replan_count && msg.dagPlan.replan_count > 0"
                  size="small"
                  type="info"
                >
                  {{ $t("productA.replan") }} ×{{ msg.dagPlan.replan_count }}
                </el-tag>
              </div>
              <div
                v-if="msg.dagPlan.replan_reason"
                class="dag-replan-note"
              >
                <el-icon :size="12"><Warning /></el-icon>
                <span>{{ msg.dagPlan.replan_reason }}</span>
              </div>
              <div
                v-for="(wave, wi) in msg.dagPlan.waves"
                :key="wi"
                class="dag-wave"
              >
                <div class="dag-wave-label">
                  Wave {{ wi + 1 }}
                  <span v-if="wave.length > 1" class="dag-parallel">{{ $t("productA.parallel") }}</span>
                </div>
                <div class="dag-wave-nodes">
                  <div
                    v-for="node in wave"
                    :key="node.id"
                    class="dag-node"
                    :class="node.status"
                  >
                    <el-tooltip
                      v-if="node.error"
                      :content="node.error"
                      placement="top"
                    >
                      <span class="dag-node-icon">
                        <el-icon :size="12"><CircleClose /></el-icon>
                      </span>
                    </el-tooltip>
                    <template v-else>
                      <span class="dag-node-icon">
                        <el-icon v-if="node.status === 'running'" class="is-loading" :size="12"><Loading /></el-icon>
                        <el-icon v-else-if="node.status === 'completed'" :size="12"><CircleCheck /></el-icon>
                        <el-icon v-else-if="node.status === 'failed'" :size="12"><CircleClose /></el-icon>
                        <el-icon v-else :size="12"><MoreFilled /></el-icon>
                      </span>
                    </template>
                    <span class="dag-node-label">{{ node.label }}</span>
                    <span class="dag-node-agent">{{ node.agent_slug }}</span>
                    <span v-if="node.duration_ms" class="dag-node-dur">{{ (node.duration_ms / 1000).toFixed(1) }}s</span>
                  </div>
                </div>
              </div>
            </div>
      <div
        v-if="msg.role === 'assistant' && msg.groupChat && msg.groupChat.speakers.length > 0"
        class="group-chat-progress"
      >
        <div class="gc-header">
          <el-icon :size="14"><ChatLineRound /></el-icon>
          <span>{{ $t('chat.groupChatRounds') }}</span>
          <el-tag size="small" type="info">
            {{ msg.groupChat.participants?.length || 0 }} {{ $t("productA.participants") }}
          </el-tag>
          <el-tag size="small" :type="msg.groupChat.status === 'completed' ? 'success' : 'warning'">
            {{ msg.groupChat.speakers.length }}/{{ msg.groupChat.rounds || 0 }} {{ $t("productA.rounds") }}
          </el-tag>
          <el-tag size="small" type="info">{{ msg.groupChat.orchestrator }} orch</el-tag>
        </div>
        <div class="gc-speakers">
          <div
            v-for="(sp, idx) in msg.groupChat.speakers"
            :key="idx"
            class="gc-speaker-item"
          >
            <span class="gc-round-label">R{{ sp.round + 1 }}</span>
            <span
              class="gc-speaker-avatar"
              :title="sp.speaker"
            >{{ sp.speaker?.slice(0, 2)?.toUpperCase() }}</span>
            <span class="gc-speaker-name">{{ sp.speaker }}</span>
          </div>
        </div>
      </div>
      <div
        v-if="msg.role === 'assistant' && msg.handoff && msg.handoff.transfers.length > 0"
        class="handoff-progress"
      >
        <div class="ho-header">
          <el-icon :size="14"><Promotion /></el-icon>
          <span>Swarm Handoff</span>
          <el-tag size="small" type="info">{{ msg.handoff.count }} {{ $t('chat.handoffChain') }}</el-tag>
          <el-tag
            v-if="msg.handoff.final_agent"
            size="small"
            type="success"
          >{{ $t('chat.targetAgent') }}: {{ msg.handoff.final_agent }}</el-tag>
        </div>
        <div class="ho-transfers">
          <div
            v-for="(t, idx) in msg.handoff.transfers"
            :key="idx"
            class="ho-transfer-item"
          >
            <span class="ho-from">{{ t.from }}</span>
            <el-icon :size="12"><Right /></el-icon>
            <span class="ho-to">{{ t.to }}</span>
            <span v-if="t.reason" class="ho-reason" :title="t.reason">{{ t.reason?.slice(0, 40) }}</span>
          </div>
        </div>
      </div>
      <div v-if="msg.runId" class="run-ref">
              Run: {{ msg.runId.slice(0, 12) }}…
              <el-tag
                v-if="msg.status"
                :type="msg.status === 'failed' ? 'danger' : msg.status === 'completed' ? 'success' : msg.status === 'cancelled' ? 'info' : 'warning'"
                size="small"
              >{{ statusText(msg.status) }}</el-tag>
            </div>
            <div v-if="msg.role === 'user' && msg.id" class="user-actions">
              <el-tooltip content="复制" placement="top" :show-after="200">
                <el-button size="small" text @click="copyMessage(msg)">
                  <el-icon><DocumentCopy /></el-icon>
                </el-button>
              </el-tooltip>
              <el-tooltip content="删除" placement="top" :show-after="200">
                <el-button size="small" text @click="deleteMessage(msg)">
                  <el-icon><Delete /></el-icon>
                </el-button>
              </el-tooltip>
              <el-tooltip content="回退到本轮对话发起前" placement="top" :show-after="200">
                <el-button size="small" text @click="rollbackToMessage(msg)">
                  <el-icon><RefreshLeft /></el-icon>
                </el-button>
              </el-tooltip>
            </div>
          </div>
        </div>
      </div>

      <div class="chat-input-area">
        <div class="input-toolbar">
          <el-select
            v-model="selectedInstanceId"
            size="small"
            clearable
            :placeholder="$t('productA.autoRouteHint')"
            style="width: 320px"
          >
            <template #prefix>
              <el-icon><Cpu /></el-icon>
            </template>
            <el-option
              v-for="inst in availableInstances"
              :key="inst.instance_id"
              :label="inst.description ? `${inst.manifest_name}: ${inst.description}` : inst.manifest_name"
              :value="inst.instance_id"
            >
              <div style="display: flex; justify-content: space-between; width: 100%">
                <span>{{ inst.description ? `${inst.manifest_name}: ${inst.description}` : inst.manifest_name }}</span>
                <span style="color: #c0c4cc; font-size: 12px">
                  <el-tag v-if="inst.is_default" size="small" type="primary" style="margin-right: 4px">{{ $t("productA.defaultTag") }}</el-tag>
                  <el-tag v-if="inst.is_owner" size="small" type="success" style="margin-right: 4px">{{ $t("productA.mineTag") }}</el-tag>
                  {{ inst.share_scope }}
                </span>
              </div>
            </el-option>
          </el-select>
          <el-select
            v-model="selectedKbs"
            size="small"
            clearable
            multiple
            collapse-tags
            collapse-tags-tooltip
            :placeholder="$t('productA.kbPlaceholder')"
            style="width: 260px"
          >
            <template #prefix>
              <el-icon><Collection /></el-icon>
            </template>
            <el-option
              v-for="kb in availableKBs"
              :key="kb.id"
              :label="kb.name || kb.id"
              :value="kb.id"
            />
          </el-select>
          <el-button size="small" text @click="regenerateThread">
            <el-icon><RefreshLeft /></el-icon> {{ $t("productA.newSession") }}
          </el-button>
          <span class="thread-info">{{ threadId.slice(0, 30) }}…</span>
        </div>
        <input
          ref="fileInputRef"
          type="file"
          accept="image/*,audio/*,video/*,.pdf,.doc,.docx,.md,.txt,.csv,.json"
          multiple
          hidden
          @change="handleFileAttach"
        />
        <div v-if="pendingAttachments.length" class="attachments-bar">
          <div
            v-for="(a, i) in pendingAttachments"
            :key="i"
            class="attachment-chip"
            :class="{ error: a.status === 'error', uploading: a.status === 'uploading' }"
          >
            <span class="attach-icon">{{ a.type === 'image' ? '🖼' : a.type === 'audio' ? '🎵' : a.type === 'video' ? '🎬' : '📄' }}</span>
            <span class="attach-name">{{ a.name }}</span>
            <span v-if="a.status === 'uploading'" class="attach-loading">{{ $t("productA.uploading") }}</span>
            <span v-else-if="a.status === 'error'" class="attach-loading">{{ $t("productA.failed") }}</span>
            <el-button
              v-if="a.status === 'ready' && selectedKbs.length > 0"
              size="small"
              text
              :loading="attachmentIngesting[i]"
              @click.stop="sendAttachmentToKB(i)"
            >{{ $t("productA.ingest") }}</el-button>
            <el-icon class="attach-close" @click="pendingAttachments.splice(i, 1)"><Close /></el-icon>
          </div>
        </div>
        <div class="input-row">
          <el-button
            class="attach-btn"
            size="default"
            :disabled="sending || uploadingAttachment"
            @click="fileInputRef?.click()"
          >
            <el-icon><Plus /></el-icon> {{ $t("productA.attach") }}
          </el-button>
          <el-input
            v-model="inputText"
            type="textarea"
            :rows="3"
            :autosize="{ minRows: 3, maxRows: 6 }"
            :disabled="sending"
            :placeholder="$t('chat.placeholder')"
            @keydown="onKeydown"
            resize="none"
          />
          <el-button
            v-if="!sending"
            type="primary"
            :disabled="!inputText.trim() && !pendingAttachments.some((a: any) => a.status === 'ready')"
            @click="sendMessage"
          >
            <el-icon><Promotion /></el-icon> {{ $t('chat.send') }}
          </el-button>
          <el-button
            v-else
            type="danger"
            plain
            @click="handleCancelRun"
          >
            <el-icon><CircleClose /></el-icon> {{ $t('chat.stop', '停止生成') }}
          </el-button>
        </div>
      </div>
    </div>
    <div v-if="isDragging" class="drag-overlay">
      <div class="drag-hint">
        <div class="drag-icon">📎</div>
        <div class="drag-title">{{ $t("productA.uploadAttach") }}</div>
        <div class="drag-sub">{{ $t("productA.dragSub") }}</div>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.chat-page {
  display: flex;
  height: 100%;
  width: 100%;
  background: #f5f7fa;
  overflow: hidden;
}
.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.chat-body {
  flex: 1;
  overflow-y: auto;
  overflow-x: auto;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-height: 0;
  min-width: 0;
  align-items: stretch;

  .empty-state {
    flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
    color: #909399;
    .empty-icon { font-size: 48px; margin-bottom: 16px; }
    .empty-title { font-size: 18px; font-weight: 500; color: #606266; margin-bottom: 6px; }
    .empty-desc { margin-bottom: 16px; }
    .quick-prompts { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
    .agent-intro-card {
      width: 100%;
      max-width: 560px;
      padding: 20px 24px;
      border: 1px solid #ebeef5;
      border-radius: 12px;
      background: #fafbfc;
      text-align: left;
      margin-bottom: 20px;
    }
    .agent-intro-header {
      display: flex;
      align-items: center;
      gap: 10px;
      margin-bottom: 10px;
    }
    .agent-intro-name {
      font-size: 18px;
      font-weight: 600;
      color: #303133;
    }
    .agent-intro-slug {
      font-size: 12px;
      color: #909399;
    }
    .agent-intro-desc {
      font-size: 14px;
      color: #606266;
      line-height: 1.6;
      margin-bottom: 12px;
    }
    .agent-intro-tags {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
  }

  .message {
    display: flex; gap: 12px;
    &.user { flex-direction: row-reverse; .bubble { background: #409eff; color: #fff; border-radius: 12px 2px 12px 12px; .run-ref { justify-content: flex-end; } } }
    &.assistant { .bubble { background: #fff; border: 1px solid #ebeef5; border-radius: 2px 12px 12px 12px; } }
    .avatar {
      width: 36px; height: 36px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
      font-size: 20px; background: #f0f2f5; flex-shrink: 0;
    }
    .bubble {
      max-width: 70%; padding: 12px 16px;
      .content {
        white-space: pre-wrap; word-break: break-word; line-height: 1.6;
        .message-attachments {
  display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px;
  .msg-image { max-width: 220px; max-height: 220px; border-radius: 8px; cursor: zoom-in; display: block; object-fit: cover; }
  .msg-audio-wrap { display: flex; flex-direction: column; gap: 2px; width: 280px; padding: 6px 8px; background: #f5f7fa; border-radius: 8px; border: 1px solid #ebeef5; }
  .msg-audio { width: 100%; height: 32px; }
  .audio-wave { width: 100%; height: 40px; border-radius: 4px; background: #f0f2f5; display: block; }
  .msg-video { max-width: 320px; max-height: 220px; border-radius: 8px; object-fit: contain; background: #000; }
  .msg-doc {
    display: inline-flex; align-items: center; padding: 6px 10px;
    background: #ecf5ff; border: 1px solid #d9ecff; color: #409eff;
    border-radius: 8px; font-size: 13px; text-decoration: none;
    &:hover { background: #d9ecff; }
  }
}
        .msg-text {
          white-space: pre-wrap;
          line-height: 1.7;
          word-break: break-word;
          &.markdown-body {
            white-space: normal;
            font-size: 14px;
            color: #303133;
            :deep(p) { margin: 0 0 12px 0; }
            :deep(p:last-child) { margin-bottom: 0; }
            :deep(h1), :deep(h2), :deep(h3), :deep(h4), :deep(h5), :deep(h6) {
              font-weight: 600;
              margin: 18px 0 10px 0;
              line-height: 1.35;
              color: #1f2329;
            }
            :deep(h1) { font-size: 20px; }
            :deep(h2) { font-size: 18px; }
            :deep(h3) { font-size: 16px; }
            :deep(h4) { font-size: 15px; }
            :deep(h5), :deep(h6) { font-size: 14px; }
            :deep(ul), :deep(ol) {
              margin: 8px 0;
              padding-left: 22px;
            }
            :deep(li) { margin: 4px 0; line-height: 1.6; }
            :deep(blockquote) {
              margin: 10px 0;
              padding: 6px 14px;
              border-left: 3px solid #dcdfe6;
              background: #f7f8fa;
              color: #606266;
              border-radius: 0 4px 4px 0;
            }
            :deep(blockquote p) { margin: 0; }
            :deep(code) {
              font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
              font-size: 13px;
              background: #f4f4f5;
              padding: 2px 6px;
              border-radius: 4px;
              color: #c7254e;
            }
            :deep(pre) {
              margin: 10px 0;
              padding: 12px 14px;
              background: #1e1e2e;
              border-radius: 6px;
              overflow-x: auto;
            }
            :deep(pre code) {
              background: transparent;
              color: #e0e0e0;
              padding: 0;
              font-size: 13px;
              line-height: 1.5;
            }
            :deep(table) {
              width: 100%;
              margin: 12px 0;
              border-collapse: collapse;
              font-size: 13px;
              display: block;
              overflow-x: auto;
            }
            :deep(thead) { background: #f5f7fa; }
            :deep(th), :deep(td) {
              border: 1px solid #ebeef5;
              padding: 8px 12px;
              text-align: left;
              vertical-align: top;
              white-space: nowrap;
            }
            :deep(th) {
              font-weight: 600;
              color: #1f2329;
              background: #f5f7fa;
            }
            :deep(tr:nth-child(even)) { background: #fafafa; }
            :deep(tr:hover) { background: #f0f2f5; }
            :deep(a) {
              color: #409eff;
              text-decoration: none;
              &:hover { text-decoration: underline; }
            }
            :deep(hr) {
              margin: 16px 0;
              border: none;
              border-top: 1px solid #ebeef5;
            }
            :deep(img) { max-width: 100%; border-radius: 4px; }
          }
        }
      }
      .reply-timing {
        display: inline-flex;
        align-items: center;
        gap: 3px;
        font-size: 11px;
        color: #909399;
        font-variant-numeric: tabular-nums;
        margin-bottom: 6px;
      }
      .run-ref {
        margin-top: 8px; font-size: 11px; opacity: 0.7; display: flex; gap: 6px; align-items: center;
      }
      .process-panel {
        margin-bottom: 10px;
        border: 1px solid #ebeef5;
        border-radius: 8px;
        background: #fafafa;
        overflow: hidden;
        color: #909399;
        font-size: 12px;
        .process-header {
          display: flex;
          align-items: center;
          gap: 6px;
          padding: 8px 10px;
          cursor: pointer;
          user-select: none;
          background: #f5f7fa;
          color: #909399;
          .process-title { font-weight: 600; color: #909399; }
          .process-toggle { margin-left: auto; color: #c0c4cc; }
        }
        .process-body { padding: 8px 10px; }
        .process-thinking {
          color: #a8abb2;
          white-space: pre-wrap;
          word-break: break-word;
          line-height: 1.6;
          font-size: 12px;
        }
        .process-steps { margin-top: 6px; display: flex; flex-direction: column; gap: 6px; }
        .process-step {
          display: grid;
          grid-template-columns: auto auto 1fr;
          align-items: start;
          gap: 6px;
          padding: 4px 0;
          .step-icon { color: #c0c4cc; display: flex; align-items: center; padding-top: 1px; }
          &.done .step-icon { color: #67c23a; }
          &.error .step-icon { color: #f56c6c; }
          &.running .step-icon { color: #409eff; }
          .step-title { color: #909399; font-weight: 500; word-break: break-all; }
          .step-dur { color: #c0c4cc; font-size: 11px; text-align: right; }
          .step-detail {
            grid-column: 2 / 4;
            color: #a8abb2;
            font-size: 11px;
            white-space: pre-wrap;
            word-break: break-word;
            background: #fff;
            border: 1px solid #f0f0f0;
            border-radius: 4px;
            padding: 4px 6px;
            margin-top: 2px;
          }
        }
      }
      .user-actions {
        margin-top: 6px;
        display: flex;
        gap: 4px;
        justify-content: flex-end;
        opacity: 0;
        transition: opacity 0.2s ease;
        :deep(.el-button) { color: inherit; padding: 2px 4px; }
      }
      .approval-card {
        margin-top: 10px;
        padding: 10px 12px;
        background: #fdf6ec;
        border: 1px solid #faecd8;
        border-radius: 8px;
        font-size: 12px;
        .approval-header {
          display: flex;
          align-items: center;
          gap: 6px;
          font-weight: 600;
          color: #e6a23c;
          margin-bottom: 6px;
          .approved { color: #67c23a; }
          .rejected { color: #f56c6c; }
        }
        .approval-body {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 8px;
          .approval-tool {
            background: #fff;
            border: 1px solid #e4e7ed;
            padding: 2px 6px;
            border-radius: 4px;
            font-family: monospace;
            font-size: 11px;
          }
          .approval-desc { color: #909399; font-size: 11px; }
        }
        .approval-actions {
          display: flex;
          justify-content: flex-end;
          gap: 8px;
        }
      }
      .dag-progress {
        margin-top: 10px;
        padding: 10px 12px;
        background: #f8f9fb;
        border: 1px solid #e4e7ed;
        border-radius: 8px;
        font-size: 12px;
        .dag-header {
          display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
          font-weight: 600; color: #303133;
        }
        .dag-replan-note {
          display: flex; align-items: center; gap: 4px;
          margin-bottom: 8px; padding: 4px 8px;
          background: #fdf6ec; border: 1px solid #faecd8; border-radius: 4px;
          font-size: 11px; color: #e6a23c;
        }
        .dag-wave {
          margin-bottom: 8px;
          &:last-child { margin-bottom: 0; }
        }
        .dag-wave-label {
          display: flex; align-items: center; gap: 6px;
          font-size: 11px; color: #909399; margin-bottom: 4px; font-weight: 500;
          .dag-parallel {
            padding: 1px 6px; background: #ecf5ff; color: #409eff;
            border-radius: 3px; font-size: 10px; font-weight: normal;
          }
        }
        .dag-wave-nodes {
          display: flex; flex-wrap: wrap; gap: 6px;
        }
        .dag-node {
          display: inline-flex; align-items: center; gap: 4px;
          padding: 4px 8px; border-radius: 6px;
          background: #fff; border: 1px solid #dcdfe6;
          font-size: 11px; color: #606266;
          transition: all 0.2s;
          .dag-node-icon {
            display: inline-flex; align-items: center;
          }
          .dag-node-label { font-weight: 500; }
          .dag-node-agent { color: #909399; font-size: 10px; opacity: 0.8; }
          .dag-node-dur { color: #909399; font-size: 10px; font-variant-numeric: tabular-nums; }
          &.running {
            border-color: #e6a23c; background: #fdf6ec; color: #e6a23c;
          }
          &.completed {
            border-color: #67c23a; background: #f0f9eb; color: #67c23a;
          }
          &.failed {
            border-color: #f56c6c; background: #fef0f0; color: #f56c6c;
          }
          &.pending {
            border-color: #dcdfe6; background: #fafafa; color: #c0c4cc;
          }
        }
      }
      .typing { display: flex; gap: 4px; padding: 4px 0; span { width: 8px; height: 8px; background: #c0c4cc; border-radius: 50%; animation: blink 1.4s infinite both; &:nth-child(2){animation-delay:.2s} &:nth-child(3){animation-delay:.4s} } }
      .running { display: flex; align-items: center; gap: 6px; color: #909399; font-size: 13px; }
    }
    &.user:hover .bubble .user-actions { opacity: 1; }
  }
}

@keyframes blink { 0%,80%,100%{opacity:.3} 40%{opacity:1} }

.chat-input-area {
  padding: 12px 24px 16px; background: #fff; border-top: 1px solid #ebeef5;
  display: flex; flex-direction: column; gap: 8px;
  flex-shrink: 0;
  min-width: 0;

  .input-toolbar {
    display: flex; gap: 8px; align-items: center;
    .thread-info { font-size: 11px; color: #c0c4cc; margin-left: auto; }
  }
  .attachments-bar {
    display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px;
    .attachment-chip {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 4px 10px; border-radius: 14px; background: #ecf5ff; color: #409eff;
      font-size: 12px; border: 1px solid #d9ecff;
      &.uploading { opacity: 0.7; }
      &.error { background: #fef0f0; color: #f56c6c; border-color: #fde2e2; }
      .attach-name { max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .attach-loading { font-size: 11px; color: #909399; }
      .attach-close { cursor: pointer; font-size: 12px; opacity: 0.6; &:hover { opacity: 1; } }
    }
  }
  .input-row { display: flex; gap: 12px; align-items: flex-end; }
  .attach-btn { flex-shrink: 0; }
  :deep(.el-textarea__inner) { border-radius: 8px; }
  .el-button { height: 40px; padding: 0 24px; border-radius: 8px; }
}

.drag-overlay {
  position: fixed;
  inset: 0;
  background: rgba(64, 158, 255, 0.15);
  border: 3px dashed #409eff;
  border-radius: 16px;
  z-index: 9999;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  margin: 12px;
}
.drag-hint {
  text-align: center;
  color: #409eff;
  .drag-icon { font-size: 64px; margin-bottom: 12px; }
  .drag-title { font-size: 22px; font-weight: 600; margin-bottom: 6px; }
  .drag-sub { font-size: 13px; color: #79bbff; }
}
</style>