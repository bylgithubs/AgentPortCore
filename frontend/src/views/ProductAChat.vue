<script setup lang="ts">
import { ref, nextTick, onMounted } from 'vue'
import { engineApi } from '@/api/engine'
import type { RunResponse } from '@/types'

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  runId?: string
  status?: 'pending' | 'running' | 'completed' | 'failed'
  error?: string
}

const agentSlug = ref('chatbot')
const threadId = ref(`thread-product-a-${Date.now()}`)
const uid = ref('user-demo')
const inputText = ref('')
const sending = ref(false)
const messages = ref<ChatMessage[]>([])
const availableAgents = ref<string[]>([])
const scrollRef = ref<HTMLElement | null>(null)

async function loadAgents() {
  try {
    const resp = await engineApi.listAgents()
    availableAgents.value = resp.agents.map((a) => a.agent_slug)
    if (availableAgents.value.length && !availableAgents.value.includes(agentSlug.value)) {
      agentSlug.value = availableAgents.value[0]
    }
  } catch {
    availableAgents.value = ['chatbot', 'subagent']
  }
}

async function scrollToBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

async function sendMessage() {
  const text = inputText.value.trim()
  if (!text || sending.value) return

  messages.value.push({ role: 'user', content: text })
  inputText.value = ''
  sending.value = true

  const pendingMsg: ChatMessage = {
    role: 'assistant',
    content: '',
    status: 'pending',
  }
  messages.value.push(pendingMsg)
  const pendingIdx = messages.value.length - 1
  scrollToBottom()

  try {
    const resp: RunResponse = await engineApi.createRun({
      agent_slug: agentSlug.value,
      conversation_thread_id: threadId.value,
      uid: uid.value,
      input: { user_input: text },
    })

    messages.value[pendingIdx].runId = resp.id
    messages.value[pendingIdx].status = 'running'

    let run = resp
    while (run.status === 'queued' || run.status === 'running') {
      await new Promise((r) => setTimeout(r, 1200))
      run = await engineApi.getRun(resp.id)
    }

    if (run.status === 'completed') {
      messages.value[pendingIdx].status = 'completed'
      const events = await fetchRunEvents(resp.id)
      const completed = events.find((e: any) => e.event_type === 'run_completed')
      messages.value[pendingIdx].content =
        completed?.payload?.result || completed?.payload?.output || '✅ 执行完成'
    } else {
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

async function fetchRunEvents(runId: string): Promise<any[]> {
  try {
    const resp = await fetch(`/api/engine/api/v1/runs/${runId}/events`)
    if (!resp.ok) return []
    return await resp.json()
  } catch {
    return []
  }
}

async function newSession() {
  threadId.value = `thread-product-a-${Date.now()}`
  messages.value = []
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    sendMessage()
  }
}

const statusText = (s?: string) => {
  switch (s) {
    case 'pending':
      return '排队中'
    case 'running':
      return '执行中'
    case 'completed':
      return '已完成'
    case 'failed':
      return '失败'
    default:
      return ''
  }
}

onMounted(loadAgents)
</script>

<template>
  <div class="chat-page">
    <div class="chat-sidebar">
      <div class="brand">
        <div class="brand-icon">A</div>
        <div>
          <div class="brand-name">Product A</div>
          <div class="brand-sub">AI 助手演示</div>
        </div>
      </div>

      <el-divider />

      <div class="section">
        <div class="section-label">对话 Agent</div>
        <el-select v-model="agentSlug" size="small" style="width: 100%">
          <el-option
            v-for="a in availableAgents"
            :key="a"
            :label="a"
            :value="a"
          />
        </el-select>
      </div>

      <div class="section">
        <div class="section-label">会话 ID</div>
        <el-input :model-value="threadId" size="small" readonly />
      </div>

      <div class="section">
        <div class="section-label">用户 UID</div>
        <el-input v-model="uid" size="small" />
      </div>

      <el-button class="new-session" size="small" plain @click="newSession">
        <el-icon><Plus /></el-icon>
        新会话
      </el-button>

      <div class="tips">
        <div class="tips-title">💡 提示</div>
        <ul>
          <li>输入消息回车发送（Shift+Enter 换行）</li>
          <li>不同 thread_id 串行执行</li>
          <li>切换 Agent 立即生效</li>
        </ul>
      </div>
    </div>

    <div class="chat-main">
      <div class="chat-header">
        <div class="chat-title">Product A · AI 对话</div>
        <div class="chat-meta">
          <el-tag size="small" effect="plain">Agent: {{ agentSlug }}</el-tag>
          <el-tag size="small" type="info" effect="plain">
            {{ messages.length }} 条消息
          </el-tag>
        </div>
      </div>

      <div ref="scrollRef" class="chat-body">
        <div v-if="messages.length === 0" class="empty-state">
          <div class="empty-icon">🤖</div>
          <div class="empty-title">你好，我是 {{ agentSlug }} 助手</div>
          <div class="empty-desc">开始输入你想聊的内容吧～</div>
        </div>

        <div
          v-for="(msg, i) in messages"
          :key="i"
          class="message"
          :class="msg.role"
        >
          <div class="avatar">
            {{ msg.role === 'user' ? '👤' : '🤖' }}
          </div>
          <div class="bubble">
            <div v-if="msg.status === 'pending'" class="typing">
              <span></span>
              <span></span>
              <span></span>
            </div>
            <div v-else-if="msg.status === 'running'" class="running">
              <el-icon class="is-loading"><Loading /></el-icon>
              <span>{{ statusText(msg.status) }}…</span>
            </div>
            <div v-else class="content">
              {{ msg.content }}
            </div>
            <div v-if="msg.runId" class="run-ref">
              Run: {{ msg.runId.slice(0, 12) }}…
              <el-tag v-if="msg.status" :type="msg.status === 'failed' ? 'danger' : 'success'" size="small">
                {{ statusText(msg.status) }}
              </el-tag>
            </div>
          </div>
        </div>
      </div>

      <div class="chat-input-area">
        <el-input
          v-model="inputText"
          type="textarea"
          :rows="3"
          :autosize="{ minRows: 3, maxRows: 6 }"
          :disabled="sending"
          placeholder="输入消息…（Enter 发送）"
          @keydown="onKeydown"
          resize="none"
        />
        <el-button
          type="primary"
          :loading="sending"
          :disabled="!inputText.trim()"
          @click="sendMessage"
        >
          <el-icon><Promotion /></el-icon>
          发送
        </el-button>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.chat-page {
  display: flex;
  height: 100%;
  background: #f5f7fa;
}

.chat-sidebar {
  width: 260px;
  background: #ffffff;
  border-right: 1px solid #ebeef5;
  padding: 20px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;

  .brand {
    display: flex;
    align-items: center;
    gap: 12px;

    .brand-icon {
      width: 40px;
      height: 40px;
      background: linear-gradient(135deg, #409eff, #66b1ff);
      color: #fff;
      border-radius: 10px;
      display: flex;
      align-items: center;
      justify-content: center;
      font-weight: 700;
      font-size: 18px;
    }

    .brand-name {
      font-weight: 600;
      font-size: 16px;
    }

    .brand-sub {
      font-size: 12px;
      color: #909399;
    }
  }

  .section {
    .section-label {
      font-size: 12px;
      color: #909399;
      margin-bottom: 6px;
    }
  }

  .new-session {
    margin-top: 4px;
    width: 100%;
  }

  .tips {
    margin-top: auto;
    padding: 12px;
    background: #f0f9ff;
    border-radius: 8px;
    font-size: 12px;
    color: #606266;

    .tips-title {
      font-weight: 600;
      margin-bottom: 6px;
    }

    ul {
      margin: 0;
      padding-left: 16px;

      li {
        line-height: 1.8;
      }
    }
  }
}

.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.chat-header {
  height: 60px;
  background: #ffffff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;

  .chat-title {
    font-size: 16px;
    font-weight: 600;
  }

  .chat-meta {
    display: flex;
    gap: 8px;
  }
}

.chat-body {
  flex: 1;
  overflow-y: auto;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;

  .empty-state {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    color: #909399;

    .empty-icon {
      font-size: 48px;
      margin-bottom: 16px;
    }

    .empty-title {
      font-size: 18px;
      font-weight: 500;
      color: #606266;
      margin-bottom: 6px;
    }
  }

  .message {
    display: flex;
    gap: 12px;

    &.user {
      flex-direction: row-reverse;

      .bubble {
        background: #409eff;
        color: #fff;
        border-radius: 12px 2px 12px 12px;

        .run-ref {
          justify-content: flex-end;
        }
      }
    }

    &.assistant {
      .bubble {
        background: #ffffff;
        border: 1px solid #ebeef5;
        border-radius: 2px 12px 12px 12px;
      }
    }

    .avatar {
      width: 36px;
      height: 36px;
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 20px;
      background: #f0f2f5;
      flex-shrink: 0;
    }

    .bubble {
      max-width: 70%;
      padding: 12px 16px;

      .content {
        white-space: pre-wrap;
        word-break: break-word;
        line-height: 1.6;
      }

      .run-ref {
        margin-top: 8px;
        font-size: 11px;
        opacity: 0.7;
        display: flex;
        gap: 6px;
        align-items: center;
      }

      .typing {
        display: flex;
        gap: 4px;
        padding: 4px 0;

        span {
          width: 8px;
          height: 8px;
          background: #c0c4cc;
          border-radius: 50%;
          animation: blink 1.4s infinite both;

          &:nth-child(2) {
            animation-delay: 0.2s;
          }
          &:nth-child(3) {
            animation-delay: 0.4s;
          }
        }
      }

      .running {
        display: flex;
        align-items: center;
        gap: 6px;
        color: #909399;
        font-size: 13px;
      }
    }
  }
}

@keyframes blink {
  0%, 80%, 100% {
    opacity: 0.3;
  }
  40% {
    opacity: 1;
  }
}

.chat-input-area {
  padding: 16px 24px;
  background: #ffffff;
  border-top: 1px solid #ebeef5;
  display: flex;
  gap: 12px;
  align-items: flex-end;

  :deep(.el-textarea__inner) {
    border-radius: 8px;
  }

  .el-button {
    height: 40px;
    padding: 0 24px;
    border-radius: 8px;
  }
}
</style>