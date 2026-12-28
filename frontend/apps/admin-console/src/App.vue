<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import { ElMessage } from 'element-plus'
import { useAuthStore } from './stores/auth'
import { usePermissionStore } from './stores/permission'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const permissionStore = usePermissionStore()
const { t } = useAppI18n()
const currentTitle = computed(() => t((route.meta.title as string) || 'admin.engineStatus'))
const isPublic = computed(() => route.meta.public === true)

const menuGroupOf: Record<string, string> = {
  '/admin/dashboard': 'overview', '/admin/metrics': 'overview',
  '/admin/runs': 'runtime', '/admin/plans': 'runtime', '/admin/v3-console': 'runtime',
  '/admin/agents': 'agent', '/admin/agent-instances': 'agent', '/admin/dynamic': 'agent',
  '/admin/workflow-designer': 'agent', '/admin/batch-replan': 'agent',
  '/admin/knowledge': 'knowledge', '/admin/multimodal': 'knowledge',
  '/admin/blackboard': 'observability', '/admin/federation-circuit': 'observability',
  '/admin/swarm-monitor': 'observability', '/admin/plan-diff': 'observability',
  '/admin/wave-gantt': 'observability', '/admin/reflection-insights': 'observability',
  '/admin/causal-graph': 'observability', '/admin/checkpoints': 'observability',
  '/admin/users': 'system', '/admin/permissions': 'system', '/admin/audit-logs': 'system', '/admin/mfa-settings': 'system',
}
const openedMenus = computed(() => (menuGroupOf[route.path] ? [menuGroupOf[route.path]] : []))

function handleLogout() {
  authStore.logout()
  permissionStore.reset()
  ElMessage.success('已退出登录')
  router.replace('/admin/login')
}

onMounted(() => {
  if (authStore.isLoggedIn) permissionStore.load()
})
watch(
  () => authStore.isLoggedIn,
  (v) => {
    if (v) permissionStore.load()
    else permissionStore.reset()
  },
)
</script>

