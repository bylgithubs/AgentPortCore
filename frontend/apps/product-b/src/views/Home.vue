<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { engineApi, type RunResponse, type RunSummary } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import { useAuthStore } from '../stores/auth'

const { t } = useAppI18n()

const router = useRouter()
const { uid, logout } = useAuthStore()
const prompt = ref('')
const threadId = ref('thread-' + Math.random().toString(36).slice(2, 12))
const sending = ref(false)
const analysis = ref<string>('')
const runStatus = ref<string>('')
const engineOk = ref(false)
const runHistory = ref<Array<{ id: string; agent_slug: string; status: string; created_at: string }>>([])

onMounted(async () => {
  try {
    const h = await engineApi.health()
    engineOk.value = h.status === 'ok'
  } catch {
    engineOk.value = false
  }
  try {
    const initRuns = await engineApi.listRuns(threadId.value, 20)
    runHistory.value = initRuns.runs.map((r: RunSummary) => ({
      id: r.id,
      agent_slug: r.agent_slug,
      status: r.status,
      created_at: r.created_at,
    }))
  } catch {}
})

async function analyze() {
  const text = prompt.value.trim()
  if (!text || sending.value) return

  sending.value = true
  analysis.value = ''
  runStatus.value = 'queued'

  try {
    const resp: RunResponse = await engineApi.createRun({
      thread_id: threadId.value,
      uid: uid.value,
      message: text,
    })

    runStatus.value = resp.status

    let run = resp
    while (run.status === 'queued') {
      await new Promise((r) => setTimeout(r, 1000))
      run = await engineApi.getRun(resp.id)
      runStatus.value = run.status
    }

    while (run.status === 'running') {
      await new Promise((r) => setTimeout(r, 1500))
      run = await engineApi.getRun(resp.id)
      runStatus.value = run.status
    }

    if (run.status === 'completed') {
      const events = await engineApi.listRunEvents(resp.id, 100)
      const completed = events.find((e) => e.event_type === 'run_completed')
      if (completed?.payload) {
        if (typeof completed.payload.result === 'string') {
          analysis.value = completed.payload.result
        } else if (typeof completed.payload === 'string') {
          analysis.value = completed.payload
        } else {
          analysis.value = JSON.stringify(completed.payload, null, 2)
        }
      } else {
        analysis.value = t('productB.analyzeComplete')
      }
    } else if (run.status === 'failed') {
      analysis.value = t('productB.analyzeFailed', { message: run.error_message || 'unknown error' })
    }

    const listResp = await engineApi.listRuns(threadId.value, 20)
    runHistory.value = listResp.runs.map((r: RunSummary) => ({
      id: r.id,
      agent_slug: r.agent_slug,
      status: r.status,
      created_at: r.created_at,
    }))
  } catch (e: any) {
    analysis.value = t('productB.requestFailed', { message: e?.message || e })
  } finally {
    sending.value = false
  }
}

function newSession() {
  threadId.value = 'thread-' + Math.random().toString(36).slice(2, 12)
  analysis.value = ''
  runStatus.value = ''
  prompt.value = ''
  runHistory.value = []
}

function handleLogout() {
  logout()
  router.replace('/login')
}

const statusTag = (s: string) => {
  if (s === 'completed') return { type: 'success' as const, text: t('run.completed') }
  if (s === 'failed') return { type: 'danger' as const, text: t('run.failed') }
  if (s === 'running') return { type: 'warning' as const, text: t('run.running') }
  if (s === 'queued') return { type: 'info' as const, text: t('run.queued') }
  return { type: '' as const, text: s }
}
</script>

