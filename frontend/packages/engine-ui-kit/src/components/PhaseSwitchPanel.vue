<script setup lang="ts">
import { ref, onMounted } from 'vue'

interface PhaseSwitch {
  key: string
  label: string
  phase: string
  enabled: boolean
}

const switches = ref<PhaseSwitch[]>([])
const loading = ref(true)
const error = ref<string | null>(null)

const phaseMeta: Record<string, { label: string; icon: string }> = {
  phase5: { label: 'Phase 5 · PlanMemory 质量感知', icon: '🧠' },
  phase7: { label: 'Phase 7 · 条件分支 LLM 化', icon: '🔀' },
  phase8: { label: 'Phase 8 · 运行时动态加节点', icon: '⚡' },
  phase9: { label: 'Phase 9 · 执行过程元认知', icon: '🔍' },
  phase10: { label: 'Phase 10 · 跨引擎 Federation', icon: '🌐' },
  phase11: { label: 'Phase 11 · Supervisor While-Loop', icon: '🎯' },
  phase12: { label: 'Phase 12 · Batch Replanner', icon: '🔁' },
  phase13: { label: 'Phase 13 · Tiered Blackboard', icon: '📋' },
  phase14: { label: 'Phase 14 · Federation Circuit V2', icon: '🔌' },
  phase15: { label: 'Phase 15 · Dynamic Execution Mode', icon: '🎚️' },
  phase16: { label: 'Phase 16 · Causal Graph', icon: '🔗' },
  phase17: { label: 'Phase 17 · Delta Checkpoint', icon: '💾' },
}

async function loadSwitches() {
  loading.value = true
  error.value = null
  try {
    const resp = await fetch('/v1/dynamic/phase-switches')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const data = await resp.json()
    const rawMap: Record<string, boolean> =
      data && typeof data.phases === 'object' ? data.phases : (data as Record<string, boolean>)
    switches.value = Object.entries(rawMap).map(([k, v]) => {
      const phase = k.split('_')[0]
      const key = k.replace(`${phase}_`, '')
      return {
        key: k,
        label: key.replace(/_/g, ' '),
        phase,
        enabled: !!v,
      }
    })
  } catch (e: any) {
    error.value = e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

function groupByPhase(list: PhaseSwitch[]) {
  const groups: Record<string, PhaseSwitch[]> = {}
  for (const s of list) {
    if (!groups[s.phase]) groups[s.phase] = []
    groups[s.phase].push(s)
  }
  return groups
}

onMounted(loadSwitches)
</script>

<template>
  <div class="phase-switch-panel">
    <div class="panel-header">
      <h3>🧬 Phase 开关面板</h3>
      <button @click="loadSwitches" :disabled="loading" class="refresh-btn">
        {{ loading ? '⏳' : '🔄' }} 刷新
      </button>
    </div>

    <div v-if="error" class="error-banner">
      ⚠️ {{ error }}
    </div>

    <div v-if="loading && switches.length === 0" class="loading-state">加载中...</div>

    <div v-for="(items, phase) in groupByPhase(switches)" :key="phase" class="phase-group">
      <div class="phase-title">
        <span>{{ phaseMeta[phase]?.icon || '📦' }}</span>
        <strong>{{ phaseMeta[phase]?.label || phase }}</strong>
        <span class="phase-count">{{ items.filter(i => i.enabled).length }}/{{ items.length }}</span>
      </div>
      <div class="switch-grid">
        <div
          v-for="s in items"
          :key="s.key"
          class="switch-item"
          :class="{ active: s.enabled }"
        >
          <span class="switch-dot" />
          <span class="switch-label">{{ s.label }}</span>
          <span class="switch-state">{{ s.enabled ? 'ON' : 'OFF' }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.phase-switch-panel {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 16px;
  background: #fafbfc;
  font-family: -apple-system, sans-serif;
  font-size: 13px;
}
.panel-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.panel-header h3 { margin: 0; font-size: 15px; }
.refresh-btn { padding: 4px 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: white; cursor: pointer; font-size: 12px; }
.refresh-btn:hover { background: #f1f5f9; }
.error-banner { background: #fef2f2; color: #dc2626; padding: 8px 12px; border-radius: 6px; margin-bottom: 8px; font-size: 12px; }
.loading-state { color: #94a3b8; font-size: 12px; }
.phase-group { margin-bottom: 14px; }
.phase-group:last-child { margin-bottom: 0; }
.phase-title { display: flex; align-items: center; gap: 8px; padding: 6px 0; border-bottom: 1px solid #e2e8f0; margin-bottom: 8px; }
.phase-title strong { font-size: 13px; }
.phase-count { background: #e2e8f0; padding: 1px 8px; border-radius: 10px; font-size: 11px; color: #475569; }
.switch-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 6px; }
.switch-item { display: flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 6px; background: white; border: 1px solid #e2e8f0; font-size: 12px; }
.switch-item.active { border-color: #22c55e; background: #f0fdf4; }
.switch-dot { width: 8px; height: 8px; border-radius: 50%; background: #cbd5e1; }
.switch-item.active .switch-dot { background: #22c55e; }
.switch-label { flex: 1; color: #334155; }
.switch-state { font-size: 10px; font-weight: 600; color: #94a3b8; }
.switch-item.active .switch-state { color: #16a34a; }
</style>