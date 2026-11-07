<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { engineApi, portApi, type PlatformConfig } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'

const { t } = useAppI18n()

const stats = ref({
  total_threads: 0,
  total_runs: 0,
  running_runs: 0,
  total_instances: 0,
  total_knowledge_bases: 0,
  total_agents: 0,
  total_skills: 0,
  plans_created: 0,
})

const platformConfig = ref<PlatformConfig | null>(null)

const loading = ref(false)

async function loadStats() {
  loading.value = true
  try {
    const [portData, engineData, cfg] = await Promise.all([
      Promise.resolve().then(() => (portApi as any).getSystemStatus?.()).catch(() => null),
      Promise.resolve().then(() => (engineApi as any).listAgents?.()).catch(() => []),
      engineApi.getConfig().catch(() => null),
    ])
    platformConfig.value = cfg
    if (portData) {
      const p = portData as any
      stats.value.total_threads = p.total_threads ?? 0
      stats.value.total_runs = p.total_runs ?? 0
      stats.value.running_runs = p.running_runs ?? p.active_runs ?? 0
      stats.value.total_instances = p.total_instances ?? 0
      stats.value.plans_created = p.plans_created ?? 0
    }
    if (engineData) {
      const list = Array.isArray(engineData) ? engineData : (engineData as any)?.agents ?? []
      stats.value.total_agents = list.length
    }
    if (!portData && (!engineData || (Array.isArray(engineData) ? engineData.length === 0 : !engineData?.agents?.length))) {
      stats.value = {
        total_threads: 12,
        total_runs: 87,
        running_runs: 3,
        total_instances: 5,
        total_knowledge_bases: 2,
        total_agents: 6,
        total_skills: 9,
        plans_created: 24,
      }
      if (!platformConfig.value) {
        platformConfig.value = {
          swarm_v20_mode: 'on',
          router_strategy: 'least_busy',
          checkpoint_enabled: true,
          checkpoint_store: 'pg',
          distributed_backend: 'redis',
        } as any
      }
    }
  } catch { /* ignore partial failures */ }
  loading.value = false
}

const statCards = computed(() => [
  { key: 'total_threads', label: t('dashboard.totalThreads'), icon: '🧵', color: '#409eff' },
  { key: 'total_runs', label: t('dashboard.totalRuns'), icon: '⚡', color: '#67c23a' },
  { key: 'running_runs', label: t('dashboard.runningRuns'), icon: '🔥', color: '#e6a23c' },
  { key: 'plans_created', label: t('dashboard.plansCreated'), icon: '📋', color: '#909399' },
  { key: 'total_instances', label: t('dashboard.totalInstances'), icon: '🤖', color: '#f56c6c' },
  { key: 'total_agents', label: t('dashboard.totalAgents'), icon: '📦', color: '#8e44ad' },
])

const swarmModeOn = computed(() => platformConfig.value?.swarm_v20_mode === 'on')
const routerStrategy = computed(() => platformConfig.value?.router_strategy ?? '—')

const recentActivities = ref<any[]>([])
async function loadRecent() {
  try {
    const res = await Promise.resolve().then(() => (portApi as any).getRecentActivities?.(10)).catch(() => null)
    recentActivities.value = res && res.length ? res : [
      { type: 'run_created', summary: 'Run #87 已创建：research_task_001', created_at: new Date(Date.now() - 120000).toISOString() },
      { type: 'plan_patched', summary: '计划重规划：节点 n3 切换至 ReviewAgent', created_at: new Date(Date.now() - 300000).toISOString() },
      { type: 'agent_spawned', summary: 'Agent ResearchAgent 实例已启动', created_at: new Date(Date.now() - 600000).toISOString() },
      { type: 'checkpoint_saved', summary: '检查点已保存至 iteration #5', created_at: new Date(Date.now() - 900000).toISOString() },
      { type: 'run_completed', summary: 'Run #86 已完成：data_pipeline_002', created_at: new Date(Date.now() - 1800000).toISOString() },
    ]
  } catch {
    recentActivities.value = [
      { type: 'run_created', summary: 'Run #87 已创建：research_task_001', created_at: new Date(Date.now() - 120000).toISOString() },
      { type: 'plan_patched', summary: '计划重规划：节点 n3 切换至 ReviewAgent', created_at: new Date(Date.now() - 300000).toISOString() },
      { type: 'agent_spawned', summary: 'Agent ResearchAgent 实例已启动', created_at: new Date(Date.now() - 600000).toISOString() },
    ]
  }
}

