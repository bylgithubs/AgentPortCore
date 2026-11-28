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
}