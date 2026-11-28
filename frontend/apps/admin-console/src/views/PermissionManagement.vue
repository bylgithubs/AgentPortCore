<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  extractErrorMessage,
  iamApi,
  type GrantRequest,
  type PermissionRecord,
  type UserAccessRecord,
} from '@agentportcore/shared-lib'
import { usePermissionStore } from '../stores/permission'

const permissionStore = usePermissionStore()
onMounted(() => {
  permissionStore.load()
})

const activeTab = ref('matrix')

const rebacResourceTypes = computed(() =>
  (permissionStore.meta?.resource_types ?? []).filter((r) => r.managed_by === 'rebac'),
)

// ── Tab 2: 资源授权管理 ────────────────────────────────────
const grantResourceType = ref('kb')
const grantResourceId = ref('')
const permissionList = ref<PermissionRecord[]>([])
const listLoading = ref(false)

async function loadPermissions() {
  if (!grantResourceType.value || !grantResourceId.value.trim()) {
    ElMessage.warning('请填写资源类型和资源 ID')
    return
  }
  listLoading.value = true
  try {
    const resp = await iamApi.listPermissions(grantResourceType.value, grantResourceId.value.trim())
    permissionList.value = resp.items
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    listLoading.value = false
  }
}

const grantForm = ref<GrantRequest>({
  resource_type: 'kb',
  resource_id: '',
  subject_type: 'user',
  subject_id: '',
  role: 'viewer',
})
const grantLoading = ref(false)

async function doGrant() {
  const f = grantForm.value
  const resourceId = (grantResourceId.value || f.resource_id).trim()
  if (!resourceId || !f.subject_id.trim()) {
    ElMessage.warning('请填写资源 ID 和被授权主体 ID')
    return
  }
  grantLoading.value = true
  try {
    await iamApi.grant({
      resource_type: grantResourceType.value,
      resource_id: resourceId,
      subject_type: f.subject_type,
      subject_id: f.subject_id.trim(),
      role: f.role,
    })
    ElMessage.success('授权成功')
    grantForm.value.subject_id = ''
    await loadPermissions()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    grantLoading.value = false
  }
}