<template>
  <div class="pb-app">
    <header class="pb-header">
      <div class="pb-logo">
        <el-icon :size="24"><DataAnalysis /></el-icon>
        <span>{{ $t('productB.title') }}</span>
      </div>
      <div class="pb-status">
        <el-tag v-if="engineOk" type="success" size="small">{{ $t('productB.engineOnline') }}</el-tag>
        <el-tag v-else type="danger" size="small">{{ $t('productB.engineOffline') }}</el-tag>
        <el-button size="small" text @click="newSession">
          <el-icon><RefreshLeft /></el-icon> {{ $t('productB.newSession') }}
        </el-button>
        <el-button size="small" text @click="handleLogout">
          <el-icon><SwitchButton /></el-icon> 退出
        </el-button>
      </div>
    </header>

    <main class="pb-main">
      <section class="pb-input">
        <div class="pb-toolbar">
          <el-tooltip content="基于启发式+LLM双轨复杂度判定与三层流水线自动选择最佳Agent" placement="top">
            <span class="auto-route-hint">🧭 智能路由 · 自动选择最佳 Agent</span>
          </el-tooltip>
        </div>
        <div class="pb-textarea">
          <el-input
            v-model="prompt"
            type="textarea"
            :rows="4"
            :autosize="{ minRows: 4, maxRows: 8 }"
            :disabled="sending"
            :placeholder="$t('productB.inputPlaceholder')"
            resize="none"
          />
        </div>
        <div class="pb-actions">
          <el-button
            type="primary"
            size="large"
            :loading="sending"
            :disabled="!prompt.trim() || !engineOk"
            @click="analyze"
          >
            <el-icon><Promotion /></el-icon> {{ $t('productB.startAnalyze') }}
          </el-button>
          <span v-if="runStatus" class="pb-run-status">
            {{ $t('productB.status') }}: <el-tag :type="statusTag(runStatus).type" size="small">{{ statusTag(runStatus).text }}</el-tag>
          </span>
        </div>
      </section>

      <section class="pb-output">
        <div v-if="analysis" class="pb-analysis-result">
          <h3><el-icon><Document /></el-icon> {{ $t('productB.analysisResult') }}</h3>
          <pre>{{ analysis }}</pre>
        </div>
        <div v-else class="pb-empty">
          <el-icon :size="48" color="#c0c4cc"><DataLine /></el-icon>
          <p>{{ $t('productB.analysisEmpty') }}</p>
        </div>
      </section>

      <section class="pb-history" v-if="runHistory.length > 0">
        <h3><el-icon><Clock /></el-icon> {{ $t('productB.history') }} ({{ runHistory.length }})</h3>
        <el-table :data="runHistory" size="small" stripe>
          <el-table-column prop="id" :label="$t('productB.runId')" width="180">
            <template #default="{ row }">
              <code>{{ row.id.slice(0, 16) }}…</code>
            </template>
          </el-table-column>
          <el-table-column prop="agent_slug" label="Agent" width="140" />
          <el-table-column prop="status" :label="$t('productB.status')" width="100">
            <template #default="{ row }">
              <el-tag :type="statusTag(row.status).type" size="small">{{ statusTag(row.status).text }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" :label="$t('common.createTime')" />
        </el-table>
      </section>
    </main>

    <footer class="pb-footer">
      <span>{{ $t('productB.footer') }}</span>
    </footer>
  </div>
</template>

<style lang="scss" scoped>
.pb-app {
  display: flex; flex-direction: column; height: 100vh; background: #f8f9fb;
}
.pb-header {
  display: flex; justify-content: space-between; align-items: center;
  padding: 16px 32px; background: #fff; border-bottom: 1px solid #ebeef5;
  box-shadow: 0 1px 4px rgba(0,0,0,0.04);

  .pb-logo { display: flex; gap: 10px; align-items: center; font-size: 18px; font-weight: 600; color: #303133; }
  .pb-status { display: flex; gap: 16px; align-items: center; }
}

.pb-main {
  flex: 1; overflow-y: auto; padding: 24px 32px; display: flex; flex-direction: column; gap: 24px;
}

.pb-input {
  background: #fff; padding: 20px; border-radius: 12px; border: 1px solid #ebeef5;
  box-shadow: 0 2px 12px rgba(0,0,0,0.04);

  .pb-toolbar { display: flex; gap: 12px; align-items: center; margin-bottom: 12px; color: #606266; font-size: 14px; }
  .auto-route-hint {
    font-size: 12px;
    color: #409eff;
    background: #ecf5ff;
    padding: 4px 12px;
    border-radius: 12px;
    border: 1px solid #d9ecff;
  }
  .pb-textarea { margin-bottom: 12px; }
  .pb-actions { display: flex; gap: 16px; align-items: center; }
  .pb-run-status { margin-left: auto; font-size: 13px; color: #909399; }
}

.pb-output {
  background: #fff; padding: 20px; border-radius: 12px; border: 1px solid #ebeef5;
  min-height: 200px;

  .pb-analysis-result h3 {
    display: flex; gap: 8px; align-items: center; margin: 0 0 12px;
    font-size: 15px; color: #303133;
  }
  pre {
    white-space: pre-wrap; word-break: break-word; background: #f5f7fa;
    padding: 16px; border-radius: 8px; font-size: 13px; line-height: 1.7;
    margin: 0; color: #606266;
  }
  .pb-empty {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    height: 200px; color: #909399; gap: 12px;
  }
}

.pb-history {
  background: #fff; padding: 20px; border-radius: 12px; border: 1px solid #ebeef5;

  h3 { display: flex; gap: 8px; align-items: center; margin: 0 0 12px; font-size: 15px; color: #303133; }
}

.pb-footer {
  padding: 12px 32px; text-align: center; color: #c0c4cc; font-size: 12px; background: #fff;
  border-top: 1px solid #ebeef5;
}
</style>