<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { engineApi } from '@agenthexcore/shared-lib'
import type { RunResponse, RunEventItem } from '@agenthexcore/shared-lib'

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  runId?: string
  status?: 'pending' | 'running' | 'streaming' | 'completed' | 'failed'
  error?: string
  createdAt: number
}

const route = useRoute()
const router = useRouter()

const agentSlug = ref('chatbot')
const threadId = ref(route.query.thread as string || `thread-product-a-${Date.now()}`)
const uid = ref('user-demo')
const inputText = ref('')
const sending = ref(false)
const messages = ref<ChatMessage[]>([])
const availableAgents = ref<string[]>([])
const scrollRef = ref<HTMLElement | null>(null)
let closeStream: (() => void) | null = null

const isNewThread = computed(() => !route.query.thread)

function regenerateThread() {
  threadId.value = `thread-product-a-${Date.now()}`
  messages.value = []
  if (closeStream) { closeStream(); closeStream = null }
  router.replace({ name: 'Chat', query: { thread: threadId.value } })
}

watch(agentSlug, () => {
  if (messages.value.length > 0) {
    regenerateThread()
  }
})

async function loadAgents() {
  try {
    const resp = await engineApi.listAgents()
    availableAgents.value = resp.agents.map((a) => a.agent_slug)
    if (availableAgents.value.length && !availableAgents.value.includes(agentSlug.value)) {
      agentSlug.value = availableAgents.value[0]
    }
  } catch {
    availableAgents.value = ['chatbot']
  }
}

async function scrollToBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

function extractAssistantText(events: RunEventItem[]): string {
  const completed = events.find((e) => e.event_type === 'run_completed')
  if (!completed?.payload) return ''
  const p = completed.payload

  if (typeof p === 'string') return p
  if (typeof p.result === 'string') return p.result
  if (Array.isArray(p.messages)) {
    const last = p.messages.filter((m: any) => m?.role === 'assistant').pop()
    if (typeof last?.content === 'string') return last.content
  }
  if (typeof p.output === 'string') return p.output
  if (typeof p.response === 'string') return p.response

  try { return JSON.stringify(p, null, 2) } catch { return String(p) }
}

function startSSE(runId: string, onData: (chunk: string) => void, onDone: () => void) {
  try {
    return engineApi.streamRun(
      runId,
      (event: any) => {
        const raw = typeof event === 'string' ? event : JSON.stringify(event)
        const parsed = parseSSEEvent(raw)
        if (parsed?.delta) onData(parsed.delta)
        if (parsed?.done || parsed?.event_type === 'run_completed') onDone()
      },
    )
  } catch {
    return null
  }
}

function parseSSEEvent(raw: string): { delta?: string; done?: boolean; event_type?: string } | null {
  try {
    const data = JSON.parse(raw)
    if (data.event_type === 'run_completed') return { event_type: data.event_type, done: true }
    const payload = data.payload || data
    if (typeof payload.content === 'string' && data.event_type === 'message_delta') {
      return { delta: payload.content }
    }
    if (payload.chunk) return { delta: String(payload.chunk) }
  } catch {}
  return null
}

async function sendMessage() {
  const text = inputText.value.trim()
  if (!text || sending.value) return

  messages.value.push({ role: 'user', content: text, createdAt: Date.now() })
  inputText.value = ''
  sending.value = true

  const pendingMsg: ChatMessage = {
    role: 'assistant', content: '', status: 'pending', createdAt: Date.now(),
  }
  messages.value.push(pendingMsg)
  const pendingIdx = messages.value.length - 1
  scrollToBottom()

  try {
    const resp: RunResponse = await engineApi.createRun({
      agent_slug: agentSlug.value,
      conversation_thread_id: threadId.value,
      uid: uid.value,
      input: { message: text },
    })

    messages.value[pendingIdx].runId = resp.id
    messages.value[pendingIdx].status = 'running'

    let run = resp
    while (run.status === 'queued') {
      await new Promise((r) => setTimeout(r, 1000))
      run = await engineApi.getRun(resp.id)
    }

    const streamCloser = startSSE(resp.id,
      (delta) => {
        if (messages.value[pendingIdx].status !== 'streaming') {
          messages.value[pendingIdx].status = 'streaming'
        }
        messages.value[pendingIdx].content += delta
        scrollToBottom()
      },
      () => {
        messages.value[pendingIdx].status = 'completed'
      },
    )
    if (streamCloser) closeStream = streamCloser

    while (run.status === 'queued' || run.status === 'running') {
      await new Promise((r) => setTimeout(r, 1500))
      run = await engineApi.getRun(resp.id)
    }

    if (streamCloser) { streamCloser(); closeStream = null }

    if (run.status === 'completed') {
      const events = await engineApi.listRunEvents(resp.id, 100)
      const finalContent = extractAssistantText(events)
      if (finalContent && !messages.value[pendingIdx].content) {
        messages.value[pendingIdx].content = finalContent
      } else if (!messages.value[pendingIdx].content) {
        messages.value[pendingIdx].content = '✅ 执行完成（无输出内容）'
      }
      messages.value[pendingIdx].status = 'completed'
    } else if (run.status === 'failed') {
      messages.value[pendingIdx].status = 'failed'
      messages.value[pendingIdx].error = run.error_message || run.status
      messages.value[pendingIdx].content = `❌ ${run.error_message || '执行失败'}`
    }
  } catch (e: any) {
    messages.value[pendingIdx].status = 'failed'
    messages.value[pendingIdx].content = `❌ ${e?.message || '请求失败'}`
  } finally {
    sending.value = false
    scrollToBottom()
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
    case 'pending': return '排队中'
    case 'running': return '执行中'
    case 'streaming': return '接收中'
    case 'completed': return '已完成'
    case 'failed': return '失败'
    default: return ''
  }
}

