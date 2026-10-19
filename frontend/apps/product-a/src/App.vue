<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const sessions = ref<{ id: string; title: string; updatedAt: string }[]>([
  { id: 'demo-1', title: '欢迎会话', updatedAt: new Date().toISOString() },
])

const currentTitle = computed(() => route.meta.title || 'Product A')

function newSession() {
  const id = `thread-product-a-${Date.now()}`
  sessions.value.unshift({ id, title: '新会话', updatedAt: new Date().toISOString() })
  router.push({ name: 'Chat', query: { thread: id } })
}
</script>

<template>
  <el-container class="app-shell">
    <el-aside width="220px" class="p-sidebar">
      <div class="brand">
        <div class="brand-logo">A</div>
        <div>
          <div class="brand-name">Product A</div>
          <div class="brand-sub">AI 助手</div>
        </div>
      </div>
      <el-button type="primary" plain class="new-btn" @click="newSession">
        <el-icon><Plus /></el-icon> 新会话
      </el-button>
      <div class="session-list">
        <div class="section-title">最近会话</div>
        <div
          v-for="s in sessions"
          :key="s.id"
          class="session-item"
          :class="{ active: route.query.thread === s.id }"
          @click="router.push({ name: 'Chat', query: { thread: s.id } })"
        >
          <el-icon><ChatDotRound /></el-icon>
          <span>{{ s.title }}</span>
        </div>
      </div>
    </el-aside>
    <el-container>
      <el-header class="p-header">
        <span class="p-title">{{ currentTitle }}</span>
      </el-header>
      <el-main class="p-main">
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
.app-shell {
  height: 100%;
}
.p-sidebar {
  background: #fafbfc;
  border-right: 1px solid #ebeef5;
  display: flex;
  flex-direction: column;
  padding: 16px 12px;
  gap: 12px;

  .brand {
    display: flex; align-items: center; gap: 10px; padding: 0 4px;
    .brand-logo {
      width: 36px; height: 36px; border-radius: 8px;
      background: linear-gradient(135deg, #409eff, #66b1ff);
      color: #fff; display: flex; align-items: center; justify-content: center;
      font-weight: 700; font-size: 16px;
    }
    .brand-name { font-weight: 600; font-size: 15px; }
    .brand-sub { font-size: 11px; color: #909399; }
  }
  .new-btn { width: 100%; }
  .session-list {
    margin-top: 8px;
    .section-title { font-size: 11px; color: #c0c4cc; padding: 4px 8px; text-transform: uppercase; letter-spacing: 1px; }
  }
  .session-item {
    display: flex; align-items: center; gap: 8px; padding: 8px 12px;
    border-radius: 6px; cursor: pointer; font-size: 13px; color: #606266;
    &:hover { background: #ecf5ff; }
    &.active { background: #ecf5ff; color: #409eff; font-weight: 500; }
  }
}
.p-header {
  background: #fff; border-bottom: 1px solid #ebeef5;
  display: flex; align-items: center;
  .p-title { font-size: 15px; font-weight: 500; }
}
.p-main {
  padding: 0; background: #f5f7fa; overflow: hidden;
}
.fade-enter-active, .fade-leave-active { transition: opacity 0.15s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
</style>