async function doRevoke(rec: PermissionRecord) {
  try {
    await ElMessageBox.confirm(
      `确认撤权主体 ${rec.subject_type}:${rec.subject_id} 对资源 ${rec.resource_id} 的 ${rec.role} 权限？`,
      '撤权确认',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await iamApi.revoke({
      resource_type: rec.resource_type,
      resource_id: rec.resource_id,
      subject_type: rec.subject_type,
      subject_id: rec.subject_id,
    })
    ElMessage.success('撤权成功')
    await loadPermissions()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

// ── Tab 3: 用户权限查询 ────────────────────────────────────
const queryUid = ref('')
const queryResourceType = ref('kb')
const accessList = ref<UserAccessRecord[]>([])
const accessLoading = ref(false)

async function loadAccess() {
  if (!queryUid.value.trim()) {
    ElMessage.warning('请填写用户 UID')
    return
  }
  accessLoading.value = true
  try {
    accessList.value = await iamApi.userAccess(queryUid.value.trim(), queryResourceType.value)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    accessLoading.value = false
  }
}

const checkResourceId = ref('')
const checkAction = ref('read')
const checkResult = ref<{ allow: boolean; reason: string } | null>(null)
const checkLoading = ref(false)

async function doCheck() {
  if (!queryUid.value.trim() || !checkResourceId.value.trim()) {
    ElMessage.warning('请填写用户 UID 和资源 ID')
    return
  }
  checkLoading.value = true
  try {
    const r = await iamApi.check({
      resource_type: queryResourceType.value,
      resource_id: checkResourceId.value.trim(),
      action: checkAction.value,
      uid: queryUid.value.trim(),
    })
    checkResult.value = { allow: r.allow, reason: r.reason }
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    checkLoading.value = false
  }
}
</script>

<template>
  <div class="perm-page">
    <el-tabs v-model="activeTab" class="perm-tabs">
      <!-- Tab 1: 角色与权限矩阵 -->
      <el-tab-pane label="角色与权限矩阵" name="matrix">
        <el-row :gutter="16">
          <el-col :span="12">
            <el-card shadow="never" class="perm-card">
              <template #header>系统角色 (RBAC)</template>
              <el-table :data="permissionStore.meta?.system_roles ?? []" size="small" border>
                <el-table-column prop="name" label="角色名" width="140" />
                <el-table-column prop="label" label="名称" />
                <el-table-column prop="rank" label="层级" width="80" />
              </el-table>
            </el-card>
          </el-col>
          <el-col :span="12">
            <el-card shadow="never" class="perm-card">
              <template #header>资源角色 (ReBAC)</template>
              <el-table :data="permissionStore.meta?.product_roles ?? []" size="small" border>
                <el-table-column prop="name" label="角色名" width="140" />
                <el-table-column prop="label" label="名称" />
                <el-table-column prop="rank" label="层级" width="80" />
              </el-table>
            </el-card>
          </el-col>
        </el-row>

        <el-card shadow="never" class="perm-card">
          <template #header>系统动作权限矩阵 (RBAC)</template>
          <el-table :data="permissionStore.meta?.system_actions ?? []" size="small" border>
            <el-table-column prop="action" label="系统动作" width="180" />
            <el-table-column prop="description" label="说明" />
            <el-table-column label="授权角色">
              <template #default="{ row }">
                <el-tag v-for="r in row.roles" :key="r" size="small" type="success" effect="plain" class="role-tag">
                  {{ r }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-row :gutter="16">
          <el-col :span="14">
            <el-card shadow="never" class="perm-card">
              <template #header>可授权资源类型</template>
              <el-table :data="permissionStore.meta?.resource_types ?? []" size="small" border>
                <el-table-column prop="type" label="类型" width="150" />
                <el-table-column prop="label" label="名称" />
                <el-table-column label="管理方式" width="100">
                  <template #default="{ row }">
                    <el-tag :type="row.managed_by === 'rbac' ? 'warning' : 'primary'" size="small">
                      {{ row.managed_by === 'rbac' ? 'RBAC' : 'ReBAC' }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="roles" label="可用角色">
                  <template #default="{ row }">
                    <span class="muted">{{ (row.roles ?? []).join(', ') }}</span>
                  </template>
                </el-table-column>
              </el-table>
            </el-card>
          </el-col>
          <el-col :span="10">
            <el-card shadow="never" class="perm-card">
              <template #header>资源角色 → 动作 (ABAC)</template>
              <el-descriptions :column="1" border size="small">
                <el-descriptions-item
                  v-for="(perms, role) in permissionStore.meta?.resource_role_permissions ?? {}"
                  :key="role"
                  :label="role"
                >
                  <el-tag v-for="p in perms" :key="p" size="small" effect="plain" class="role-tag">{{ p }}</el-tag>
                </el-descriptions-item>
              </el-descriptions>
            </el-card>
          </el-col>
        </el-row>
      </el-tab-pane>

      <!-- Tab 2: 资源授权管理 -->
      <el-tab-pane label="资源授权管理" name="grant">
        <el-card shadow="never" class="perm-card">
          <template #header>
            <span>查询 / 管理资源授权</span>
          </template>
          <el-form :inline="true" class="query-form">
            <el-form-item label="资源类型">
              <el-select v-model="grantResourceType" placeholder="选择资源类型" style="width: 180px">
                <el-option
                  v-for="r in rebacResourceTypes"
                  :key="r.type"
                  :label="`${r.label} (${r.type})`"
                  :value="r.type"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="资源 ID">
              <el-input v-model="grantResourceId" placeholder="资源 ID" style="width: 220px" clearable />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="listLoading" @click="loadPermissions">查询授权</el-button>
            </el-form-item>
          </el-form>

          <el-table :data="permissionList" v-loading="listLoading" size="small" border class="perm-table">
            <el-table-column prop="subject_type" label="主体类型" width="120" />
            <el-table-column prop="subject_id" label="主体 ID" min-width="180" />
            <el-table-column prop="role" label="角色" width="120">
              <template #default="{ row }">
                <el-tag :type="row.role === 'owner' ? 'danger' : row.role === 'member' ? 'warning' : 'info'" size="small">
                  {{ row.role }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" min-width="160" />
            <el-table-column label="操作" width="100" v-if="permissionStore.canManage()">
              <template #default="{ row }">
                <el-button type="danger" link size="small" @click="doRevoke(row)">撤权</el-button>
              </template>
            </el-table-column>
            <template #empty>暂无授权记录</template>
          </el-table>
        </el-card>

        <el-card v-if="permissionStore.canManage()" shadow="never" class="perm-card">
          <template #header>新增授权</template>
          <el-form :model="grantForm" :inline="true" class="query-form">
            <el-form-item label="主体类型">
              <el-select v-model="grantForm.subject_type" style="width: 140px">
                <el-option v-for="s in permissionStore.meta?.subject_types ?? ['user', 'group', 'tenant', 'agent']" :key="s" :label="s" :value="s" />
              </el-select>
            </el-form-item>
            <el-form-item label="主体 ID">
              <el-input v-model="grantForm.subject_id" placeholder="用户 UID / 组 ID" style="width: 220px" clearable />
            </el-form-item>
            <el-form-item label="角色">
              <el-select v-model="grantForm.role" style="width: 140px">
                <el-option v-for="r in permissionStore.meta?.product_roles ?? []" :key="r.name" :label="`${r.label} (${r.name})`" :value="r.name" />
              </el-select>
            </el-form-item>
            <el-form-item label="资源 ID">
              <el-input v-model="grantForm.resource_id" placeholder="留空则使用上方查询的资源 ID" style="width: 220px" clearable />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="grantLoading" @click="doGrant">授权</el-button>
            </el-form-item>
          </el-form>
        </el-card>
        <el-alert v-else type="info" :closable="false" show-icon title="无授权管理权限 (system:manage)" class="perm-alert" />
      </el-tab-pane>

      <!-- Tab 3: 用户权限查询 -->
      <el-tab-pane label="用户权限查询" name="user">
        <el-card shadow="never" class="perm-card">
          <template #header>用户资源访问记录</template>
          <el-form :inline="true" class="query-form">
            <el-form-item label="用户 UID">
              <el-input v-model="queryUid" placeholder="用户 UID" style="width: 220px" clearable />
            </el-form-item>
            <el-form-item label="资源类型">
              <el-select v-model="queryResourceType" style="width: 180px">
                <el-option v-for="r in rebacResourceTypes" :key="r.type" :label="`${r.label} (${r.type})`" :value="r.type" />
              </el-select>
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="accessLoading" @click="loadAccess">查询</el-button>
            </el-form-item>
          </el-form>
          <el-table :data="accessList" v-loading="accessLoading" size="small" border class="perm-table">
            <el-table-column prop="resource_type" label="资源类型" width="150" />
            <el-table-column prop="resource_id" label="资源 ID" min-width="200" />
            <el-table-column prop="role" label="角色" width="120">
              <template #default="{ row }">
                <el-tag :type="row.role === 'owner' ? 'danger' : row.role === 'member' ? 'warning' : 'info'" size="small">{{ row.role }}</el-tag>
              </template>
            </el-table-column>
            <template #empty>暂无访问记录</template>
          </el-table>
        </el-card>

        <el-card shadow="never" class="perm-card">
          <template #header>权限校验 (Check)</template>
          <el-form :inline="true" class="query-form">
            <el-form-item label="资源 ID">
              <el-input v-model="checkResourceId" placeholder="资源 ID" style="width: 220px" clearable />
            </el-form-item>
            <el-form-item label="动作">
              <el-select v-model="checkAction" style="width: 140px">
                <el-option label="read" value="read" />
                <el-option label="write" value="write" />
                <el-option label="delete" value="delete" />
                <el-option label="share" value="share" />
                <el-option label="manage" value="manage" />
              </el-select>
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="checkLoading" @click="doCheck">校验</el-button>
            </el-form-item>
          </el-form>
          <div v-if="checkResult !== null" class="check-result">
            <el-tag :type="checkResult.allow ? 'success' : 'danger'" size="large">
              {{ checkResult.allow ? '允许 (allow)' : '拒绝 (deny)' }}
            </el-tag>
            <span v-if="checkResult.reason" class="muted check-reason">reason: {{ checkResult.reason }}</span>
          </div>
        </el-card>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style lang="scss" scoped>
.perm-page {
  height: 100%;
  overflow: auto;
  padding: 16px;
  box-sizing: border-box;
}
.perm-tabs {
  background: #fff;
  padding: 8px 16px;
  border-radius: 4px;
}
.perm-card {
  margin-bottom: 16px;
}
.query-form {
  margin-bottom: 8px;
}
.perm-table {
  margin-top: 8px;
}
.role-tag {
  margin-right: 6px;
  margin-bottom: 4px;
}
.muted {
  color: #909399;
  font-size: 12px;
}
.check-result {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 4px;
}
.check-reason {
  font-family: monospace;
}
.perm-alert {
  margin-bottom: 16px;
}
</style>