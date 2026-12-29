<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  extractErrorMessage,
  iamApi,
  type AbacMode,
  type AbacPolicyResponse,
  type Classification,
  type GrantRequest,
  type IamGroupMemberRecord,
  type IamGroupMeta,
  type MatrixDim,
  type MatrixSnapshotResponse,
  type PermissionRecord,
  type RiskLevel,
  type RiskProfileRecord,
  type UserAccessRecord,
} from '@agentportcore/shared-lib'
import { useAuthStore } from '../stores/auth'
import { usePermissionStore } from '../stores/permission'

const authStore = useAuthStore()
const permissionStore = usePermissionStore()
onMounted(() => {
  permissionStore.load()
  loadGroups()
})

// ── 用户组 (ReBAC group 主体可选列表) ─────────────────────
const groups = ref<IamGroupMeta[]>([])
const groupLoading = ref(false)
const groupMembers = ref<Record<string, IamGroupMemberRecord[]>>({})

async function loadGroups() {
  groupLoading.value = true
  try {
    groups.value = await iamApi.listGroups(authStore.tenantId)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    groupLoading.value = false
  }
}

async function onGroupExpand(row: IamGroupMeta, expanded: boolean) {
  if (expanded && !groupMembers.value[row.id]) {
    try {
      groupMembers.value[row.id] = await iamApi.listGroupMembers(row.id)
    } catch (e) {
      ElMessage.error(extractErrorMessage(e))
    }
  }
}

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

// ── Tab 4 扩展: 用户组 CRUD ─────────────────────────────────
const canManageUser = computed(() => permissionStore.canManage?.() ?? false)

const groupDialogVisible = ref(false)
const groupDialogMode = ref<'create' | 'edit'>('create')
const groupForm = ref<{ name: string; parent_id: string }>({ name: '', parent_id: '' })
const groupDialogLoading = ref(false)
const editingGroupId = ref('')

function openCreateGroup() {
  groupDialogMode.value = 'create'
  groupForm.value = { name: '', parent_id: '' }
  editingGroupId.value = ''
  groupDialogVisible.value = true
}

function openEditGroup(row: IamGroupMeta) {
  groupDialogMode.value = 'edit'
  editingGroupId.value = row.id
  groupForm.value = { name: row.name, parent_id: row.parent_id ?? '' }
  groupDialogVisible.value = true
}

async function submitGroup() {
  if (!groupForm.value.name.trim()) {
    ElMessage.warning('请填写组名')
    return
  }
  groupDialogLoading.value = true
  try {
    if (groupDialogMode.value === 'create') {
      await iamApi.createGroup({
        name: groupForm.value.name.trim(),
        parent_id: groupForm.value.parent_id || null,
      })
      ElMessage.success('创建成功')
    } else {
      await iamApi.updateGroup(editingGroupId.value, {
        name: groupForm.value.name.trim(),
        parent_id: groupForm.value.parent_id || null,
      })
      ElMessage.success('更新成功')
    }
    groupDialogVisible.value = false
    await loadGroups()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    groupDialogLoading.value = false
  }
}