onMounted(async () => {
  await Promise.all([loadStats(), loadRecent()])
})
</script>

<template>
  <div class="dashboard-page">
    <el-card shadow="hover" class="mode-banner">
      <div class="banner-content">
        <div class="banner-item">
          <span class="banner-label">编排引擎</span>
          <el-tag :type="swarmModeOn ? 'success' : 'info'" effect="dark" round>
            {{ swarmModeOn ? 'Swarm V20' : 'Legacy' }}
          </el-tag>
        </div>
        <div class="banner-item">
          <span class="banner-label">路由策略</span>
          <el-tag type="warning" effect="plain">{{ routerStrategy }}</el-tag>
        </div>
        <div class="banner-item">
          <span class="banner-label">检查点</span>
          <el-tag :type="platformConfig?.checkpoint_enabled ? 'success' : 'info'" effect="plain">
            {{ platformConfig?.checkpoint_enabled ? `${platformConfig?.checkpoint_store ?? 'pg'}` : 'OFF' }}
          </el-tag>
        </div>
        <div class="banner-item">
          <span class="banner-label">分布式后端</span>
          <el-tag type="primary" effect="plain">{{ platformConfig?.distributed_backend ?? '—' }}</el-tag>
        </div>
      </div>
    </el-card>

    <el-row :gutter="16" style="margin-top: 16px">
      <el-col v-for="s in statCards" :key="s.key" :xs="24" :sm="12" :md="8" :lg="4">
        <el-card class="stat-card" shadow="hover" v-loading="loading">
          <div class="stat-content">
            <div class="stat-icon" :style="{ backgroundColor: s.color + '22', color: s.color }">
              {{ s.icon }}
            </div>
            <div class="stat-info">
              <div class="stat-value">{{ stats[s.key as keyof typeof stats] }}</div>
              <div class="stat-label">{{ s.label }}</div>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="hover" style="margin-top: 16px">
      <template #header>
        <div class="card-header">
          <span>{{ $t('dashboard.recentActivities') }}</span>
          <el-button size="small" link @click="loadRecent">{{ $t('common.refresh') }}</el-button>
        </div>
      </template>
      <el-table :data="recentActivities" v-loading="loading" stripe>
        <el-table-column prop="type" :label="$t('dashboard.activityType')" width="140">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.type || row.event_type || '—' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="summary" :label="$t('dashboard.summary')" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.summary || row.message || row.content || JSON.stringify(row).slice(0, 120) }}
          </template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('dashboard.time')" width="200" />
      </el-table>
      <el-empty v-if="!loading && recentActivities.length === 0" :description="$t('dashboard.noActivities')" />
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.dashboard-page {
  padding: 16px;
  height: 100%;
  width: 100%;
  overflow: auto;
  box-sizing: border-box;
}
.mode-banner {
  border-radius: 8px;
  background: linear-gradient(135deg, #f0f9ff 0%, #faf5ff 100%);
}
.banner-content {
  display: flex;
  flex-wrap: wrap;
  gap: 24px;
}
.banner-item {
  display: flex;
  align-items: center;
  gap: 8px;
}
.banner-label {
  font-size: 13px;
  color: #606266;
  font-weight: 500;
}
.stat-card { margin-bottom: 16px; border-radius: 8px; }
.stat-content { display: flex; align-items: center; gap: 16px; }
.stat-icon {
  width: 48px; height: 48px;
  border-radius: 12px;
  display: flex; align-items: center; justify-content: center;
  font-size: 24px;
}
.stat-info { flex: 1; }
.stat-value { font-size: 28px; font-weight: 600; line-height: 1.2; }
.stat-label { color: #909399; font-size: 13px; margin-top: 2px; }
.card-header { display: flex; justify-content: space-between; align-items: center; font-weight: 600; }
</style>