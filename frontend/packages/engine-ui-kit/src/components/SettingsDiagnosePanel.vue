<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'

interface SwitchEntry {
  key: string
  current: boolean
  default: boolean
  overridden: boolean
  phase: string
  description: string
}

interface DiagnoseResponse {
  switches: SwitchEntry[]
  total: number
  enabled_count: number
  overridden_count: number
  generated_at: string
}

const loading = ref(false)
const error = ref<string | null>(null)
const data = ref<DiagnoseResponse | null>(null)
const filter = ref<'all' | 'enabled' | 'disabled' | 'overridden'>('all')

async function fetchDiagnose() {
  loading.value = true
  try {
    const resp = await fetch('/api/v1/settings/diagnose')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    data.value = await resp.json()
    error.value = null
  } catch (e: any) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

onMounted(fetchDiagnose)

const grouped = computed(() => {
  if (!data.value) return [] as { phase: string; switches: SwitchEntry[] }[]
  const map = new Map<string, SwitchEntry[]>()
  for (const s of data.value.switches) {
    if (filter.value === 'enabled' && !s.current) continue
    if (filter.value === 'disabled' && s.current) continue
    if (filter.value === 'overridden' && !s.overridden) continue
    const list = map.get(s.phase) || []
    list.push(s)
    map.set(s.phase, list)
  }
  return Array.from(map.entries()).map(([phase, switches]) => ({ phase, switches }))
})

defineExpose({ refresh: fetchDiagnose })
</script>

<template>
  <div class="settings-diagnose-panel">
    <div class="panel-header">
      <h3>🔧 Phase 开关审计</h3>
      <button @click="fetchDiagnose" :disabled="loading" class="refresh-btn">
        {{ loading ? '刷新中...' : '🔄 刷新' }}
      </button>
    </div>

    <div v-if="error" class="error-banner">⚠️ {{ error }}</div>

    <template v-else-if="data">
      <div class="summary-bar">
        <div class="summary-item">
          <span class="label">总开关</span>
          <span class="value">{{ data.total }}</span>
        </div>
        <div class="summary-item">
          <span class="label">已启用</span>
          <span class="value enabled">{{ data.enabled_count }}</span>
        </div>
        <div class="summary-item">
          <span class="label">被覆盖</span>
          <span class="value overridden">{{ data.overridden_count }}</span>
        </div>
        <div class="summary-item">
          <span class="label">生成时间</span>
          <span class="value small">{{ data.generated_at }}</span>
        </div>
      </div>

      <div class="filter-bar">
        <button
          v-for="opt in (['all', 'enabled', 'disabled', 'overridden'] as const)"
          :key="opt"
          @click="filter = opt"
          :class="['filter-btn', { active: filter === opt }]"
        >
          {{ opt === 'all' ? '全部' : opt === 'enabled' ? '已开启' : opt === 'disabled' ? '已关闭' : '被覆盖' }}
        </button>
      </div>

      <div v-for="group in grouped" :key="group.phase" class="phase-group">
        <h4 class="phase-title">Phase {{ group.phase }}</h4>
        <table class="switch-table">
          <thead>
            <tr>
              <th>开关 Key</th>
              <th>当前值</th>
              <th>默认值</th>
              <th>覆盖</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="sw in group.switches" :key="sw.key">
              <td><code>{{ sw.key }}</code></td>
              <td>
                <span :class="['val-badge', sw.current ? 'on' : 'off']">{{ sw.current ? 'ON' : 'OFF' }}</span>
              </td>
              <td>
                <span :class="['val-badge default', sw.default ? 'on' : 'off']">{{ sw.default ? 'ON' : 'OFF' }}</span>
              </td>
              <td>
                <span v-if="sw.overridden" class="overridden-yes">⚠️ Yes</span>
                <span v-else class="overridden-no">-</span>
              </td>
              <td class="desc">{{ sw.description }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="grouped.length === 0" class="empty-state">无匹配开关</div>
    </template>

    <div v-else class="empty-state">点击刷新获取审计信息</div>
  </div>
</template>

<style scoped>
.settings-diagnose-panel {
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
.summary-bar {
  display: flex;
  gap: 24px;
  padding: 12px 16px;
  background: var(--card-bg, #f9fafb);
  border-radius: 8px;
  margin-bottom: 12px;
}
.summary-item { display: flex; flex-direction: column; gap: 2px; }
.summary-item .label { font-size: 12px; color: var(--text-muted, #6b7280); }
.summary-item .value { font-size: 18px; font-weight: 600; }
.summary-item .value.enabled { color: #059669; }
.summary-item .value.overridden { color: #d97706; }
.summary-item .value.small { font-size: 12px; font-weight: 400; color: var(--text-muted, #6b7280); }
.filter-bar { display: flex; gap: 6px; margin-bottom: 12px; }
.filter-btn {
  padding: 4px 12px;
  border-radius: 14px;
  border: 1px solid var(--border, #d1d5db);
  background: transparent;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.filter-btn.active {
  background: #3b82f6;
  color: white;
  border-color: #3b82f6;
}
.phase-group { margin-bottom: 16px; }
.phase-title { margin: 0 0 8px 0; font-size: 14px; font-weight: 600; color: var(--text-muted, #6b7280); text-transform: uppercase; letter-spacing: 0.5px; }
.switch-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.switch-table th, .switch-table td {
  padding: 8px 12px;
  text-align: left;
  border-bottom: 1px solid var(--border, #e5e7eb);
}
.switch-table th { background: var(--table-header, #f3f4f6); font-weight: 600; }
.val-badge {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 11px;
  font-weight: 600;
}
.val-badge.on { background: #d1fae5; color: #065f46; }
.val-badge.off { background: #fee2e2; color: #991b1b; }
.val-badge.default { opacity: 0.7; }
.overridden-yes { color: #d97706; font-size: 12px; }
.overridden-no { color: var(--text-muted, #9ca3af); }
.desc { color: var(--text-muted, #6b7280); max-width: 260px; font-size: 12px; }
.error-banner {
  background: #fee2e2;
  color: #991b1b;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
  margin-bottom: 8px;
}
.empty-state {
  text-align: center;
  color: var(--text-muted, #6b7280);
  padding: 32px;
}
code {
  background: var(--code-bg, #f3f4f6);
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
  font-family: 'SF Mono', Menlo, monospace;
}
</style>