async function removeGroup(row: IamGroupMeta) {
  try {
    await ElMessageBox.confirm(`确认删除用户组「${row.name}」(${row.id})？成员关系将一并清除。`, '删除确认', {
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await iamApi.deleteGroup(row.id)
    ElMessage.success('已删除')
    delete groupMembers.value[row.id]
    await loadGroups()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

// 成员管理
const memberDialogVisible = ref(false)
const memberDialogGroupId = ref('')
const memberDialogGroupName = ref('')
const memberUidInput = ref('')
const memberDialogLoading = ref(false)

function openAddMember(row: IamGroupMeta) {
  memberDialogGroupId.value = row.id
  memberDialogGroupName.value = row.name
  memberUidInput.value = ''
  memberDialogVisible.value = true
}

async function submitAddMember() {
  if (!memberUidInput.value.trim()) {
    ElMessage.warning('请填写用户 UID')
    return
  }
  memberDialogLoading.value = true
  try {
    await iamApi.addGroupMember(memberDialogGroupId.value, { uid: memberUidInput.value.trim() })
    ElMessage.success('已添加成员')
    memberDialogVisible.value = false
    // 刷新该组成员缓存
    delete groupMembers.value[memberDialogGroupId.value]
    await loadGroups()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    memberDialogLoading.value = false
  }
}

async function removeMember(groupId: string, uid: string) {
  try {
    await iamApi.removeGroupMember(groupId, uid)
    ElMessage.success('已移除成员')
    delete groupMembers.value[groupId]
    await loadGroups()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  }
}

// ── Tab 5: ABAC 动态约束管理 ─────────────────────────────────
const abacPolicy = ref<AbacPolicyResponse | null>(null)
const abacPolicyText = ref('')
const abacPolicyLoading = ref(false)
const abacPolicySaving = ref(false)

const abacMode = ref<AbacMode>('off')
const abacDefaultMode = ref('')
const abacModeLoading = ref(false)
const abacModeOptions: { label: string; value: AbacMode; desc: string }[] = [
  { label: '关闭 (off)', value: 'off', desc: '不执行 ABAC 约束' },
  { label: '仅日志 (log_only)', value: 'log_only', desc: '评估但不拦截, 仅记录审计' },
  { label: '强制 (enforce)', value: 'enforce', desc: '评估并拦截, 写操作 fail-close' },
]

const riskProfiles = ref<RiskProfileRecord[]>([])
const riskProfilesLoading = ref(false)
const riskDialogVisible = ref(false)
const riskForm = ref<{ subject_type: string; subject_id: string; risk_level: RiskLevel; reason: string }>({
  subject_type: 'user',
  subject_id: '',
  risk_level: 'low',
  reason: 'manual_adjust',
})
const riskDialogLoading = ref(false)
const riskLevelOptions: RiskLevel[] = ['low', 'elevated', 'high']

const classificationForm = ref<{
  resource_type: 'kb' | 'project'
  resource_id: string
  classification: Classification
}>({ resource_type: 'kb', resource_id: '', classification: 'internal' })
const classificationSaving = ref(false)
const classificationOptions: Classification[] = ['public', 'internal', 'confidential', 'restricted']

// ── Tab: 矩阵动态配置 (5 张 authz_* 表为唯一真源, 修改后热生效) ──
interface MatrixDimMeta {
  dim: MatrixDim
  label: string
  keyLabel: string
  valueLabel: string
  hint: string
}
const MATRIX_DIMS: MatrixDimMeta[] = [
  { dim: 'system_actions', label: '系统动作 → 允许角色', keyLabel: '系统动作', valueLabel: '允许角色', hint: '全量替换该系统动作允许的角色集合' },
  { dim: 'resource_role_actions', label: '资源类型×角色 → 动作', keyLabel: '资源类型:角色', valueLabel: '允许动作', hint: '全量替换该 (资源类型, 角色) 组合的动作集合' },
  { dim: 'risk_gate', label: '风险等级 → 收紧动作', keyLabel: '风险等级', valueLabel: '收紧动作', hint: '全量替换该风险等级下被收紧的动作集合' },
  { dim: 'classification_allowed_roles', label: '密级 → 允许角色', keyLabel: '密级', valueLabel: '允许角色', hint: '全量替换该密级及以上允许访问的角色集合（白名单）' },
  { dim: 'classification_denied_actions', label: '密级 → 禁止动作', keyLabel: '密级', valueLabel: '禁止动作', hint: '全量替换该密级及以上被禁止的动作集合（黑名单）' },
]
const matrixSnapshots = ref<Record<MatrixDim, MatrixSnapshotResponse | null>>({
  system_actions: null,
  resource_role_actions: null,
  risk_gate: null,
  classification_allowed_roles: null,
  classification_denied_actions: null,
})
const matrixLoading = ref(false)
const matrixActiveDim = ref<MatrixDim>('system_actions')
const matrixReloading = ref(false)

const currentMatrixMeta = computed<MatrixDimMeta>(
  () => MATRIX_DIMS.find((d) => d.dim === matrixActiveDim.value) ?? MATRIX_DIMS[0],
)
const currentMatrixItems = computed(
  () => matrixSnapshots.value[matrixActiveDim.value]?.items ?? [],
)
const currentMatrixSource = computed(
  () => matrixSnapshots.value[matrixActiveDim.value],
)

async function loadMatrixSnapshots() {
  matrixLoading.value = true
  try {
    const res = await Promise.all(MATRIX_DIMS.map((d) => iamApi.getMatrixSnapshot(d.dim)))
    MATRIX_DIMS.forEach((d, i) => {
      matrixSnapshots.value[d.dim] = res[i]
    })
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    matrixLoading.value = false
  }
}

const matrixEditVisible = ref(false)
const matrixEditMode = ref<'create' | 'edit'>('edit')
const matrixEditDim = ref<MatrixDim>('system_actions')
const matrixEditPart1 = ref('')
const matrixEditPart2 = ref('')
const matrixEditValuesText = ref('')
const matrixEditSaving = ref(false)
const matrixDeleteLoading = ref('')

function isCompoundMatrixKey(dim: MatrixDim): boolean {
  return dim === 'resource_role_actions'
}

const matrixEditKeyLabels = computed<[string, string]>(() => {
  if (matrixEditDim.value === 'resource_role_actions') return ['资源类型', '角色']
  return [currentMatrixMeta.value.keyLabel, '']
})

function openMatrixCreate(dim: MatrixDim) {
  matrixEditMode.value = 'create'
  matrixEditDim.value = dim
  matrixEditPart1.value = ''
  matrixEditPart2.value = ''
  matrixEditValuesText.value = ''
  matrixEditVisible.value = true
}

function openMatrixEdit(dim: MatrixDim, key: string, values: string[]) {
  matrixEditMode.value = 'edit'
  matrixEditDim.value = dim
  const [p1, p2] = splitMatrixKey(key)
  matrixEditPart1.value = p1
  matrixEditPart2.value = p2
  matrixEditValuesText.value = values.join(', ')
  matrixEditVisible.value = true
}

function parseMatrixValues(text: string): string[] {
  return text
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function splitMatrixKey(key: string): [string, string] {
  const idx = key.indexOf(':')
  return idx >= 0 ? [key.slice(0, idx), key.slice(idx + 1)] : [key, '']
}

function buildMatrixEditKey(): string {
  return isCompoundMatrixKey(matrixEditDim.value)
    ? `${matrixEditPart1.value.trim()}:${matrixEditPart2.value.trim()}`
    : matrixEditPart1.value.trim()
}

async function saveMatrixEdit() {
  const dim = matrixEditDim.value
  const part1 = matrixEditPart1.value.trim()
  const part2 = matrixEditPart2.value.trim()
  if (!part1 || (isCompoundMatrixKey(dim) && !part2)) {
    ElMessage.warning('请填写完整的键')
    return
  }
  const isCreate = matrixEditMode.value === 'create'
  if (isCreate && currentMatrixItems.value.some((i) => i.key === buildMatrixEditKey())) {
    ElMessage.warning('该键已存在，请改用编辑')
    return
  }
  const values = parseMatrixValues(matrixEditValuesText.value)
  matrixEditSaving.value = true
  try {
    let resp: MatrixSnapshotResponse
    if (dim === 'system_actions') {
      resp = await iamApi.updateMatrixSystemAction(part1, values)
    } else if (dim === 'resource_role_actions') {
      resp = await iamApi.updateMatrixResourceRoleAction(part1, part2, values)
    } else if (dim === 'risk_gate') {
      resp = await iamApi.updateMatrixRiskGate(part1, values)
    } else if (dim === 'classification_allowed_roles') {
      resp = await iamApi.updateMatrixClassificationAllowedRoles(part1, values)
    } else {
      resp = await iamApi.updateMatrixClassificationDeniedActions(part1, values)
    }
    matrixSnapshots.value[dim] = resp
    ElMessage.success(isCreate ? '已新增并热生效' : '已保存并热生效')
    matrixEditVisible.value = false
    permissionStore.load(true)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    matrixEditSaving.value = false
  }
}

async function deleteMatrixRow(dim: MatrixDim, key: string) {
  try {
    await ElMessageBox.confirm(
      `确定删除矩阵行「${key}」吗？删除后该键视为无授权/无约束，立即热生效。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  matrixDeleteLoading.value = key
  try {
    let resp: MatrixSnapshotResponse
    if (dim === 'system_actions') {
      resp = await iamApi.deleteMatrixSystemAction(key)
    } else if (dim === 'resource_role_actions') {
      const [rt, role] = splitMatrixKey(key)
      resp = await iamApi.deleteMatrixResourceRoleAction(rt, role)
    } else if (dim === 'risk_gate') {
      resp = await iamApi.deleteMatrixRiskGate(key)
    } else if (dim === 'classification_allowed_roles') {
      resp = await iamApi.deleteMatrixClassificationAllowedRoles(key)
    } else {
      resp = await iamApi.deleteMatrixClassificationDeniedActions(key)
    }
    matrixSnapshots.value[dim] = resp
    ElMessage.success('已删除并热生效')
    permissionStore.load(true)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    matrixDeleteLoading.value = ''
  }
}

async function reloadMatrixCache() {
  matrixReloading.value = true
  try {
    const r = await iamApi.reloadMatrix()
    ElMessage.success(`已重载矩阵缓存 (loaded=${r.loaded})`)
    await loadMatrixSnapshots()
    permissionStore.load(true)
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    matrixReloading.value = false
  }
}

watch(activeTab, (v) => {
  if (v === 'abac') {
    loadAbacAll()
  }
  if (v === 'matrix-config') {
    loadMatrixSnapshots()
  }
})

async function loadAbacAll() {
  await Promise.all([loadAbacPolicy(), loadAbacMode(), loadRiskProfiles()])
}

async function loadAbacPolicy() {
  abacPolicyLoading.value = true
  try {
    const p = await iamApi.getAbacPolicy()
    abacPolicy.value = p
    abacPolicyText.value = p.raw
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    abacPolicyLoading.value = false
  }
}

async function saveAbacPolicy() {
  if (!abacPolicyText.value.trim()) {
    ElMessage.warning('策略内容不能为空')
    return
  }
  abacPolicySaving.value = true
  try {
    await iamApi.updateAbacPolicy(abacPolicyText.value)
    ElMessage.success('策略已推送 OPA, 热生效')
    await loadAbacPolicy()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    abacPolicySaving.value = false
  }
}

async function reloadBuiltinPolicy() {
  try {
    await ElMessageBox.confirm('将用引擎内置默认 rego 策略覆盖 OPA 当前策略, 确认？', '恢复默认策略', {
      type: 'warning',
    })
  } catch {
    return
  }
  abacPolicySaving.value = true
  try {
    const p = await iamApi.reloadAbacPolicy()
    abacPolicy.value = p
    abacPolicyText.value = p.raw
    ElMessage.success('已恢复内置策略')
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    abacPolicySaving.value = false
  }
}

async function loadAbacMode() {
  abacModeLoading.value = true
  try {
    const r = await iamApi.getAbacMode()
    abacMode.value = r.mode
    abacDefaultMode.value = r.default_mode
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    abacModeLoading.value = false
  }
}

async function changeAbacMode() {
  try {
    const r = await iamApi.setAbacMode(abacMode.value)
    ElMessage.success(`ABAC 模式已切换为 ${r.mode}`)
    abacDefaultMode.value = r.default_mode
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
    await loadAbacMode()
  }
}

async function loadRiskProfiles() {
  riskProfilesLoading.value = true
  try {
    riskProfiles.value = await iamApi.listRiskProfiles()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    riskProfilesLoading.value = false
  }
}

function openRiskDialog(rec?: RiskProfileRecord) {
  if (rec) {
    riskForm.value = {
      subject_type: rec.subject_type,
      subject_id: rec.subject_id,
      risk_level: (rec.risk_level as RiskLevel) || 'low',
      reason: rec.reason || 'manual_adjust',
    }
  } else {
    riskForm.value = { subject_type: 'user', subject_id: '', risk_level: 'low', reason: 'manual_adjust' }
  }
  riskDialogVisible.value = true
}

async function submitRiskProfile() {
  if (!riskForm.value.subject_id.trim()) {
    ElMessage.warning('请填写主体 ID')
    return
  }
  riskDialogLoading.value = true
  try {
    await iamApi.upsertRiskProfile(riskForm.value.subject_type, riskForm.value.subject_id.trim(), {
      risk_level: riskForm.value.risk_level,
      reason: riskForm.value.reason || 'manual_adjust',
    })
    ElMessage.success('风险画像已更新')
    riskDialogVisible.value = false
    await loadRiskProfiles()
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    riskDialogLoading.value = false
  }
}

async function saveClassification() {
  if (!classificationForm.value.resource_id.trim()) {
    ElMessage.warning('请填写资源 ID')
    return
  }
  classificationSaving.value = true
  try {
    await iamApi.setResourceClassification({
      resource_type: classificationForm.value.resource_type,
      resource_id: classificationForm.value.resource_id.trim(),
      classification: classificationForm.value.classification,
    })
    ElMessage.success('资源密级已更新')
  } catch (e) {
    ElMessage.error(extractErrorMessage(e))
  } finally {
    classificationSaving.value = false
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

      <!-- Tab: 矩阵动态配置 -->
      <el-tab-pane label="矩阵动态配置" name="matrix-config">
        <el-card shadow="never" class="perm-card">
          <template #header>
            <div class="card-header">
              <span>权限矩阵动态化配置（5 张 <code>authz_*</code> 表为唯一真源，修改后热生效）</span>
              <div>
                <el-tag
                  v-if="currentMatrixSource"
                  :type="currentMatrixSource.loaded ? 'success' : 'warning'"
                  size="small"
                  effect="plain"
                >
                  来源: {{ currentMatrixSource.source }}（{{ currentMatrixSource.loaded ? '表已加载' : '回退代码常量' }}）
                </el-tag>
                <el-button
                  v-if="permissionStore.canManage()"
                  size="small"
                  type="primary"
                  style="margin-left: 8px"
                  @click="openMatrixCreate(matrixActiveDim)"
                >新增</el-button>
                <el-button
                  size="small"
                  :loading="matrixReloading"
                  :disabled="!permissionStore.canManage()"
                  style="margin-left: 8px"
                  @click="reloadMatrixCache"
                >重新加载缓存</el-button>
                <el-button size="small" :loading="matrixLoading" style="margin-left: 8px" @click="loadMatrixSnapshots">刷新</el-button>
              </div>
            </div>
          </template>
          <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px">
            表已加载时以表为全量真源（键缺失视为无授权，不与代码常量取并集）；5 张表全空（迁移未跑）时回退代码常量，避免空表锁死系统。修改经 Redis Pub/Sub 广播，所有实例热生效，最长 600s 兜底刷新。
          </el-alert>
          <el-radio-group v-model="matrixActiveDim" style="margin-bottom: 12px">
            <el-radio-button v-for="d in MATRIX_DIMS" :key="d.dim" :label="d.dim">{{ d.label }}</el-radio-button>
          </el-radio-group>
          <el-table :data="currentMatrixItems" v-loading="matrixLoading" size="small" border>
            <el-table-column :label="currentMatrixMeta.keyLabel" prop="key" min-width="240" />
            <el-table-column :label="currentMatrixMeta.valueLabel">
              <template #default="{ row }">
                <el-tag v-for="v in row.values" :key="v" size="small" effect="plain" class="role-tag">{{ v }}</el-tag>
                <span v-if="!row.values.length" class="muted">（空：该键无授权/无约束）</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="160" v-if="permissionStore.canManage()">
              <template #default="{ row }">
                <el-button size="small" link type="primary" @click="openMatrixEdit(matrixActiveDim, row.key, row.values)">编辑</el-button>
                <el-button size="small" link type="danger" :loading="matrixDeleteLoading === row.key" @click="deleteMatrixRow(matrixActiveDim, row.key)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-dialog v-model="matrixEditVisible" :title="`${matrixEditMode === 'create' ? '新增' : '编辑'} - ${currentMatrixMeta.label}`" width="520px">
          <el-form label-width="110px">
            <el-form-item :label="matrixEditKeyLabels[0]">
              <el-input
                v-model="matrixEditPart1"
                :disabled="matrixEditMode === 'edit'"
                :placeholder="matrixEditMode === 'create' ? '如 system:manage' : ''"
              />
            </el-form-item>
            <el-form-item v-if="isCompoundMatrixKey(matrixEditDim)" :label="matrixEditKeyLabels[1]">
              <el-input
                v-model="matrixEditPart2"
                :disabled="matrixEditMode === 'edit'"
                :placeholder="matrixEditMode === 'create' ? '如 owner' : ''"
              />
            </el-form-item>
            <el-form-item :label="currentMatrixMeta.valueLabel">
              <el-input v-model="matrixEditValuesText" type="textarea" :rows="3" placeholder="多个值用逗号分隔，如：super_admin, ops" />
              <div class="muted" style="font-size: 12px; margin-top: 4px">
                {{ currentMatrixMeta.hint }}<template v-if="matrixEditMode === 'edit'">；留空表示清空该键（键缺失视为无授权）</template>
              </div>
            </el-form-item>
          </el-form>
          <template #footer>
            <el-button @click="matrixEditVisible = false">取消</el-button>
            <el-button type="primary" :loading="matrixEditSaving" @click="saveMatrixEdit">
              {{ matrixEditMode === 'create' ? '新增并热生效' : '保存并热生效' }}
            </el-button>
          </template>
        </el-dialog>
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
            <el-table-column label="创建时间" min-width="160">
              <template #default="{ row }">{{ row.created_at ? new Date(row.created_at).toLocaleString() : '-' }}</template>
            </el-table-column>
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
              <el-select
                v-if="grantForm.subject_type === 'group'"
                v-model="grantForm.subject_id"
                placeholder="选择用户组"
                style="width: 260px"
                filterable
                clearable
              >
                <el-option v-for="g in groups" :key="g.id" :label="`${g.name} (${g.id})`" :value="g.id">
                  <span>{{ g.name }}</span>
                  <span class="muted" style="float: right">{{ g.member_count }} 人</span>
                </el-option>
              </el-select>
              <el-input v-else v-model="grantForm.subject_id" placeholder="用户 UID / 组 ID" style="width: 220px" clearable />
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

      <!-- Tab 4: 用户组 (ReBAC group 主体) -->
      <el-tab-pane label="用户组 (ReBAC 主体)" name="groups">
        <el-card shadow="never" class="perm-card">
          <template #header>
            <div class="group-card-header">
              <span>用户组列表</span>
              <div>
                <el-button
                  v-if="canManageUser"
                  size="small"
                  type="primary"
                  @click="openCreateGroup"
                >
                  新建组
                </el-button>
                <el-button size="small" :loading="groupLoading" @click="loadGroups">刷新</el-button>
              </div>
            </div>
          </template>
          <el-alert
            type="info"
            :closable="false"
            show-icon
            class="perm-alert"
            title="用户组可由 SSO/SCIM 同步写入，也可在本页手动 CRUD (便于测试)；组写入后自动同步 SpiceDB 结构边，可在「资源授权管理」中将资源角色授予整个组。"
          />
          <el-table
            :data="groups"
            v-loading="groupLoading"
            size="small"
            border
            row-key="id"
            class="perm-table"
            @expand-change="onGroupExpand"
          >
            <el-table-column type="expand" width="50">
              <template #default="{ row }">
                <div class="group-members">
                  <div class="group-members-toolbar">
                    <span class="muted">直属成员</span>
                    <el-button
                      v-if="canManageUser"
                      size="small"
                      type="primary"
                      link
                      @click="openAddMember(row)"
                    >
                      + 添加成员
                    </el-button>
                  </div>
                  <template v-if="groupMembers[row.id]">
                    <el-tag
                      v-for="m in groupMembers[row.id]"
                      :key="m.uid"
                      size="small"
                      effect="plain"
                      class="role-tag"
                      closable
                      :disable-transitions="true"
                      @close="removeMember(row.id, m.uid)"
                    >
                      {{ m.username }} ({{ m.uid }})
                    </el-tag>
                    <span v-if="!groupMembers[row.id].length" class="muted">暂无直属成员</span>
                  </template>
                  <span v-else class="muted">展开行加载成员…</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="name" label="组名" min-width="180" />
            <el-table-column prop="id" label="组 ID" min-width="180" />
            <el-table-column prop="tenant_id" label="租户" width="120" />
            <el-table-column prop="member_count" label="直属成员" width="100" />
            <el-table-column prop="parent_id" label="父组" width="160">
              <template #default="{ row }">
                <span class="muted">{{ row.parent_id || '-' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="external_id" label="外部 ID">
              <template #default="{ row }">
                <span class="muted">{{ row.external_id || '-' }}</span>
              </template>
            </el-table-column>
            <el-table-column v-if="canManageUser" label="操作" width="140" fixed="right">
              <template #default="{ row }">
                <el-button size="small" link type="primary" @click="openEditGroup(row)">编辑</el-button>
                <el-button size="small" link type="danger" @click="removeGroup(row)">删除</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <span class="muted">暂无用户组 (SSO/SCIM 未同步或当前租户无组数据)</span>
            </template>
          </el-table>
        </el-card>
      </el-tab-pane>

      <!-- Tab 5: ABAC 动态约束管理 -->
      <el-tab-pane label="ABAC 约束管理" name="abac">
        <el-alert
          type="warning"
          :closable="false"
          show-icon
          class="perm-alert"
          title="ABAC 约束基于 OPA rego 策略动态执行。修改策略 / 模式 / 风险画像 / 资源密级后热生效，无需重启。需 system:manage 权限。"
        />
        <el-row :gutter="16">
          <el-col :span="24">
            <el-card shadow="never" class="perm-card">
              <template #header>
                <div class="abac-card-header">
                  <span>① ABAC 运行模式</span>
                  <el-button size="small" :loading="abacModeLoading" @click="loadAbacMode">刷新</el-button>
                </div>
              </template>
              <el-radio-group v-model="abacMode" @change="changeAbacMode">
                <el-radio v-for="opt in abacModeOptions" :key="opt.value" :value="opt.value" border>
                  <div class="abac-mode-item">
                    <strong>{{ opt.label }}</strong>
                    <span class="muted">{{ opt.desc }}</span>
                  </div>
                </el-radio>
              </el-radio-group>
              <div class="muted" style="margin-top: 8px">
                启动默认模式: {{ abacDefaultMode || '-' }} (上方为运行时切换值, 重启后回到默认)
              </div>
            </el-card>
          </el-col>
          <el-col :span="24">
            <el-card shadow="never" class="perm-card">
              <template #header>
                <div class="abac-card-header">
                  <span>② Rego 策略 (OPA 当前生效, package agentportcore.authz)</span>
                  <div>
                    <el-button size="small" :loading="abacPolicySaving" @click="reloadBuiltinPolicy">
                      恢复内置策略
                    </el-button>
                    <el-button size="small" type="primary" :loading="abacPolicySaving" @click="saveAbacPolicy">
                      推送 OPA (热生效)
                    </el-button>
                    <el-button size="small" :loading="abacPolicyLoading" @click="loadAbacPolicy">刷新</el-button>
                  </div>
                </div>
              </template>
              <el-input
                v-model="abacPolicyText"
                type="textarea"
                :rows="16"
                v-loading="abacPolicyLoading"
                placeholder="加载中…"
                style="font-family: monospace"
              />
            </el-card>
          </el-col>
          <el-col :span="12">
            <el-card shadow="never" class="perm-card">
              <template #header>
                <div class="abac-card-header">
                  <span>③ 主体风险画像 (ABAC 主体属性)</span>
                  <div>
                    <el-button size="small" type="primary" @click="openRiskDialog()">新增 / 调整</el-button>
                    <el-button size="small" :loading="riskProfilesLoading" @click="loadRiskProfiles">刷新</el-button>
                  </div>
                </div>
              </template>
              <el-table
                :data="riskProfiles"
                v-loading="riskProfilesLoading"
                size="small"
                border
                class="perm-table"
              >
                <el-table-column prop="subject_type" label="主体类型" width="100" />
                <el-table-column prop="subject_id" label="主体 ID" min-width="150" />
                <el-table-column label="风险等级" width="100">
                  <template #default="{ row }">
                    <el-tag
                      :type="
                        row.risk_level === 'high'
                          ? 'danger'
                          : row.risk_level === 'elevated'
                            ? 'warning'
                            : 'info'
                      "
                      size="small"
                    >
                      {{ row.risk_level }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="reason" label="原因" min-width="120" />
                <el-table-column label="操作" width="70">
                  <template #default="{ row }">
                    <el-button size="small" link type="primary" @click="openRiskDialog(row)">调整</el-button>
                  </template>
                </el-table-column>
                <template #empty><span class="muted">暂无风险画像数据</span></template>
              </el-table>
            </el-card>
          </el-col>
          <el-col :span="12">
            <el-card shadow="never" class="perm-card">
              <template #header><span>④ 资源密级 (ABAC 资源属性)</span></template>
              <el-form label-width="90px" size="small" class="query-form">
                <el-form-item label="资源类型">
                  <el-select v-model="classificationForm.resource_type" style="width: 100%">
                    <el-option label="知识库 (kb)" value="kb" />
                    <el-option label="项目 (project)" value="project" />
                  </el-select>
                </el-form-item>
                <el-form-item label="资源 ID">
                  <el-input v-model="classificationForm.resource_id" placeholder="kb_xxx / project id" />
                </el-form-item>
                <el-form-item label="密级">
                  <el-select v-model="classificationForm.classification" style="width: 100%">
                    <el-option v-for="c in classificationOptions" :key="c" :label="c" :value="c" />
                  </el-select>
                </el-form-item>
                <el-form-item>
                  <el-button type="primary" :loading="classificationSaving" @click="saveClassification">
                    设置密级
                  </el-button>
                  <span class="muted" style="margin-left: 8px">
                    restricted 仅特定角色可读写; confidential 收紧普通写动作
                  </span>
                </el-form-item>
              </el-form>
            </el-card>
          </el-col>
        </el-row>
      </el-tab-pane>
    </el-tabs>

    <!-- 用户组 新建/编辑 对话框 -->
    <el-dialog
      v-model="groupDialogVisible"
      :title="groupDialogMode === 'create' ? '新建用户组' : '编辑用户组'"
      width="460px"
    >
      <el-form label-width="80px" size="small">
        <el-form-item label="组名" required>
          <el-input v-model="groupForm.name" placeholder="如: 数据分析组" />
        </el-form-item>
        <el-form-item label="父组">
          <el-select v-model="groupForm.parent_id" filterable clearable placeholder="留空为顶级组" style="width: 100%">
            <el-option
              v-for="g in groups.filter((g) => g.id !== editingGroupId)"
              :key="g.id"
              :label="`${g.name} (${g.id})`"
              :value="g.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="groupDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="groupDialogLoading" @click="submitGroup">确定</el-button>
      </template>
    </el-dialog>

    <!-- 添加组成员 对话框 -->
    <el-dialog
      v-model="memberDialogVisible"
      :title="`添加成员到「${memberDialogGroupName}」`"
      width="420px"
    >
      <el-form label-width="80px" size="small">
        <el-form-item label="用户 UID" required>
          <el-input v-model="memberUidInput" placeholder="如: user123" @keyup.enter="submitAddMember" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="memberDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="memberDialogLoading" @click="submitAddMember">添加</el-button>
      </template>
    </el-dialog>

    <!-- 主体风险画像 对话框 -->
    <el-dialog v-model="riskDialogVisible" title="调整主体风险画像" width="440px">
      <el-form label-width="90px" size="small">
        <el-form-item label="主体类型">
          <el-select v-model="riskForm.subject_type" style="width: 100%">
            <el-option label="user" value="user" />
            <el-option label="agent" value="agent" />
          </el-select>
        </el-form-item>
        <el-form-item label="主体 ID" required>
          <el-input v-model="riskForm.subject_id" placeholder="用户 UID / agent id" />
        </el-form-item>
        <el-form-item label="风险等级" required>
          <el-radio-group v-model="riskForm.risk_level">
            <el-radio v-for="l in riskLevelOptions" :key="l" :value="l">{{ l }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="原因">
          <el-input v-model="riskForm.reason" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="riskDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="riskDialogLoading" @click="submitRiskProfile">保存</el-button>
      </template>
    </el-dialog>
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
.group-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.group-members {
  padding: 8px 12px;
}
.group-members-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}
.abac-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.abac-mode-item {
  display: flex;
  flex-direction: column;
  line-height: 1.4;
}
</style>