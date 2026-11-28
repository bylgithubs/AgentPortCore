<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { adminApi, extractErrorMessage, type AuthUser } from '@agentportcore/shared-lib'
import { useAuthStore } from '../stores/auth'
import { usePermissionStore } from '../stores/permission'

const authStore = useAuthStore()
const permissionStore = usePermissionStore()

onMounted(() => {
  permissionStore.load()
  tenantFilter.value = authStore.tenantId
  loadUsers()
})

const tenantFilter = ref('global')
const users = ref<AuthUser[]>([])
const loading = ref(false)
const keyword = ref('')

const roleOptions = computed(() => permissionStore.meta?.system_roles ?? [])

const filteredUsers = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return users.value
  return users.value.filter(
    (u) =>
      u.username.toLowerCase().includes(kw) ||
      u.uid.toLowerCase().includes(kw) ||
      (u.email ?? '').toLowerCase().includes(kw),
  )
})

const canView = computed(() => permissionStore.canSystemAction('user:view'))
const canManage = computed(() => permissionStore.canSystemAction('user:manage'))

async function loadUsers() {
  loading.value = true
  try {
    users.value = await adminApi.listUsers({ tenant_id: tenantFilter.value || 'global', limit: 200 })
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    loading.value = false
  }
}

async function handleRoleUpdate(row: AuthUser, newRole: string) {
  if (newRole === row.role || !canManage.value) return
  try {
    await ElMessageBox.confirm(
      `确认将用户「${row.username}」的系统角色由「${row.role}」变更为「${newRole}」？变更后该用户已签发的令牌将被吊销。`,
      '角色变更确认',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    const updated = await adminApi.updateUserRole(row.uid, newRole)
    row.role = updated.role
    ElMessage.success('角色已更新')
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

async function toggleActive(row: AuthUser, next: boolean) {
  if (!canManage.value) return
  const action = next ? '启用' : '禁用'
  try {
    await ElMessageBox.confirm(`确认${action}用户「${row.username}」？`, `${action}用户`, { type: 'warning' })
  } catch {
    return
  }
  try {
    const updated = await adminApi.setUserActive(row.uid, next)
    row.is_active = updated.is_active
    ElMessage.success(`${action}成功`)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

async function removeUser(row: AuthUser) {
  if (!canManage.value) return
  try {
    await ElMessageBox.confirm(
      `确认删除用户「${row.username}」(${row.uid})？此操作不可撤销。`,
      '删除用户',
      { type: 'error' },
    )
  } catch {
    return
  }
  try {
    await adminApi.deleteUser(row.uid)
    users.value = users.value.filter((u) => u.uid !== row.uid)
    ElMessage.success('用户已删除')
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

function roleTagType(role: string): '' | 'success' | 'warning' | 'info' | 'danger' {
  if (role === 'super_admin' || role === 'admin') return 'danger'
  if (role === 'ops' || role === 'support') return 'warning'
  if (role === 'member') return 'success'
  return 'info'
}
</script>

<template>
  <div class="user-page">
    <el-card shadow="never" class="user-card">
      <template #header>
        <div class="card-header">
          <span>RBAC 用户与角色管理</span>
          <span class="muted">数据源: /v1/admin/users (按 tenant_id 作用域)</span>
        </div>
      </template>

      <el-form :inline="true" class="query-form">
        <el-form-item label="租户 ID">
          <el-input v-model="tenantFilter" placeholder="tenant_id" style="width: 180px" clearable />
        </el-form-item>
        <el-form-item label="关键字">
          <el-input v-model="keyword" placeholder="用户名 / UID / 邮箱" style="width: 220px" clearable />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="loadUsers">刷新</el-button>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="!canManage"
        type="info"
        :closable="false"
        show-icon
        title="无用户管理权限 (user:manage)，仅可查看"
        class="user-alert"
      />

      <el-table :data="filteredUsers" v-loading="loading" size="small" border class="user-table">
        <el-table-column prop="username" label="用户名" width="160" />
        <el-table-column prop="uid" label="UID" min-width="220" />
        <el-table-column prop="email" label="邮箱" min-width="200">
          <template #default="{ row }">
            <span class="muted">{{ row.email || '-' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="系统角色 (RBAC)" width="220">
          <template #default="{ row }">
            <el-select
              :model-value="row.role"
              :disabled="!canManage"
              size="small"
              style="width: 160px"
              @update:model-value="(v: string) => handleRoleUpdate(row, v)"
            >
              <el-option
                v-for="r in roleOptions"
                :key="r.name"
                :label="`${r.label} (${r.name})`"
                :value="r.name"
              />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-switch
              :model-value="row.is_active"
              :disabled="!canManage"
              active-text="启用"
              inactive-text="禁用"
              inline-prompt
              @update:model-value="(v: boolean) => toggleActive(row, v)"
            />
          </template>
        </el-table-column>
        <el-table-column prop="app_id" label="应用" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.app_id" size="small" effect="plain">{{ row.app_id }}</el-tag>
            <span v-else class="muted">-</span>
          </template>
        </el-table-column>
        <el-table-column prop="last_login_at" label="最近登录" min-width="170">
          <template #default="{ row }">
            <span class="muted">{{ row.last_login_at ? row.last_login_at.replace('T', ' ').slice(0, 19) : '从未' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90" v-if="canManage" fixed="right">
          <template #default="{ row }">
            <el-button type="danger" link size="small" @click="removeUser(row)">删除</el-button>
          </template>
        </el-table-column>
        <template #empty>
          <span class="muted">暂无用户 (当前租户: {{ tenantFilter }})</span>
        </template>
      </el-table>

      <div class="role-legend">
        <span class="muted">角色层级:</span>
        <el-tag
          v-for="r in roleOptions"
          :key="r.name"
          :type="roleTagType(r.name)"
          size="small"
          effect="plain"
          class="role-tag"
        >
          {{ r.label }} ({{ r.name }}) · rank {{ r.rank }}
        </el-tag>
      </div>
    </el-card>
  </div>
</template>

<style lang="scss" scoped>
.user-page {
  height: 100%;
  overflow: auto;
  padding: 16px;
  box-sizing: border-box;
}
.user-card {
  background: #fff;
  border-radius: 4px;
}
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.query-form {
  margin-bottom: 8px;
}
.user-table {
  margin-top: 8px;
}
.user-alert {
  margin-bottom: 12px;
}
.role-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px dashed #ebeef5;
}
.role-tag {
  margin-right: 4px;
}
.muted {
  color: #909399;
  font-size: 12px;
}
</style>