<template>
  <router-view v-if="isPublic" />
  <el-container v-else class="admin-shell">
    <el-aside width="220px" class="a-sidebar">
      <div class="logo">
        <el-icon size="20" color="#909399"><Connection /></el-icon>
        <span class="logo-text">Engine Console</span>
      </div>
      <el-menu
        :default-active="route.path"
        :default-openeds="openedMenus"
        router
        class="menu"
        background-color="#ffffff"
        text-color="#606266"
        active-text-color="#409eff"
      >
        <el-sub-menu index="overview">
          <template #title><el-icon><Monitor /></el-icon><span>{{ $t('admin.groupOverview') }}</span></template>
          <el-menu-item index="/admin/dashboard">
            <el-icon><Monitor /></el-icon><span>{{ $t('admin.engineStatus') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/metrics">
            <el-icon><DataAnalysis /></el-icon><span>{{ $t('admin.metrics') }}</span>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="system">
          <template #title><el-icon><Lock /></el-icon><span>{{ $t('admin.groupSystem') }}</span></template>
          <el-menu-item index="/admin/users" v-if="permissionStore.canSystemAction('user:view')">
            <el-icon><User /></el-icon><span>{{ $t('admin.userMgmt') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/permissions" v-if="permissionStore.canSystemAction('system:view')">
            <el-icon><Lock /></el-icon><span>{{ $t('admin.permissionMgmt') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/audit-logs" v-if="permissionStore.canSystemAction('audit:view')">
            <el-icon><Document /></el-icon><span>{{ $t('admin.auditLogs') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/mfa-settings">
            <el-icon><Key /></el-icon><span>MFA 安全设置</span>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="agent">
          <template #title><el-icon><Cpu /></el-icon><span>{{ $t('admin.groupAgent') }}</span></template>
          <el-menu-item index="/admin/agents">
            <el-icon><Cpu /></el-icon><span>{{ $t('admin.agentSkeleton') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/agent-instances">
            <el-icon><Key /></el-icon><span>{{ $t('admin.agentInstance') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/dynamic">
            <el-icon><Share /></el-icon><span>{{ $t('admin.dynamicOrchestration') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/workflow-designer">
            <el-icon><Share /></el-icon><span>{{ $t('admin.workflowDesigner') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/batch-replan">
            <el-icon><Operation /></el-icon><span>{{ $t('admin.batchReplan') }}</span>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="knowledge">
          <template #title><el-icon><Collection /></el-icon><span>{{ $t('admin.groupKnowledge') }}</span></template>
          <el-menu-item index="/admin/knowledge">
            <el-icon><Collection /></el-icon><span>{{ $t('admin.knowledgeMgmt') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/multimodal">
            <el-icon><Picture /></el-icon><span>{{ $t('admin.multimodalResource') }}</span>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="runtime">
          <template #title><el-icon><Tickets /></el-icon><span>{{ $t('admin.groupRuntime') }}</span></template>
          <el-menu-item index="/admin/runs">
            <el-icon><Tickets /></el-icon><span>{{ $t('admin.runMonitor') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/plans">
            <el-icon><Operation /></el-icon><span>{{ $t('admin.planMonitor') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/v3-console">
            <el-icon><Monitor /></el-icon><span>{{ $t('admin.phase31Console') }}</span>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="observability">
          <template #title><el-icon><DataAnalysis /></el-icon><span>{{ $t('admin.groupObservability') }}</span></template>
          <el-menu-item index="/admin/causal-graph">
            <el-icon><Share /></el-icon><span>{{ $t('admin.causalGraph') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/plan-diff">
            <el-icon><Document /></el-icon><span>{{ $t('admin.planDiff') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/wave-gantt">
            <el-icon><DataLine /></el-icon><span>{{ $t('admin.waveGantt') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/reflection-insights">
            <el-icon><ChatDotRound /></el-icon><span>{{ $t('admin.reflectionInsights') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/checkpoints">
            <el-icon><Collection /></el-icon><span>{{ $t('admin.checkpoints') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/blackboard">
            <el-icon><Tickets /></el-icon><span>{{ $t('admin.tieredBlackboard') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/federation-circuit">
            <el-icon><Connection /></el-icon><span>{{ $t('admin.federationCircuit') }}</span>
          </el-menu-item>
          <el-menu-item index="/admin/swarm-monitor">
            <el-icon><Cpu /></el-icon><span>{{ $t('admin.swarmMonitor') }}</span>
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="a-header">
        <span class="a-title">{{ currentTitle }}</span>
        <div class="a-header-right">
          <el-tag v-if="authStore.user" type="info" effect="plain" size="small">
            {{ authStore.user.tenant_id }}
          </el-tag>
          <el-dropdown v-if="authStore.user" @command="(cmd: string) => { if (cmd === 'logout') handleLogout() }">
            <span class="user-trigger">
              <el-avatar :size="24" style="background:#409eff">{{ authStore.user.username.charAt(0).toUpperCase() }}</el-avatar>
              <span class="username">{{ authStore.user.username }}</span>
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>
      <el-main class="a-main">
        <router-view v-slot="{ Component }">
          <transition name="fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<style lang="scss" scoped>
.admin-shell {
  height: 100%;
  overflow: hidden;
}
.a-sidebar {
  background: #fff; border-right: 1px solid #ebeef5;
  height: 100%;
  overflow: hidden;
  display: flex;
  flex-direction: column;

  .logo {
    height: 56px; display: flex; align-items: center; gap: 8px;
    border-bottom: 1px solid #ebeef5; padding: 0 16px;
    flex-shrink: 0;
    .logo-text { font-size: 14px; font-weight: 600; color: #303133; }
  }
  .menu {
    border-right: none;
    flex: 1;
    overflow-y: auto;
    min-height: 0;
  }
}
:deep(.el-container) {
  height: 100%;
  overflow: hidden;
}
.a-header {
  background: #fff; border-bottom: 1px solid #ebeef5;
  display: flex; align-items: center; justify-content: space-between;
  height: 56px !important;
  flex-shrink: 0 !important;
  .a-title { font-size: 16px; font-weight: 500; }
}
.a-header-right {
  display: flex; align-items: center; gap: 12px;
  .user-trigger {
    display: inline-flex; align-items: center; gap: 6px;
    cursor: pointer;
    .username { font-size: 13px; color: #606266; }
  }
}
.a-main {
  background: #f5f7fa;
  padding: 0;
  overflow: hidden !important;
  flex: 1;
  height: 0;
}
.fade-enter-active, .fade-leave-active { transition: opacity 0.15s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
</style>