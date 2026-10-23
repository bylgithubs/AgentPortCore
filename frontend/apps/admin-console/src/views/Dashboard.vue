<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useEngineStore } from '@/stores/engine'
import { flowApi, portApi, type PlanStateResponse } from '@agentportcore/shared-lib'

const store = useEngineStore()
let timer: ReturnType<typeof setInterval> | null = null

const statusColor = (s?: string) =>
  s === 'ok' ? 'success' : s === 'degraded' ? 'warning' : 'danger'

const recentFlows = ref<any[]>([])
const planStates = ref<Map<string, PlanStateResponse>>(new Map())
const loadingPlans = ref(false)

const planStateColor = (state?: string) => ({
  pending: 'info', executing: 'primary', paused: 'warning',
  completed: 'success', failed: 'danger', interrupted: 'danger',
}[state ?? 'pending'] ?? 'info')

async function fetchPlanOverview() {
  try {
    const res = await flowApi.list()
    recentFlows.value = res.flows?.slice(0, 5) ?? []
    loadingPlans.value = true
    const states = new Map<string, PlanStateResponse>()
    for (const f of recentFlows.value) {
      try {
        const s = await portApi.getPlanState(f.flow_id ?? f.id ?? String(f))
        states.set(String(f.flow_id ?? f.id ?? String(f)), s)
      } catch { /* plan_id may not match */ }
    }
    planStates.value = states
  } catch { /* gateway not available */ }
  loadingPlans.value = false
}

onMounted(() => {
  store.fetchHealth()
  fetchPlanOverview()
  timer = setInterval(() => { store.fetchHealth(); fetchPlanOverview() }, 15000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="dashboard">
    <el-row :gutter="20">
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="引擎状态" :value="store.health?.status ?? 'unknown'">
            <template #value>
              <el-tag :type="statusColor(store.health?.status)" effect="dark">
                {{ store.health?.status ?? 'unknown' }}
              </el-tag>
            </template>
          </el-statistic>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="调度器" :value="store.health?.scheduler_running ? '运行中' : '已停止'" />
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="Worker 数" :value="store.health?.active_workers ?? 0" />
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card class="stat-card">
          <el-statistic title="DB 连通" :value="store.health?.db_ok ? '正常' : '异常'" />
        </el-card>
      </el-col>
    </el-row>

    <el-card v-if="store.error" class="error-card" type="error">
      <template #header>连接错误</template>
      <p>{{ store.error }}</p>
      <p class="hint">确认引擎服务已启动: <code>docker compose up -d agentportcore-api</code></p>
    </el-card>

    <el-card class="detail-card">
      <template #header>引擎详情</template>
      <el-descriptions v-if="store.health" :column="2" border>
        <el-descriptions-item label="引擎标识">{{ store.health.engine_slug }}</el-descriptions-item>
        <el-descriptions-item label="版本">{{ store.health.version }}</el-descriptions-item>
        <el-descriptions-item label="排队 Run">{{ store.health.queued_runs }}</el-descriptions-item>
        <el-descriptions-item label="执行中 Run">{{ store.health.active_runs }}</el-descriptions-item>
      </el-descriptions>
      <el-empty v-else description="暂无数据" />
    </el-card>

    <el-card class="detail-card">
      <template #header>
        <span>Plan / Flow 状态概览</span>
        <el-tag size="small" style="margin-left: 8px">{{ recentFlows.length }} 个最近</el-tag>
      </template>
      <el-row v-if="recentFlows.length > 0" :gutter="16">
        <el-col v-for="f in recentFlows" :key="f.flow_id ?? f.id" :span="8" style="margin-bottom: 12px">
          <el-card shadow="hover" class="flow-mini">
            <div class="flow-header">
              <span class="flow-name">{{ f.flow_id ?? f.id }}</span>
              <el-tag :type="planStateColor(planStates.get(String(f.flow_id ?? f.id))?.state)" effect="dark" size="small">
                {{ planStates.get(String(f.flow_id ?? f.id))?.state ?? 'unknown' }}
              </el-tag>
            </div>
            <div class="flow-meta">
              <span>v{{ f.version ?? '1.0.0' }}</span>
              <span>{{ (f.nodes?.length ?? 0) }} nodes · {{ (f.edges?.length ?? 0) }} edges</span>
            </div>
            <el-progress
              v-if="planStates.get(String(f.flow_id ?? f.id))?.state === 'executing'"
              :percentage="60" :stroke-width="6" :show-text="false"
              :status="'success'"
            />
          </el-card>
        </el-col>
      </el-row>
      <el-empty v-else-if="!loadingPlans" description="暂无 Flow / Plan 数据" />
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.dashboard {
  padding: 24px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.stat-card { margin-bottom: 20px; }
.error-card { margin-bottom: 20px; .hint { margin-top: 12px; color: #909399; code { background: #f4f4f5; padding: 2px 6px; border-radius: 4px; } } }
.flow-mini {
  :deep(.el-card__body) { padding: 12px; }
  .flow-header {
    display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;
    .flow-name { font-weight: 600; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  }
  .flow-meta {
    display: flex; justify-content: space-between; font-size: 12px; color: #909399; margin-bottom: 8px;
  }
}
</style>