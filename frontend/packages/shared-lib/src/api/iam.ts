import { engineClient } from '../utils/request'

export interface IamRoleMeta {
  name: string
  rank: number
  scope: 'system' | 'product'
  label: string
}

export interface IamSystemActionMeta {
  action: string
  roles: string[]
  description: string
}

export interface IamResourceTypeMeta {
  type: string
  label: string
  roles: string[]
  managed_by: 'rebac' | 'rbac'
}

export interface IamMetaResponse {
  system_roles: IamRoleMeta[]
  product_roles: IamRoleMeta[]
  system_actions: IamSystemActionMeta[]
  resource_types: IamResourceTypeMeta[]
  subject_types: string[]
  resource_role_permissions: Record<string, string[]>
}

export interface MyPermissionsResponse {
  uid: string
  role: string
  system_actions: string[]
}

export interface PermissionRecord {
  resource_type: string
  resource_id: string
  subject_type: string
  subject_id: string
  role: string
  created_at?: string
}

export interface PermissionListResponse {
  resource_type: string
  resource_id: string
  items: PermissionRecord[]
}

export interface GrantRequest {
  resource_type: string
  resource_id: string
  subject_type: string
  subject_id: string
  role: string
  tenant_id?: string
}

export interface RevokeRequest {
  resource_type: string
  resource_id: string
  subject_type: string
  subject_id: string
}

export interface UserAccessRecord {
  resource_type: string
  resource_id: string
  role: string
}

export interface CheckRequest {
  resource_type: string
  resource_id: string
  action?: string
  uid?: string
}

export interface CheckResponse {
  resource_type: string
  resource_id: string
  action: string
  uid: string
  allow: boolean
  reason: string
}

export interface IamGroupMeta {
  id: string
  name: string
  tenant_id: string
  parent_id: string | null
  external_id: string | null
  member_count: number
}

export interface IamGroupMemberRecord {
  uid: string
  username: string
  tenant_id: string
}

export interface IamGroupCreate {
  name: string
  tenant_id?: string
  parent_id?: string | null
}

export interface IamGroupUpdate {
  name?: string
  parent_id?: string | null
}

export interface IamGroupMemberAdd {
  uid: string
}

export type AbacMode = 'off' | 'log_only' | 'enforce'
export type RiskLevel = 'low' | 'elevated' | 'high'
export type Classification = 'public' | 'internal' | 'confidential' | 'restricted'

export interface AbacPolicyResponse {
  id: string
  raw: string
  source: 'opa' | 'builtin'
}

export interface AbacPolicyUpdate {
  policy: string
}

export interface AbacModeResponse {
  mode: AbacMode
  default_mode: string
  applied: boolean
}

export interface RiskProfileRecord {
  subject_type: string
  subject_id: string
  tenant_id: string
  risk_level: string
  reason: string
  updated_at: string
}

export interface RiskProfileUpsert {
  risk_level: RiskLevel
  reason?: string
  subject_type?: string
  tenant_id?: string
}

export interface ClassificationUpdate {
  resource_type: 'kb' | 'project'
  resource_id: string
  classification: Classification
}

// ── 权限矩阵动态化管理 ──────────────────────────────────────────
export type MatrixDim =
  | 'system_actions'
  | 'resource_role_actions'
  | 'risk_gate'
  | 'classification_allowed_roles'
  | 'classification_denied_actions'

export interface MatrixEntry {
  key: string
  values: string[]
}

export interface MatrixSnapshotResponse {
  loaded: boolean
  source: 'table' | 'fallback'
  items: MatrixEntry[]
}

const MATRIX_PATH_MAP: Record<MatrixDim, string> = {
  system_actions: 'system-actions',
  resource_role_actions: 'resource-role-actions',
  risk_gate: 'risk-gate',
  classification_allowed_roles: 'classification-allowed-roles',
  classification_denied_actions: 'classification-denied-actions',
}

