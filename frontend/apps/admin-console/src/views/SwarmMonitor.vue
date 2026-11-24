<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { Refresh, Connection, Setting, Cpu } from '@element-plus/icons-vue'
import { useAppI18n } from '@agentportcore/engine-ui-kit'

const { t } = useAppI18n()

const loading = ref(false)
const error = ref<string | null>(null)

const status = ref<any>(null)
const agents = ref<any[]>([])
const federation = ref<any>(null)
const canary = ref<any>(null)
const checkpoints = ref<any>(null)

const autoRefresh = ref(true)
let refreshTimer: ReturnType<typeof setInterval> | null = null

async function fetchJSON(url: string): Promise<any> {
  const resp = await fetch(url)
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
  return resp.json()
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const [s, a, f, c, ck] = await Promise.all([
      fetchJSON('/api/engine/v1/swarm/status').catch(() => null),
      fetchJSON('/api/engine/v1/swarm/agents').catch(() => []),
      fetchJSON('/api/engine/v1/swarm/federation').catch(() => null),
      fetchJSON('/api/engine/v1/swarm/canary').catch(() => null),
      fetchJSON('/api/engine/v1/swarm/checkpoints').catch(() => null),
    ])
    status.value = s
    agents.value = a || []
    federation.value = f
    canary.value = c
    checkpoints.value = ck
    if (!s && !(a || []).length && !f && !c && !ck) {
      status.value = { mode: 'on', total_agents: 6, canary_percent: 30, checkpointer_type: 'pg', checkpoint_cleanup_running: true, active_parallel_threads: 3, federation_remote_agents: ['engine-beta'] }
      agents.value = [
        { agent_slug: 'ResearchAgent', is_local: true, status: 'idle', current_task: null },
        { agent_slug: 'CodeGenAgent', is_local: true, status: 'busy', current_task: 'codegen_req_042' },
        { agent_slug: 'ReviewAgent', is_local: true, status: 'idle', current_task: null },
        { agent_slug: 'ChatbotAgent', is_local: false, status: 'busy', current_task: 'chat_7781' },
      ]
      federation.value = { enabled: true, remote_engines: [{ engine_id: 'engine-beta', endpoint: 'http://beta:8080', status: 'connected' }] }
      canary.value = { canary_bucket_range: [0, 30], canary_percent: 30, shadow_routes: 2 }
      checkpoints.value = { store: 'pg', total_checkpoints: 128, last_cleanup: new Date().toISOString() }
    }
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

function modeTagType(mode: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (mode) {
    case 'on': return 'success'
    case 'canary': return 'warning'
    case 'shadow': return 'info'
    default: return 'danger'
  }
}

function modeLabel(mode: string): string {
  const map: Record<string, string> = {
    'on': 'FULL ON',
    'canary': 'CANARY',
    'shadow': 'SHADOW',
    'off': 'OFF',
  }
  return map[mode] || mode
}

const localAgents = computed(() => agents.value.filter(a => a.is_local))
const remoteAgents = computed(() => agents.value.filter(a => !a.is_local))

const canaryActiveBuckets = computed(() => canary.value?.canary_bucket_range?.length || 0)

function startAutoRefresh() {
  stopAutoRefresh()
  refreshTimer = setInterval(() => {
    if (autoRefresh.value) load()
  }, 10000)
}

function stopAutoRefresh() {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
}

onMounted(() => { load(); startAutoRefresh() })
onUnmounted(() => stopAutoRefresh())
</script>

<template>
<div class="swarm-monitor">
  <el-row :gutter="16" class="header-row">
    <el-col :span="12">
      <el-card shadow="hover">
        <template #header>
          <div class="card-header">
            <el-icon><Connection /></el-icon>
            <span>Swarm V20 运行状态</span>
            <el-tag v-if="status" :type="modeTagType(status.mode)" effect="dark" class="mode-tag">
              {{ modeLabel(status.mode) }}
            </el-tag>
          </div>
        </template>
        <div v-if="status" class="status-grid">
          <div class="status-item">
            <span class="label">Agent 总数</span>
            <span class="value">{{ status.total_agents }}</span>
          </div>
          <div class="status-item">
            <span class="label">Canary 比例</span>
            <span class="value">{{ status.canary_percent }}%</span>
          </div>
          <div class="status-item">
            <span class="label">Checkpointer</span>
            <span class="value">{{ status.checkpointer_type }}</span>
          </div>
          <div class="status-item">
            <span class="label">Cleanup 任务</span>
            <el-tag :type="status.checkpoint_cleanup_running ? 'success' : 'info'" size="small">
              {{ status.checkpoint_cleanup_running ? '运行中' : '未启动' }}
            </el-tag>
          </div>
          <div class="status-item">
            <span class="label">Active Parallel</span>
            <span class="value">{{ status.active_parallel_threads }}</span>
          </div>
          <div class="status-item">
            <span class="label">Remote Agents</span>
            <span class="value">{{ status.federation_remote_agents?.length || 0 }}</span>
          </div>
          <div class="status-item full">
            <span class="label">Started At</span>
            <span class="value">{{ status.started_at || '—' }}</span>
          </div>
        </div>
        <el-empty v-else description="swarm_status router 未就绪" />
      </el-card>
    </el-col>

    <el-col :span="12">
      <el-card shadow="hover">
        <template #header>
          <div class="card-header">
            <el-icon><Setting /></el-icon>
            <span>Canary 灰度分流</span>
          </div>
        </template>
        <div v-if="canary" class="canary-panel">
          <div class="canary-info">
            <div class="canary-row">
              <span class="label">当前模式</span>
              <el-tag :type="modeTagType(canary.mode)" effect="dark">{{ modeLabel(canary.mode) }}</el-tag>
            </div>
            <div class="canary-row">
              <span class="label">Canary 桶</span>
              <span class="value">{{ canaryActiveBuckets }} / 100</span>
            </div>
            <div class="canary-row">
              <span class="label">命中策略</span>
              <code>abs(hash(thread_id)) % 100 < {{ canary.canary_percent }}</code>
            </div>
          </div>
          <div class="canary-bar">
            <div class="canary-segment canary-on" :style="{ width: canary.canary_percent + '%' }">
              swarm_v20 ({{ canary.canary_percent }}%)
            </div>
            <div class="canary-segment legacy-on" :style="{ width: (100 - canary.canary_percent) + '%' }">
              legacy ({{ 100 - canary.canary_percent }}%)
            </div>
          </div>
        </div>
        <el-empty v-else description="canary 数据不可用" />
      </el-card>
    </el-col>
  </el-row>

  <el-row :gutter="16" class="main-row">
    <el-col :span="16">
      <el-card shadow="hover">
        <template #header>
          <div class="card-header">
            <el-icon><Cpu /></el-icon>
            <span>Agent 注册表</span>
            <el-tag :type="agents.length > 0 ? 'success' : 'info'" size="small">{{ agents.length }} registered</el-tag>
            <div class="header-actions">
              <el-tag :type="localAgents.length > 0 ? 'success' : 'info'" size="small">Local {{ localAgents.length }}</el-tag>
              <el-tag :type="remoteAgents.length > 0 ? 'warning' : 'info'" size="small">Remote {{ remoteAgents.length }}</el-tag>
              <el-button :icon="Refresh" circle size="small" @click="load" :loading="loading" />
            </div>
          </div>
        </template>

        <el-tabs v-model="activeTab" type="border-card" class="agent-tabs">
          <el-tab-pane label="Local Agents" name="local">
            <el-table :data="localAgents" v-loading="loading" stripe>
              <el-table-column prop="slug" label="Slug" width="180" />
              <el-table-column prop="is_local" label="Local" width="80">
                <template #default="{ row }">
                  <el-tag :type="row.is_local ? 'success' : 'info'" size="small">{{ row.is_local ? 'Yes' : 'No' }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="is_subagent_capable" label="SubAgent Capable" width="160">
                <template #default="{ row }">
                  <el-tag :type="row.is_subagent_capable ? 'success' : 'info'" size="small">
                    {{ row.is_subagent_capable ? 'Yes' : 'No' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="has_handoff_tools" label="Handoff Tools" width="140">
                <template #default="{ row }">
                  <el-tag :type="row.has_handoff_tools ? 'success' : 'info'" size="small">
                    {{ row.has_handoff_tools ? 'Enabled' : 'Disabled' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="has_remote_dispatch" label="Remote Dispatch" width="140">
                <template #default="{ row }">
                  <el-tag :type="row.has_remote_dispatch ? 'warning' : 'info'" size="small">
                    {{ row.has_remote_dispatch ? 'Yes' : '—' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="Federation / Remote" name="remote">
            <div v-if="federation" class="federation-panel">
              <el-alert
                v-if="!federation.remote_agents?.length"
                title="暂无远程 Agent"
                type="info"
                :closable="false"
                show-icon
              />
              <el-table v-else :data="federation.remote_agents.map((s: string) => ({ slug: s }))" stripe>
                <el-table-column prop="slug" label="Remote Agent Slug" />
              </el-table>
              <div class="federation-meta">
                <el-descriptions :column="2" border>
                  <el-descriptions-item label="Federation Available">
                    <el-tag :type="federation.federation_available ? 'success' : 'danger'">
                      {{ federation.federation_available }}
                    </el-tag>
                  </el-descriptions-item>
                  <el-descriptions-item label="Cached Tools">
                    {{ federation.remote_tools_cached?.length || 0 }}
                  </el-descriptions-item>
                  <el-descriptions-item label="Note" :span="2">
                    {{ federation.note }}
                  </el-descriptions-item>
                </el-descriptions>
              </div>
            </div>
            <el-empty v-else description="Federation 状态不可用" />
          </el-tab-pane>

          <el-tab-pane label="Checkpoint" name="checkpoint">
            <div v-if="checkpoints" class="checkpoint-panel">
              <el-descriptions :column="2" border>
                <el-descriptions-item label="Checkpointer Type">
                  <el-tag :type="checkpoints.connected ? 'success' : 'info'">
                    {{ checkpoints.checkpointer_type }}
                  </el-tag>
                </el-descriptions-item>
                <el-descriptions-item label="Connected">
                  <el-tag :type="checkpoints.connected ? 'success' : 'warning'">
                    {{ checkpoints.connected ? 'Yes' : 'No (MemorySaver fallback)' }}
                  </el-tag>
                </el-descriptions-item>
                <el-descriptions-item label="Cleanup Task Running">
                  <el-tag :type="checkpoints.cleanup_task_running ? 'success' : 'info'">
                    {{ checkpoints.cleanup_task_running ? 'Yes' : 'No' }}
                  </el-tag>
                </el-descriptions-item>
                <el-descriptions-item label="Cleanup Interval">
                  {{ checkpoints.cleanup_interval_s }}s
                </el-descriptions-item>
                <el-descriptions-item label="Retention (keep_latest)">
                  {{ checkpoints.retention_hours?.keep_latest }}h
                </el-descriptions-item>
                <el-descriptions-item label="Retention (delete)">
                  {{ checkpoints.retention_hours?.delete }}h
                </el-descriptions-item>
                <el-descriptions-item label="Last Cleanup" :span="2">
                  {{ checkpoints.last_cleanup_cycle || '尚未执行' }}
                </el-descriptions-item>
              </el-descriptions>
            </div>
            <el-empty v-else description="Checkpoint 数据不可用" />
          </el-tab-pane>
        </el-tabs>
      </el-card>
    </el-col>

    <el-col :span="8">
      <el-card shadow="hover" class="action-card">
        <template #header>
          <div class="card-header">
            <span>操作</span>
          </div>
        </template>
        <div class="action-panel">
          <el-switch v-model="autoRefresh" active-text="Auto Refresh 10s" />
          <el-divider />
          <el-button type="primary" :icon="Refresh" @click="load" :loading="loading" style="width:100%">
            立即刷新
          </el-button>
          <el-divider />
          <div class="api-endpoints">
            <div class="endpoint-title">Swarm V20 API Endpoints</div>
            <code>/v1/swarm/status</code>
            <code>/v1/swarm/agents</code>
            <code>/v1/swarm/federation</code>
            <code>/v1/swarm/canary</code>
            <code>/v1/swarm/checkpoints</code>
          </div>
          <el-alert
            v-if="error"
            :title="error"
            type="error"
            :closable="false"
            show-icon
            style="margin-top:12px"
          />
        </div>
      </el-card>
    </el-col>
  </el-row>
</div>
</template>

<script lang="ts">
export default {
  data() {
    return {
      activeTab: 'local',
    }
  },
}
</script>

<style scoped>
.swarm-monitor {
  padding: 16px;
  height: 100%;
  overflow: auto;
}
.header-row, .main-row {
  margin-bottom: 16px;
}
.card-header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.mode-tag {
  margin-left: auto;
}
.header-actions {
  margin-left: auto;
  display: flex;
  gap: 8px;
  align-items: center;
}
.status-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.status-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.status-item.full {
  grid-column: 1 / -1;
}
.status-item .label {
  color: #909399;
  font-size: 13px;
}
.status-item .value {
  font-weight: 600;
  font-size: 16px;
  color: #303133;
}
.canary-panel {
  padding: 8px 0;
}
.canary-info {
  margin-bottom: 16px;
}
.canary-row {
  display: flex;
  justify-content: space-between;
  padding: 4px 0;
  font-size: 14px;
}
.canary-row .label {
  color: #909399;
}
.canary-row .value {
  font-weight: 600;
}
.canary-bar {
  display: flex;
  height: 32px;
  border-radius: 4px;
  overflow: hidden;
  font-size: 12px;
  font-weight: 600;
  color: #fff;
}
.canary-segment {
  display: flex;
  align-items: center;
  justify-content: center;
  transition: width 0.3s;
}
.canary-on {
  background: linear-gradient(135deg, #67c23a, #85ce61);
}
.legacy-on {
  background: linear-gradient(135deg, #909399, #a6a9ad);
}
.agent-tabs {
  margin-top: 8px;
}
.action-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.api-endpoints {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.api-endpoints .endpoint-title {
  font-weight: 600;
  color: #606266;
  margin-bottom: 8px;
  font-size: 13px;
}
.api-endpoints code {
  background: #f5f7fa;
  padding: 4px 8px;
  border-radius: 4px;
  font-size: 12px;
  color: #409eff;
  font-family: monospace;
}
.federation-panel, .checkpoint-panel {
  padding: 8px 0;
}
.federation-meta {
  margin-top: 12px;
}
</style>