<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useAppI18n } from '@agentportcore/engine-ui-kit'

const route = useRoute()
const { t } = useAppI18n()
const currentTitle = computed(() => t((route.meta.title as string) || 'admin.engineStatus'))
</script>

<template>
  <el-container class="admin-shell">
    <el-aside width="220px" class="a-sidebar">
      <div class="logo">
        <el-icon size="20" color="#909399"><Connection /></el-icon>
        <span class="logo-text">Engine Console</span>
      </div>
      <el-menu
        :default-active="route.path"
        router
        class="menu"
        background-color="#ffffff"
        text-color="#606266"
        active-text-color="#409eff"
      >
        <el-menu-item index="/admin/dashboard">
          <el-icon><Monitor /></el-icon><span>{{ $t('admin.engineStatus') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/runs">
          <el-icon><Tickets /></el-icon><span>{{ $t('admin.runMonitor') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/plans">
          <el-icon><Operation /></el-icon><span>{{ $t('admin.planMonitor') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/agents">
          <el-icon><Cpu /></el-icon><span>{{ $t('admin.agentSkeleton') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/agent-instances">
          <el-icon><Key /></el-icon><span>{{ $t('admin.agentInstance') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/knowledge">
          <el-icon><Collection /></el-icon><span>{{ $t('admin.knowledgeMgmt') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/multimodal">
          <el-icon><Picture /></el-icon><span>{{ $t('admin.multimodalResource') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/metrics">
          <el-icon><DataAnalysis /></el-icon><span>{{ $t('admin.metrics') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/dynamic">
          <el-icon><Share /></el-icon><span>{{ $t('admin.dynamicOrchestration') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/tiered-blackboard">
          <el-icon><Tickets /></el-icon><span>{{ $t('admin.tieredBlackboard') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/batch-replan">
          <el-icon><Operation /></el-icon><span>{{ $t('admin.batchReplanResult') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/federation-circuit">
          <el-icon><Connection /></el-icon><span>{{ $t('admin.federationCircuitDashboard') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/swarm-monitor">
          <el-icon><Cpu /></el-icon><span>Swarm V20 监控</span>
        </el-menu-item>
        <el-menu-item index="/admin/causal-graph">
          <el-icon><Share /></el-icon><span>{{ $t('admin.causalGraphCanvas') }}</span>
        </el-menu-item>
        <el-menu-item index="/admin/checkpoint-replay">
          <el-icon><Collection /></el-icon><span>{{ $t('admin.checkpointReplayPanel') }}</span>
        </el-menu-item>
        <!-- Phase 31 V3 Console -->
        <el-menu-item index="/admin/v3-console">
          <el-icon><Monitor /></el-icon><span>V3 控制台</span>
        </el-menu-item>
        <el-menu-item index="/admin/plan-diff">
          <el-icon><Document /></el-icon><span>Plan Diff</span>
        </el-menu-item>
        <el-menu-item index="/admin/wave-gantt">
          <el-icon><DataLine /></el-icon><span>Wave Gantt</span>
        </el-menu-item>
        <el-menu-item index="/admin/reflection-insights">
          <el-icon><ChatDotRound /></el-icon><span>反思洞察</span>
        </el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="a-header">
        <span class="a-title">{{ currentTitle }}</span>
        <el-tag type="info" effect="plain" size="small">{{ $t('admin.opsView') }}</el-tag>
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