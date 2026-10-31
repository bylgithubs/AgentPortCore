<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'

interface EngineCircuitState {
  engine_id: string
  state: 'CLOSED' | 'OPEN' | 'HALF_OPEN'
  consecutive_failures: number
  tokens_remaining: number
  last_transition_ms: number
}

interface FederationStatus {
  enabled: boolean
  engines: EngineCircuitState[]
  remote_calls_total: number
  remote_calls_failed: number
  endpoints_configured: number
  agents_discovered: number
  agents_available: number
}

const loading = ref(false)
const error = ref<string | null>(null)
const status = ref<FederationStatus | null>(null)

async function fetchStatus() {
  loading.value = true
  try {
    const resp = await fetch('/api/v1/federation/status')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    status.value = await resp.json()
    error.value = null
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

onMounted(fetchStatus)

function stateClass(state: string) {
  switch (state) {
    case 'OPEN': return 'state-open'
    case 'HALF_OPEN': return 'state-half-open'
    default: return 'state-closed'
  }
}

function stateLabel(state: string) {
  switch (state) {
    case 'OPEN': return '🔴 OPEN'
    case 'HALF_OPEN': return '🟡 HALF_OPEN'
    default: return '🟢 CLOSED'
  }
}

const errorRate = computed(() => {
  if (!status.value || status.value.remote_calls_total === 0) return 0
  return ((status.value.remote_calls_failed / status.value.remote_calls_total) * 100).toFixed(1)
})

defineExpose({ refresh: fetchStatus })
</script>

<template>
  <div class="federation-status-panel">
    <div class="panel-header">
      <h3>Federation 联邦引擎状态</h3>
      <button @click="fetchStatus" :disabled="loading" class="refresh-btn">
        {{ loading ? '刷新中...' : '🔄 刷新' }}
      </button>
    </div>

    <div v-if="error" class="error-banner">⚠️ {{ error }}</div>

    <div v-else-if="status" class="status-content">
      <div class="summary-grid">
        <div class="summary-card">
          <span class="summary-label">远程调用</span>
          <span class="summary-value">{{ status.remote_calls_total }}</span>
        </div>
        <div class="summary-card">
          <span class="summary-label">失败率</span>
          <span class="summary-value" :class="{ 'danger': Number(errorRate) > 10 }">{{ errorRate }}%</span>
        </div>
        <div class="summary-card">
          <span class="summary-label">已发现 Agent</span>
          <span class="summary-value">{{ status.agents_discovered }} / {{ status.agents_available }} 可用</span>
        </div>
        <div class="summary-card">
          <span class="summary-label">引擎节点</span>
          <span class="summary-value">{{ status.engines.length }}</span>
        </div>
      </div>

      <table class="engine-table">
        <thead>
          <tr>
            <th>引擎 ID</th>
            <th>熔断器状态</th>
            <th>连续失败</th>
            <th>Token 剩余</th>
            <th>上次转换</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="eng in status.engines" :key="eng.engine_id">
            <td><code>{{ eng.engine_id }}</code></td>
            <td><span :class="['state-badge', stateClass(eng.state)]">{{ stateLabel(eng.state) }}</span></td>
            <td>{{ eng.consecutive_failures }}</td>
            <td>{{ eng.tokens_remaining }}</td>
            <td>{{ eng.last_transition_ms > 0 ? `${eng.last_transition_ms}ms` : '-' }}</td>
          </tr>
          <tr v-if="status.engines.length === 0">
            <td colspan="5" class="empty-row">暂无联邦引擎注册</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else class="empty-state">点击刷新获取状态</div>
  </div>
</template>

<style scoped>
.federation-status-panel {
  background: var(--panel-bg, #ffffff);
  border-radius: 12px;
  padding: 16px;
  border: 1px solid var(--border, #e5e7eb);
}
.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}
.panel-header h3 { margin: 0; font-size: 16px; font-weight: 600; }
.refresh-btn {
  padding: 6px 12px;
  border-radius: 6px;
  border: 1px solid var(--border, #d1d5db);
  background: var(--btn-bg, #f9fafb);
  cursor: pointer;
  font-size: 13px;
}
.refresh-btn:hover { background: var(--btn-hover, #f3f4f6); }
.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
  margin-bottom: 16px;
}
.summary-card {
  background: var(--card-bg, #f9fafb);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.summary-label { font-size: 12px; color: var(--text-muted, #6b7280); }
.summary-value { font-size: 18px; font-weight: 600; }
.summary-value.danger { color: #dc2626; }
.engine-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.engine-table th, .engine-table td {
  padding: 8px 12px;
  text-align: left;
  border-bottom: 1px solid var(--border, #e5e7eb);
}
.engine-table th {
  background: var(--table-header, #f3f4f6);
  font-weight: 600;
}
.state-badge {
  padding: 2px 8px;
  border-radius: 12px;
  font-size: 12px;
  font-weight: 500;
}
.state-closed { background: #d1fae5; color: #065f46; }
.state-open { background: #fee2e2; color: #991b1b; }
.state-half-open { background: #fef3c7; color: #92400e; }
.error-banner {
  background: #fee2e2;
  color: #991b1b;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
}
.empty-row, .empty-state {
  text-align: center;
  color: var(--text-muted, #6b7280);
  padding: 24px;
}
code {
  background: var(--code-bg, #f3f4f6);
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
}
</style>