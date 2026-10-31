<template>
  <div class="federation-dashboard">
    <el-card>
      <template #header>
        <div class="header">
          <span>Federation Circuit Breaker (Agent 粒度)</span>
          <div class="header-actions">
            <el-button :icon="Refresh" circle @click="load" :loading="loading" />
          </div>
        </div>
      </template>

      <el-row :gutter="16" class="stats-row">
        <el-col :span="6">
          <div class="stat-card">
            <div class="stat-label">Total Agents</div>
            <div class="stat-value">{{ circuits.length }}</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="stat-card state-closed">
            <div class="stat-label">CLOSED (正常)</div>
            <div class="stat-value">{{ countByState('CLOSED') }}</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="stat-card state-half">
            <div class="stat-label">HALF_OPEN (探测)</div>
            <div class="stat-value">{{ countByState('HALF_OPEN') }}</div>
          </div>
        </el-col>
        <el-col :span="6">
          <div class="stat-card state-open">
            <div class="stat-label">OPEN (熔断)</div>
            <div class="stat-value">{{ countByState('OPEN') }}</div>
          </div>
        </el-col>
      </el-row>

      <el-table :data="circuits" v-loading="loading" stripe class="circuit-table">
        <el-table-column prop="engine_id" label="Engine" width="160" />
        <el-table-column prop="agent_slug" label="Agent" width="140" />
        <el-table-column prop="circuit_state" label="State" width="120">
          <template #default="{ row }">
            <el-tag :type="stateTagType(row.circuit_state)" effect="dark" round>
              {{ row.circuit_state }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="failure_count" label="Failures" width="100" />
        <el-table-column prop="success_count" label="Successes" width="100" />
        <el-table-column prop="half_open_probe_count" label="Probes" width="100" />
        <el-table-column prop="opened_at" label="Opened At" width="180">
          <template #default="{ row }">
            {{ formatTs(row.opened_at) }}
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import type { FederationCircuitStateResponse } from "@agentportcore/engine-ui-kit"
import { engineClient } from "@agentportcore/shared-lib"

const circuits = ref<FederationCircuitStateResponse[]>([])
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    circuits.value = (await engineClient.get<FederationCircuitStateResponse[]>('/v1/supervisor/federation-circuits')).data
  } catch (e: any) {
    circuits.value = []
  } finally {
    loading.value = false
  }
}

function countByState(state: string): number {
  return circuits.value.filter(c => c.circuit_state === state).length
}

function stateTagType(state: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (state) {
    case 'CLOSED': return 'success'
    case 'HALF_OPEN': return 'warning'
    case 'OPEN': return 'danger'
    default: return 'info'
  }
}

function formatTs(ts: number | null | undefined): string {
  if (!ts) return '-'
  return new Date(ts * 1000).toLocaleString()
}

onMounted(load)
</script>

<style lang="scss" scoped>
.federation-dashboard { padding: 24px; }
.header { display: flex; justify-content: space-between; align-items: center; }
.stats-row { margin-bottom: 16px; }
.stat-card {
  padding: 16px; border-radius: 8px; background: #f5f7fa;
  .stat-label { font-size: 13px; color: #909399; margin-bottom: 8px; }
  .stat-value { font-size: 28px; font-weight: 600; color: #303133; }
  &.state-closed { background: #f0f9eb; .stat-value { color: #67c23a; } }
  &.state-half { background: #fdf6ec; .stat-value { color: #e6a23c; } }
  &.state-open { background: #fef0f0; .stat-value { color: #f56c6c; } }
}
.circuit-table { margin-top: 12px; }
</style>