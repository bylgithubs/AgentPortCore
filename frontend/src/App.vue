<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const adminOpen = ref(true)
const productOpen = ref(true)

const currentDomain = computed(() => route.meta.domain as string || 'product')

const domainColor = (d: string) =>
  d === 'product' ? '#409eff' : '#909399'
</script>

<template>
  <el-container class="app-container">
    <el-aside width="240px" class="sidebar">
      <div class="logo">
        <el-icon size="22" color="#409eff"><Connection /></el-icon>
        <span class="logo-text">AgentMesh</span>
        <span class="logo-sub">Product First</span>
      </div>

      <el-menu
        :default-active="route.path"
        router
        class="menu"
        background-color="#ffffff"
        text-color="#303133"
        active-text-color="#409eff"
      >
        <el-sub-menu index="product-group">
          <template #title>
            <el-icon><Goods /></el-icon>
            <span>产品体验</span>
          </template>
          <el-menu-item index="/">
            <el-icon><ChatDotRound /></el-icon>
            <template #title>Product A · AI 对话</template>
          </el-menu-item>
          <el-menu-item index="/product-b">
            <el-icon><MagicStick /></el-icon>
            <template #title>Product B · 占位</template>
          </el-menu-item>
        </el-sub-menu>

        <el-sub-menu index="admin-group">
          <template #title>
            <el-icon><Setting /></el-icon>
            <span>引擎管理</span>
          </template>
          <el-menu-item index="/admin/engine">
            <el-icon><Monitor /></el-icon>
            <template #title>引擎状态</template>
          </el-menu-item>
          <el-menu-item index="/admin/agents">
            <el-icon><Cpu /></el-icon>
            <template #title>Agent 列表</template>
          </el-menu-item>
          <el-menu-item index="/admin/runs">
            <el-icon><Tickets /></el-icon>
            <template #title>Run 监控</template>
          </el-menu-item>
        </el-sub-menu>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="header">
        <div class="header-left">
          <span
            class="domain-tag"
            :style="{ color: domainColor(currentDomain), borderColor: domainColor(currentDomain) }"
          >
            {{ currentDomain === 'product' ? '产品层' : '引擎层' }}
          </span>
          <span class="header-title">{{ route.meta.title || 'AgentMesh' }}</span>
        </div>
        <div class="header-right">
          <el-tag v-if="currentDomain === 'admin'" type="info" effect="plain">
            运维视图
          </el-tag>
          <el-tag v-else type="success" effect="plain">
            用户视图
          </el-tag>
        </div>
      </el-header>
      <el-main class="main-content">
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
.app-container {
  height: 100%;
}

.sidebar {
  background: #ffffff;
  border-right: 1px solid #ebeef5;

  .logo {
    height: 56px;
    display: flex;
    align-items: center;
    gap: 8px;
    border-bottom: 1px solid #ebeef5;
    padding: 0 16px;

    .logo-text {
      font-size: 17px;
      font-weight: 600;
      color: #303133;
    }

    .logo-sub {
      font-size: 11px;
      color: #909399;
      margin-left: auto;
    }
  }

  .menu {
    border-right: none;
  }
}

.header {
  background: #ffffff;
  border-bottom: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  justify-content: space-between;

  .header-left {
    display: flex;
    align-items: center;
    gap: 12px;

    .domain-tag {
      font-size: 11px;
      border: 1px solid;
      padding: 2px 8px;
      border-radius: 4px;
    }

    .header-title {
      font-size: 17px;
      font-weight: 500;
    }
  }
}

.main-content {
  background: var(--agentmesh-bg, #f5f7fa);
  padding: 0;
}

.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.15s ease;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>