export const iamApi = {
  getMeta: () => engineClient.get<IamMetaResponse>('/v1/iam/meta').then((r) => r.data),
  getMyPermissions: () =>
    engineClient.get<MyPermissionsResponse>('/v1/iam/me/permissions').then((r) => r.data),
  listPermissions: (resourceType: string, resourceId: string) =>
    engineClient
      .get<PermissionListResponse>('/v1/iam/permissions', {
        params: { resource_type: resourceType, resource_id: resourceId },
      })
      .then((r) => r.data),
  grant: (req: GrantRequest) =>
    engineClient.post<PermissionRecord>('/v1/iam/permissions', req).then((r) => r.data),
  revoke: (req: RevokeRequest) =>
    engineClient.delete<void>('/v1/iam/permissions', { data: req }).then((r) => r.data),
  userAccess: (uid: string, resourceType: string) =>
    engineClient
      .get<UserAccessRecord[]>(`/v1/iam/users/${encodeURIComponent(uid)}/access`, {
        params: { resource_type: resourceType },
      })
      .then((r) => r.data),
  check: (req: CheckRequest) =>
    engineClient.post<CheckResponse>('/v1/iam/check', req).then((r) => r.data),
  listGroups: (tenantId?: string) =>
    engineClient
      .get<IamGroupMeta[]>('/v1/iam/groups', { params: tenantId ? { tenant_id: tenantId } : {} })
      .then((r) => r.data),
  listGroupMembers: (groupId: string) =>
    engineClient
      .get<IamGroupMemberRecord[]>(`/v1/iam/groups/${encodeURIComponent(groupId)}/members`)
      .then((r) => r.data),
  createGroup: (req: IamGroupCreate) =>
    engineClient.post<IamGroupMeta>('/v1/iam/groups', req).then((r) => r.data),
  updateGroup: (groupId: string, req: IamGroupUpdate) =>
    engineClient
      .patch<IamGroupMeta>(`/v1/iam/groups/${encodeURIComponent(groupId)}`, req)
      .then((r) => r.data),
  deleteGroup: (groupId: string) =>
    engineClient
      .delete<{ deleted: boolean; id: string }>(`/v1/iam/groups/${encodeURIComponent(groupId)}`)
      .then((r) => r.data),
  addGroupMember: (groupId: string, req: IamGroupMemberAdd) =>
    engineClient
      .post<IamGroupMemberRecord>(
        `/v1/iam/groups/${encodeURIComponent(groupId)}/members`,
        req,
      )
      .then((r) => r.data),
  removeGroupMember: (groupId: string, uid: string) =>
    engineClient
      .delete<{ removed: boolean }>(
        `/v1/iam/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(uid)}`,
      )
      .then((r) => r.data),
  getAbacPolicy: () =>
    engineClient.get<AbacPolicyResponse>('/v1/iam/abac/policy').then((r) => r.data),
  updateAbacPolicy: (policy: string) =>
    engineClient
      .put<AbacPolicyResponse>('/v1/iam/abac/policy', { policy })
      .then((r) => r.data),
  reloadAbacPolicy: () =>
    engineClient.post<AbacPolicyResponse>('/v1/iam/abac/policy/reload').then((r) => r.data),
  getAbacMode: () =>
    engineClient.get<AbacModeResponse>('/v1/iam/abac/mode').then((r) => r.data),
  setAbacMode: (mode: AbacMode) =>
    engineClient.patch<AbacModeResponse>('/v1/iam/abac/mode', { mode }).then((r) => r.data),
  listRiskProfiles: () =>
    engineClient.get<RiskProfileRecord[]>('/v1/iam/abac/risk-profiles').then((r) => r.data),
  upsertRiskProfile: (subjectType: string, subjectId: string, req: RiskProfileUpsert) =>
    engineClient
      .put<RiskProfileRecord>(
        `/v1/iam/abac/risk-profiles/${encodeURIComponent(subjectType)}/${encodeURIComponent(
          subjectId,
        )}`,
        req,
      )
      .then((r) => r.data),
  setResourceClassification: (req: ClassificationUpdate) =>
    engineClient.put<{ ok: boolean }>('/v1/iam/abac/classification', req).then((r) => r.data),
  getMatrixSnapshot: (dim: MatrixDim) =>
    engineClient
      .get<MatrixSnapshotResponse>(`/v1/iam/matrix/${MATRIX_PATH_MAP[dim]}`)
      .then((r) => r.data),
  updateMatrixSystemAction: (action: string, values: string[]) =>
    engineClient
      .put<MatrixSnapshotResponse>(
        `/v1/iam/matrix/system-actions/${encodeURIComponent(action)}`,
        { values },
      )
      .then((r) => r.data),
  updateMatrixResourceRoleAction: (resourceType: string, role: string, values: string[]) =>
    engineClient
      .put<MatrixSnapshotResponse>(
        `/v1/iam/matrix/resource-role-actions/${encodeURIComponent(
          resourceType,
        )}/${encodeURIComponent(role)}`,
        { values },
      )
      .then((r) => r.data),
  updateMatrixRiskGate: (riskLevel: string, values: string[]) =>
    engineClient
      .put<MatrixSnapshotResponse>(
        `/v1/iam/matrix/risk-gate/${encodeURIComponent(riskLevel)}`,
        { values },
      )
      .then((r) => r.data),
  updateMatrixClassificationAllowedRoles: (classification: string, values: string[]) =>
    engineClient
      .put<MatrixSnapshotResponse>(
        `/v1/iam/matrix/classification-allowed-roles/${encodeURIComponent(classification)}`,
        { values },
      )
      .then((r) => r.data),
  updateMatrixClassificationDeniedActions: (classification: string, values: string[]) =>
    engineClient
      .put<MatrixSnapshotResponse>(
        `/v1/iam/matrix/classification-denied-actions/${encodeURIComponent(classification)}`,
        { values },
      )
      .then((r) => r.data),
  deleteMatrixSystemAction: (action: string) =>
    engineClient
      .delete<MatrixSnapshotResponse>(
        `/v1/iam/matrix/system-actions/${encodeURIComponent(action)}`,
      )
      .then((r) => r.data),
  deleteMatrixResourceRoleAction: (resourceType: string, role: string) =>
    engineClient
      .delete<MatrixSnapshotResponse>(
        `/v1/iam/matrix/resource-role-actions/${encodeURIComponent(
          resourceType,
        )}/${encodeURIComponent(role)}`,
      )
      .then((r) => r.data),
  deleteMatrixRiskGate: (riskLevel: string) =>
    engineClient
      .delete<MatrixSnapshotResponse>(`/v1/iam/matrix/risk-gate/${encodeURIComponent(riskLevel)}`)
      .then((r) => r.data),
  deleteMatrixClassificationAllowedRoles: (classification: string) =>
    engineClient
      .delete<MatrixSnapshotResponse>(
        `/v1/iam/matrix/classification-allowed-roles/${encodeURIComponent(classification)}`,
      )
      .then((r) => r.data),
  deleteMatrixClassificationDeniedActions: (classification: string) =>
    engineClient
      .delete<MatrixSnapshotResponse>(
        `/v1/iam/matrix/classification-denied-actions/${encodeURIComponent(classification)}`,
      )
      .then((r) => r.data),
  reloadMatrix: () =>
    engineClient
      .post<{ ok: boolean; loaded: boolean }>('/v1/iam/matrix/reload')
      .then((r) => r.data),
}