onMounted(loadAgents)
onBeforeUnmount(() => { if (closeStream) closeStream() })
</script>

<template>
  <div class="chat-page">
    <div class="chat-main">
      <div ref="scrollRef" class="chat-body">
        <div v-if="messages.length === 0" class="empty-state">
          <div class="empty-icon">💬</div>
          <div class="empty-title">我是 {{ agentSlug }} 助手</div>
          <div class="empty-desc">输入你的问题，开始对话～</div>
          <div class="quick-prompts">
            <el-button
              v-for="p in ['写一首关于春天的诗', '用 Python 写快速排序', '解释什么是 LangGraph']"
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
            <div v-if="msg.status === 'pending'" class="typing">
              <span></span><span></span><span></span>
            </div>
            <div v-else-if="msg.status === 'running'" class="running">
              <el-icon class="is-loading"><Loading /></el-icon>
              <span>{{ statusText(msg.status) }}…</span>
            </div>
            <div v-else class="content">{{ msg.content }}</div>
            <div v-if="msg.runId" class="run-ref">
              Run: {{ msg.runId.slice(0, 12) }}…
              <el-tag
                v-if="msg.status"
                :type="msg.status === 'failed' ? 'danger' : msg.status === 'completed' ? 'success' : 'warning'"
                size="small"
              >{{ statusText(msg.status) }}</el-tag>
            </div>
          </div>
        </div>
      </div>

      <div class="chat-input-area">
        <div class="input-toolbar">
          <el-select v-model="agentSlug" size="small" style="width: 160px">
            <template #prefix>
              <el-icon><Cpu /></el-icon>
            </template>
            <el-option v-for="a in availableAgents" :key="a" :label="a" :value="a" />
          </el-select>
          <el-button size="small" text @click="regenerateThread">
            <el-icon><RefreshLeft /></el-icon> 新会话
          </el-button>
          <span class="thread-info">{{ threadId.slice(0, 30) }}…</span>
        </div>
        <div class="input-row">
          <el-input
            v-model="inputText"
            type="textarea"
            :rows="3"
            :autosize="{ minRows: 3, maxRows: 6 }"
            :disabled="sending"
            placeholder="输入消息…（Enter 发送，Shift+Enter 换行）"
            @keydown="onKeydown"
            resize="none"
          />
          <el-button
            type="primary"
            :loading="sending"
            :disabled="!inputText.trim()"
            @click="sendMessage"
          >
            <el-icon><Promotion /></el-icon> 发送
          </el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.chat-page { display: flex; height: 100%; background: #f5f7fa; }
.chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; }

.chat-body {
  flex: 1; overflow-y: auto; padding: 24px;
  display: flex; flex-direction: column; gap: 20px;

  .empty-state {
    flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
    color: #909399;
    .empty-icon { font-size: 48px; margin-bottom: 16px; }
    .empty-title { font-size: 18px; font-weight: 500; color: #606266; margin-bottom: 6px; }
    .empty-desc { margin-bottom: 16px; }
    .quick-prompts { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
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
      .content { white-space: pre-wrap; word-break: break-word; line-height: 1.6; }
      .run-ref { margin-top: 8px; font-size: 11px; opacity: 0.7; display: flex; gap: 6px; align-items: center; }
      .typing { display: flex; gap: 4px; padding: 4px 0; span { width: 8px; height: 8px; background: #c0c4cc; border-radius: 50%; animation: blink 1.4s infinite both; &:nth-child(2){animation-delay:.2s} &:nth-child(3){animation-delay:.4s} } }
      .running { display: flex; align-items: center; gap: 6px; color: #909399; font-size: 13px; }
    }
  }
}

@keyframes blink { 0%,80%,100%{opacity:.3} 40%{opacity:1} }

.chat-input-area {
  padding: 12px 24px 16px; background: #fff; border-top: 1px solid #ebeef5;
  display: flex; flex-direction: column; gap: 8px;

  .input-toolbar {
    display: flex; gap: 8px; align-items: center;
    .thread-info { font-size: 11px; color: #c0c4cc; margin-left: auto; }
  }
  .input-row { display: flex; gap: 12px; align-items: flex-end; }
  :deep(.el-textarea__inner) { border-radius: 8px; }
  .el-button { height: 40px; padding: 0 24px; border-radius: 8px; }
}
</style>