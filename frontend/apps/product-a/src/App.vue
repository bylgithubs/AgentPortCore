<script setup lang="ts">
import { computed, ref, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { engineApi } from '@agentportcore/shared-lib'
import { useAppI18n } from '@agentportcore/engine-ui-kit'
import { useAuthStore } from './stores/auth'

const route = useRoute()
const router = useRouter()
const { t } = useAppI18n()
const auth = useAuthStore()

interface Session {
  thread_id: string
  title: string
  message_count?: number
  updated_at?: string
  agent_slug?: string
  is_pinned?: boolean
}

const uid = computed(() => auth.user.value?.uid ?? 'default-user')
const sessions = ref<Session[]>([])
const loadingSessions = ref(false)

const currentTitle = computed(() => route.query.thread as string || '')
const isPublicPage = computed(() => route.meta.public === true)

async function loadSessions() {
  loadingSessions.value = true
  try {
    const data = await engineApi.listThreads(uid.value, 50)
    sessions.value = (data?.threads || []).sort((a: any, b: any) => {
      if (!!a.is_pinned !== !!b.is_pinned) return a.is_pinned ? -1 : 1
      return new Date(b.updated_at || 0).getTime() - new Date(a.updated_at || 0).getTime()
    })
  } catch {
    sessions.value = []
  } finally {
    loadingSessions.value = false
  }
}

function newSession() {
  const id = `thread-product-a-${Date.now()}`
  router.push({ name: 'Chat', query: { thread: id, _new: '1' } })
}

function handleCommand(cmd: string) {
  if (cmd === 'logout') {
    auth.logout()
    router.replace('/login')
  }
}

async function onSessionCommand(cmd: string, s: Session) {
  if (cmd === 'pin') {
    try {
      await engineApi.pinThread(s.thread_id, !s.is_pinned, uid.value)
      await loadSessions()
    } catch {
      ElMessage.error('操作失败，请重试')
    }
  } else if (cmd === 'rename') {
    let value = ''
    try {
      const res = await ElMessageBox.prompt('请输入新的会话名称', '重命名会话', {
        confirmButtonText: '确定',
        cancelButtonText: '取消',
        inputValue: displayTitle(s),
        inputPattern: /\S+/,
        inputErrorMessage: '名称不能为空',
      })
      value = (res.value || '').trim()
    } catch {
      return
    }
    try {
      await engineApi.renameThread(s.thread_id, value, uid.value)
      await loadSessions()
    } catch {
      ElMessage.error('重命名失败，请重试')
    }
  } else if (cmd === 'delete') {
    try {
      await ElMessageBox.confirm('确定删除该会话？删除后不可恢复。', '删除会话', {
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        type: 'warning',
      })
    } catch {
      return
    }
    try {
      await engineApi.deleteThread(s.thread_id, uid.value)
      if (route.query.thread === s.thread_id) {
        newSession()
      }
      await loadSessions()
    } catch {
      ElMessage.error('删除失败，请重试')
    }
  }
}

function displayTitle(s: Session): string {
  if (s.title && s.title.startsWith('Thread-') === false) return s.title
  const preview = (s as any)._preview || ''
  if (preview) return preview.length > 20 ? preview.slice(0, 20) + '…' : preview
  return s.thread_id.replace('thread-product-a-', t('productA.session') + '-').slice(0, 24)
}

async function enrichSessionTitles() {
  for (const s of sessions.value.slice(0, 10)) {
    if (s.title && !s.title.startsWith('Thread-')) continue
    try {
      const msgs = await engineApi.listThreadMessages(s.thread_id, uid.value)
      const first = (msgs?.messages || []).find((m: any) => m.role === 'user')
      if (first) {
        ;(s as any)._preview = (first.content || '').replace(/\n/g, ' ').slice(0, 30)
      }
    } catch {
      /* ignore */
    }
  }
}

onMounted(async () => {
  if (isPublicPage.value || !auth.isLoggedIn.value) return
  await loadSessions()
  await enrichSessionTitles()
})
watch(
  () => [route.query.thread, isPublicPage.value, auth.isLoggedIn.value],
  async () => {
    if (isPublicPage.value || !auth.isLoggedIn.value) return
    await loadSessions()
    await enrichSessionTitles()
  },
)
</script>

<template>
  <router-view v-if="isPublicPage" v-slot="{ Component }">
    <transition name="fade" mode="out-in">
      <component :is="Component" />
    </transition>
  </router-view>
  <el-container v-else class="app-shell">
    <el-aside width="240px" class="p-sidebar">
      <div class="brand">
        <div class="brand-logo">A</div>
        <div>
          <div class="brand-name">Product A</div>
          <div class="brand-sub">{{ $t('productA.brandSub') }}</div>
        </div>
      </div>
      <el-button type="primary" plain class="new-btn" @click="newSession">
        <el-icon><Plus /></el-icon> {{ $t('productA.newSession') }}
      </el-button>
      <div class="session-list">
        <div class="section-title">{{ $t('productA.recentSessions') }}</div>
        <div v-if="loadingSessions" class="session-loading">{{ $t('productA.loading') }}</div>
        <div v-else-if="sessions.length === 0" class="session-empty">{{ $t('productA.noHistory') }}</div>
        <div
          v-for="s in sessions"
          :key="s.thread_id"
          class="session-item"
          :class="{ active: route.query.thread === s.thread_id, pinned: s.is_pinned }"
          @click="router.push({ name: 'Chat', query: { thread: s.thread_id } })"
        >
          <el-icon class="session-pin-icon" v-if="s.is_pinned"><Top /></el-icon>
          <el-icon v-else><ChatDotRound /></el-icon>
          <span class="session-title">{{ displayTitle(s) }}</span>
          <span v-if="s.message_count" class="session-count">{{ s.message_count }}</span>
          <el-dropdown trigger="click" @command="(cmd: string) => onSessionCommand(cmd, s)">
            <el-icon class="session-more" @click.stop><MoreFilled /></el-icon>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="pin">
                  <el-icon><Top /></el-icon>{{ s.is_pinned ? '取消置顶' : '置顶' }}
                </el-dropdown-item>
                <el-dropdown-item command="rename">
                  <el-icon><Edit /></el-icon>重命名
                </el-dropdown-item>
                <el-dropdown-item command="delete" divided>
                  <el-icon><Delete /></el-icon>删除
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
    </el-aside>
    <el-container>
      <el-header class="p-header">
        <span class="p-title">
          <template v-if="route.query.thread">{{ $t('productA.session') }}</template>
          <template v-else>Product A</template>
        </span>
        <el-dropdown class="user-menu" @command="handleCommand">
          <span class="user-info">
            <el-icon><UserFilled /></el-icon>
            <span class="user-name">{{ auth.user.value?.username }}</span>
            <el-icon><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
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
  overflow: hidden;
}
.p-sidebar {
  background: #fafbfc;
  border-right: 1px solid #ebeef5;
  display: flex;
  flex-direction: column;
  padding: 16px 12px;
  gap: 12px;
  overflow: hidden;
  height: 100%;

  .brand {
    display: flex; align-items: center; gap: 10px; padding: 0 4px; flex-shrink: 0;
    .brand-logo {
      width: 36px; height: 36px; border-radius: 8px;
      background: linear-gradient(135deg, #409eff, #66b1ff);
      color: #fff; display: flex; align-items: center; justify-content: center;
      font-weight: 700; font-size: 16px;
    }
    .brand-name { font-weight: 600; font-size: 15px; }
    .brand-sub { font-size: 11px; color: #909399; }
  }
  .new-btn { width: 100%; flex-shrink: 0; }
  .session-list {
    margin-top: 4px;
    flex: 1;
    overflow-y: auto;
    overflow-x: hidden;
    min-height: 0;
    .section-title { font-size: 11px; color: #c0c4cc; padding: 4px 8px; text-transform: uppercase; letter-spacing: 1px; }
  }
  .session-item {
    display: flex; align-items: center; gap: 8px; padding: 8px 12px;
    border-radius: 6px; cursor: pointer; font-size: 13px; color: #606266;
    margin-bottom: 2px;
    &:hover { background: #ecf5ff; }
    &.active { background: #ecf5ff; color: #409eff; font-weight: 500; }
    &.pinned { font-weight: 500; }
    .session-pin-icon { color: #e6a23c; }
    .session-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .session-count { font-size: 10px; color: #c0c4cc; }
    .session-more {
      opacity: 0; transition: opacity 0.15s; color: #909399; margin-left: auto;
      &:hover { color: #409eff; }
    }
    &:hover .session-more, &.active .session-more { opacity: 1; }
  }
  .session-loading, .session-empty {
    font-size: 12px; color: #c0c4cc; padding: 8px 12px; text-align: center;
  }
}
:deep(.el-container) {
  height: 100%;
  overflow: hidden;
}
.p-header {
  background: #fff; border-bottom: 1px solid #ebeef5;
  display: flex; align-items: center; justify-content: space-between; flex-shrink: 0 !important; height: 56px !important;
  .p-title { font-size: 15px; font-weight: 500; }
  .user-menu {
    cursor: pointer;
    .user-info {
      display: flex; align-items: center; gap: 6px; font-size: 13px; color: #606266;
      .user-name { max-width: 120px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    }
  }
}
.p-main {
  padding: 0; background: #f5f7fa; overflow: hidden !important;
  flex: 1; height: 0;
}
.fade-enter-active, .fade-leave-active { transition: opacity 0.15s ease; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
</style>