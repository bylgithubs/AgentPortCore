# 权限系统 — RBAC + ReBAC + ABAC 组合授权

> AgentPortCore 的权限系统重构为 **RBAC + ReBAC + ABAC 三层组合模型**，并配套**独立授权服务（authz-service）**与**独立权限管理面（IAM）**。授权决策统一收口在 `PermissionPort` 端口之后，业务代码不直连任何授权实现；上层切换 `postgres` / `authz_service` 两种适配器实现时，端口契约与业务调用零改动。

> **一句话总览**：**RBAC**（Role-Based Access Control，基于角色的访问控制）管**系统级/租户级**粗粒度功能矩阵（`system` / `tenant` 资源，角色→动作映射，命中即短路不查关系图）；**ReBAC**（Relationship-Based Access Control，基于关系的访问控制）管**资源级**细粒度判定，承载组祖先链继承、租户继承、project→资源层级继承，以及 Agent 主体直通 / 工具技能穿透 / 委托两步校验等关系推理；**ABAC**（Attribute-Based Access Control，基于属性的访问控制）作为**叠加约束层**，在 RBAC/ReBAC 通过后按主体风险画像、资源密级、MFA（Multi-Factor Authentication，多因子认证）状态等属性动态收紧，支持 `off` / `log_only` / `enforce` 热切换。任一上游（身份解析 / SpiceDB / OPA）异常一律 **fail-close（拒绝）**。

## 文档位置

- 本文件：`docs/PERMISSION.md` — 权限系统完整技术文档
- 顶层导航：[README.md](../README.md) · [ARCHITECTURE.md](./ARCHITECTURE.md)

---

## 1. 设计目标与分层

| 模型 | 解决的问题 | 判定依据 | 实现载体 |
|------|-----------|---------|---------|
| **RBAC** | 系统级 / 租户级功能权限（粗粒度） | 主体角色 + 角色→动作矩阵 | 5 张配置表（`authz_*`）→ `matrix_store` 内存缓存判定，`roles.py` 常量兜底（`users.role` 字段） |
| **ReBAC** | 资源级细粒度访问（谁对哪个资源有什么关系） | 资源→主体关系图 + 关系推理 | SpiceDB（独立服务模式）/ PG `resource_permissions` 表（默认模式） |
| **ABAC** | 动态属性约束（风险、密级、MFA、运行模式） | 主体/资源/环境属性 + 策略 | OPA Rego 策略 + 运行时风险画像 |

**决策管线（fail-close，任一上游异常即拒绝）**：

```
请求 (resource_type, resource_id, uid, action, tenant_id, group_ids, abac_mode, acting_agent_id, mfa_verified)
  │
  ▼
① 身份解析  user_resolver.resolve(uid) → UserIdentity(uid, role, tenant_id, is_active)
  │  非活跃 / 未知用户 → deny (unknown_user)
  ▼
② 委托分支？  acting_agent_id 非空 → 走「委托两步校验」(见 §5)
  │
  ▼
③ RBAC 入口层  resource_type ∈ {system, tenant}
  │   system  → system_action_allowed(action, identity.role)   (SYSTEM_ACTION_ROLES 矩阵)
  │   tenant  → 跨租户校验 + system_action_allowed
  │   命中 → 直接叠加 ABAC 后返回（不查 SpiceDB）
  ▼
④ ReBAC (SpiceDB / PG)  resource_type ∈ {project, kb, agent_instance, tool, skill, sandbox, mcp, minio}
  │   4.1 CheckPermission(resource#action, user:uid)
  │   4.2 未命中且 group_ids 非空 → 展开组祖先链，逐组 CheckPermission(..., group#inherited_member)
  │   未知 resource_type → fail-close (unknown_resource_type)
  ▼
⑤ ABAC (OPA)  abac_mode ∈ {off, log_only, enforce}
  │   off      → 直接放行上游结果
  │   log_only → 评估但仅记日志，不阻断
  │   enforce  → 评估不通过则 deny；OPA 不可用则 deny (opa_unavailable)
  │   评估前叠加：风险画像收紧门 (abac_risk_gate) + 资源密级查询 (get_resource_classification)
  ▼
返回 {allow: bool, reason: str}
```

**关键安全不变量**：
- 所有上游（SpiceDB / OPA / 身份解析）异常一律 **fail-close（拒绝）**，绝不静默放行
- `system` 资源不写入 SpiceDB（走 RBAC 矩阵），避免对未定义类型发起请求触发 HTTP 400
- 组祖先链解析异常时 fail-close（不静默放行）

---

## 2. RBAC — 角色与功能权限矩阵

角色层级与默认矩阵定义于 `domain/value_objects/roles.py`（`roles.py` 为代码兜底真源）；5 张权限矩阵已表化，可通过 IAM 管理接口动态配置，启动时由 `matrix_store` 加载到内存参与判定（详见 [§2.3 矩阵动态化](#23-矩阵动态化表化配置)）。`users.role` 字段存储全局身份，控制台角色与产品端角色共用一套层级（`ROLE_RANK`）。

### 角色体系

| 类别 | 角色 | 层级 rank | 说明 |
|------|------|----------|------|
| 系统级（跨租户） | `super_admin` | 100 | 超级管理员，唯一可 `system:manage` / `tenant:manage` |
| 系统级 | `ops` | 80 | 运维，可管理用户 / 计费 / 配置 / 查看指标 |
| 系统级 | `support` | 60 | 支持，只读（查看用户 / 计费 / 审计 / 系统） |
| 租户级 | `owner` | 50 | 租户内资源 owner，全量资源操作 |
| 租户级 | `member` | 20 | 租户内资源 member，可读可写 |
| 租户级 | `viewer` | 10 | 租户内资源 viewer，只读 |

`is_at_least(role, required)` 按 rank 比较；`DEFAULT_ROLE = member`。

### 系统功能权限矩阵（`resource_type=system`）

`SYSTEM_ACTION_ROLES`：action → 允许角色集合。

| action | super_admin | ops | support |
|--------|:-----------:|:---:|:-------:|
| `system:manage` | ✅ | | |
| `system:view` | ✅ | ✅ | ✅ |
| `user:manage` | ✅ | ✅ | |
| `user:view` | ✅ | ✅ | ✅ |
| `tenant:manage` | ✅ | | |
| `tenant:view` | ✅ | ✅ | |
| `billing:manage` | ✅ | ✅ | |
| `billing:view` | ✅ | ✅ | ✅ |
| `audit:view` | ✅ | ✅ | ✅ |
| `metrics:view` | ✅ | ✅ | |
| `config:manage` | ✅ | ✅ | |

未在矩阵中的 action 默认拒绝（`system_action_allowed` 返回 False）。

### 资源级角色权限矩阵

`RESOURCE_ROLE_PERMISSIONS`（`roles.py`，默认资源）与 `infrastructure/authz/schema.py::RESOURCE_ROLE_PERMISSIONS`（按资源类型扩展，与 SpiceDB Schema 对齐）双处声明、保持一致；表化后同步沉淀到 `authz_resource_role_actions` 表（PG 适配器读表，SpiceDB 模式仍以 schema 为准，变更本表须同步评估 schema）：

| 资源类型 | owner | member | viewer |
|---------|-------|--------|--------|
| default (project/kb/agent_instance) | read/write/delete/share/manage | read/write | read |
| tool | invoke/manage/share | invoke | — |
| skill | invoke/manage/share | invoke | — |
| sandbox | execute/manage | execute | — |
| mcp | invoke/manage | invoke | — |
| minio | read/write/manage/share | read | — |

### 2.3 矩阵动态化（表化配置）

5 张权限矩阵已从 `roles.py` / `risk_profile.py` 的代码常量表化到 Postgres，可在不发版的前提下热调整角色→动作映射。判定热路径读内存缓存（零 IO），表为配置唯一真源，代码常量为兜底。每张表对应单一语义维度（维度键 → 集合元素），避免 EAV 模式下 `value` 列语义漂移。

| 配置表 | 对应矩阵 | 说明 |
|--------|---------|------|
| `authz_system_action_roles` | 矩阵2 | action → 允许角色集合，system/tenant RBAC 短路判定 |
| `authz_resource_role_actions` | 矩阵4 | (resource_type, role) → 动作集合，PG 适配器资源判定（SpiceDB 模式以 schema 为准，变更本表须同步评估 schema） |
| `authz_risk_gate_rules` | 矩阵7 | risk_level → 收紧动作集合，ABAC 风险画像门 |
| `authz_classification_allowed_roles` | 矩阵8a | classification → 允许访问的角色集合（白名单），ABAC 资源密级约束 |
| `authz_classification_denied_actions` | 矩阵8b | classification → 禁止的动作集合（黑名单），ABAC 资源密级约束 |

- **加载**：engine 与 authz-service 启动时 `matrix_store.refresh()` 全量加载；5 张表全空（迁移未跑）时不标记已加载，回退代码常量，避免空表锁死系统。
- **热生效**：IAM 接口写表后 `refresh()` 刷新本实例 + Redis Pub/Sub 广播其他实例 + 清鉴权结果缓存，无需重启。
- **兜底**：管理接口变更正常走上述链路；表被外部直接修改时，`matrix_store` 有 TTL（600s）周期刷新兜底，也可手动 `POST /iam/matrix/reload`。
- **fail-close**：表已加载时，键缺失视为「无授权 / 无约束」（拒绝或不收紧），不与代码常量取并集，杜绝放宽。

管理接口（均需 `system:manage` 权限，PUT 为 upsert：键不存在即新增，存在即全量替换）：

- `GET/PUT/DELETE /iam/matrix/system-actions[/{action}]`
- `GET/PUT/DELETE /iam/matrix/resource-role-actions[/{resource_type}/{role}]`
- `GET/PUT/DELETE /iam/matrix/risk-gate[/{risk_level}]`
- `GET/PUT/DELETE /iam/matrix/classification-allowed-roles[/{classification}]`
- `GET/PUT/DELETE /iam/matrix/classification-denied-actions[/{classification}]`
- `POST /iam/matrix/reload`

控制台可视化管理：权限管理页（`/admin/permissions`）→「矩阵动态配置」Tab，覆盖 5 个维度的增删改查（CRUD）：列表展示、行内编辑全量替换值集合、按当前维度新增键、删除键（删除前二次确认），保存/删除即热生效；仅持 `system:manage` 权限可见新增、编辑、删除与重载操作。封装见 `frontend/packages/shared-lib/src/api/iam.ts`，页面见 `frontend/apps/admin-console/src/views/PermissionManagement.vue`。

迁移版本：`v52_authz_matrix_tables.py`（幂等建表 + 从代码常量灌入种子，`ON CONFLICT DO NOTHING`）；`v53_split_classification_matrix.py`（将原 EAV 表 `authz_classification_rules` 拆分为矩阵8a/8b 两张平铺表，迁移存量数据后删除旧表，热生效机制不变）。

---

## 3. ReBAC — 关系图与 SpiceDB Schema

ReBAC 负责「哪个主体对哪个资源有什么关系」的细粒度判定，支持用户 / 用户组 / 租户 / Agent 四类主体，以及 project→kb、group 祖先链、Agent 委托等关系推理。

### 资源类型

`schema.py::RESOURCE_TYPES`（领域层统一声明）：

```
tenant · project · kb · agent_instance · system · tool · skill · sandbox · mcp · minio
```

- `system` 走 RBAC 入口层，**不写入 SpiceDB**（`SPICEDB_RESOURCE_TYPES` 排除了 system）
- 领域短名 `kb` 不满足 SpiceDB 类型名 `[a-z][a-z0-9_]{1,62}[a-z0-9]`（≥3 字符）约束，在 SpiceDB 边界统一映射为 `knowledge_base`（`SPICEDB_TYPE_MAP`），领域代码仍使用 `kb`

### 主体类型与 optionalRelation

`SUBJECT_TYPES = {user, group, tenant, agent}`。SpiceDB Schema 中资源关系声明为 `user | group#inherited_member | tenant#member`，故 `tenant` / `group` 作为 subject 时必须携带对应 optionalRelation（`build_relationship` 自动补全），`user` / `agent` 直接引用不带关系。

### SpiceDB Schema（`schema.py::SPICEDB_SCHEMA`）

```zed
definition user {}

definition group {
    relation parent: group
    relation member: user
    permission inherited_member = member + parent->inherited_member   # 组祖先链递归
}

definition tenant {
    relation owner: user
    relation member: user
    relation viewer: user
    relation group: group
    permission is_member = owner + member + viewer
}

definition project {
    relation owner/member/viewer: user | group#inherited_member | tenant#member
    relation tenant: tenant
    permission read   = owner + member + viewer
    permission write  = owner + member
    permission delete = owner
    permission share  = owner
    permission manage = owner
}

definition knowledge_base {
    relation owner/member/viewer: user | group#inherited_member | tenant#member
    relation agent: agent_instance
    relation project: project
    relation tenant: tenant
    permission read   = owner + member + viewer + project->read + agent    # project 继承 + agent 直通
    permission write  = owner + member + project->write + agent
    permission delete = owner + project->delete
    permission share  = owner + project->share
    permission manage = owner + project->manage
}

definition agent_instance {
    relation owner/member/viewer: user | group#inherited_member | tenant#member
    relation invoker: user
    relation bound_tool: tool
    relation bound_skill: skill
    relation tenant: tenant
    permission read      = owner + member + viewer
    permission write     = owner + member
    permission invoke    = owner + member + invoker
    permission use_tool  = invoke + bound_tool->invoke     # 绑定工具权限穿透
    permission use_skill = invoke + bound_skill->invoke    # 绑定技能权限穿透
    permission delete/share/manage = owner
}

# tool / skill：invoke = owner + member + project->read + agent（项目继承 + 绑定 agent 直通）
# sandbox：execute = owner + member + agent
# mcp：invoke = owner + member + agent
# minio：read/write 支持 project 继承 + agent 直通
```

**关系推理要点**：
- **组祖先链**：`inherited_member = member + parent->inherited_member`，资源授予任一祖先组的 `inherited_member` 即放行（组数据源自 `group_members`，由 SCIM 同步或管理台写入）
- **project→资源继承**：`knowledge_base` / `tool` / `skill` / `minio` 通过 `project->read/write/...` 箭头继承项目权限，无需逐资源重复授权
- **Agent 主体直通**：资源的 `agent` relation 使绑定的 `agent_instance` 可直接访问（用于 Agent 自主执行时的资源访问）
- **Agent 工具/技能穿透**：`use_tool = invoke + bound_tool->invoke`，用户对 Agent 有 invoke 即自动获得该 Agent 绑定工具的 invoke 权限

---

## 4. ABAC — OPA 策略与动态约束

ABAC 由 OPA（Open Policy Agent）执行 Rego 策略，叠加运行时风险画像与资源密级，支持 `off` / `log_only` / `enforce` 三种模式热切换。

### 策略输入（`authz_service/service.py::_apply_abac`）

```json
{
  "subject":  { "uid", "role", "tenant_id", "risk_level", "mfa_verified" },
  "resource": { "type", "id", "classification" },
  "action":   "<resource_type>:<action>",
  "context":  { "delegator_uid", "acting_agent_id" },
  "env":      { "mode": "off|log_only|enforce" }
}
```

### 内置 Rego 策略（`schema.py::OPA_POLICY`，rego.v1 语法）

```rego
package agentportcore.authz
import rego.v1

default allow := true

# 高风险主体禁止执行沙箱
allow := false if {
    input.action == "sandbox:execute"
    input.subject.risk_level == "high"
}

# 机密资源 MCP 写入需 MFA
allow := false if {
    input.action == "mcp:write"
    input.subject.mfa_verified != true
    input.resource.classification == "confidential"
}

# 受限密级知识库下载，仅 super_admin / ops
allow := false if {
    input.action == "kb:download"
    input.resource.classification == "restricted"
    input.subject.role != "super_admin"
    input.subject.role != "ops"
}
```

策略默认全放行（`default allow := true`），由规则叠加约束；可经管理台 `/v1/iam/abac/policy` 运行时热更新（PUT）+ reload，无需重启。

### ABAC 模式与失败语义

| `abac_mode` | 行为 | OPA 不可用时 |
|-------------|------|-------------|
| `off` | 跳过 ABAC，直接返回上游结果 | — |
| `log_only` | 评估并记录「would deny」日志，**不阻断** | 放行，仅日志 |
| `enforce` | 评估不通过则拒绝 | **fail-close**（`opa_unavailable`） |

### 风险画像与资源密级（`infrastructure/authz/risk_profile.py`）

ABAC 评估前在 authz-service 内闭环叠加两道属性查询（切流到 authz_service 后 engine 侧不重复叠加）：

- `get_risk_level(uid, tenant_id)` → 主体风险等级（low/medium/high），异常降级为 `low`
- `abac_risk_gate(...)` → 风险收紧门，enforce 模式下不通过即拒绝（`abac_risk_tighten`）
- `get_resource_classification(resource_type, resource_id)` → 资源密级（internal/confidential/restricted），异常降级为 `internal`

---

## 5. 委托模式（Agent 代用户执行）

当 `acting_agent_id` 非空时（用户委托某个 Agent 实例执行），走**两步 ReBAC 校验**（`_check_with_delegation`）：

```
第一步：delegator_uid 对 agent_instance 有 invoke 权限
          CheckPermission(agent_instance:#invoke, user:delegator_uid)
          不通过 → deny (agent_delegation_denied)
第二步：agent_instance 对目标资源有 action 权限
          CheckPermission(resource:#action, agent_instance:acting_agent_id)
两步均通过 → 叠加 ABAC（subject=delegator）
```

`system` / `tenant` 资源在委托模式下仍走 RBAC（不查 SpiceDB），但 ABAC 输入携带 `delegator_uid` / `acting_agent_id` 上下文。任一上游异常 fail-close。

---

## 6. 双适配器实现与独立授权服务

`PermissionPort` 端口（`domain/ports/acl.py`）定义统一契约，`permission_adapter_impl` 配置切换底层实现，业务层零感知：

| 实现 | `permission_adapter_impl` | 说明 | 适用场景 |
|------|--------------------------|------|---------|
| **PostgresPermissionAdapter** | `postgres`（**默认**） | 关系存储在 PG `resource_permissions` / `group_members` 表，本地计算角色继承与组祖先链 | 单实例 / 迁移过渡 / 无 SpiceDB 依赖的最小部署 |
| **AuthzServiceAdapter** | `authz_service` | HTTP 调用独立 authz-service（SpiceDB + OPA），带本地缓存与失效 | 生产 / 多租户 / 需要 ABAC 与水平扩展 |
| **MemoryPermissionAdapter** | `memory` | 进程内零依赖假实现 | 单元测试 / CI 零外部依赖 |

### 独立授权服务 authz-service

FastAPI 应用（`authz_service/`），默认端口 **5052**，作为授权决策的单一事实来源，将 SpiceDB 与 OPA 封装为内部实现细节。

```
authz_service/
├── main.py        # 入口 (python -m authz_service.main)
├── app.py         # FastAPI 路由 + lifespan 启动编排
├── service.py     # AuthzService：RBAC→ReBAC→ABAC 决策管线（§1）
├── sync.py        # full_sync_to_spicedb：启动时全量同步 PG 关系 → SpiceDB tuples
└── user_resolver.py  # PG 用户身份解析 (make_pg_user_resolver)
```

**启动 lifespan**（`app.py`）：
1. 构造 `SpiceDBClient` + `OPAClient` + PG user_resolver
2. `_write_schema()` 写入 SpiceDB Schema（幂等）
3. `_push_opa_policy()` 向 OPA `PUT /v1/policies/agentportcore.authz` 装载 Rego 策略（无需挂载文件）
4. `full_sync_to_spicedb()` 全量同步 PG `resource_permissions` / `group_members` → SpiceDB 关系（可关：`authz_service_startup_full_sync`）
5. 上游异常均 non-fatal（仅 warning），服务仍可启动（决策时 fail-close）

**服务鉴权**：`AUTHZ_SERVICE_TOKEN` Bearer token（`_verify_token`），未配置时放行（开发态）。

**HTTP 端点**（全部 `/v1/authz/*`，token 鉴权）：

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/healthz` | 健康检查 |
| POST | `/v1/authz/check` | 单次授权决策 |
| POST | `/v1/authz/bulk_check` | 批量决策（返回 allowed 列表） |
| POST | `/v1/authz/system_check` | 系统级 RBAC 决策 |
| POST | `/v1/authz/relationships/write` | 写入关系（grant） |
| POST | `/v1/authz/relationships/delete` | 删除关系（revoke owner/member/viewer） |
| GET | `/v1/authz/permissions` | 列出某资源的所有关系 |
| GET | `/v1/authz/user_access` | 列出某用户对某类资源的访问 |
| POST | `/v1/admin/schema` | 重写 SpiceDB Schema |
| POST | `/v1/admin/sync` | 触发全量同步 |

### 缓存与失效

- `infrastructure/authz/cache.py`：engine 侧对 authz-service 决策结果本地缓存（降低 RTT）
- `infrastructure/authz/cache_invalidation.py`：关系变更（grant/revoke）时主动失效缓存
- `infrastructure/authz/user_sync.py`：用户/组成员变更同步

### 灰度切流

`authz_service_shadow_enabled=true` 时，主路径仍走 postgres 适配器，同时异步调用 authz-service 做双轨 diff（与 Swarm shadow 模式同构），用于切流前验证决策一致性。

---

## 7. 独立权限管理面（IAM）

管理面 API 位于 `server/routers/iam.py`，统一前缀 `/v1/iam`，前端 `admin-console` 的 `PermissionManagement.vue` + `stores/permission.ts` + `shared-lib/api/iam.ts` 对接。所有写操作均先经 `PermissionPort.authorize` 鉴权。

```
/v1/iam
├── GET  /meta                          # IAM 元信息（角色列表、资源类型、当前模式）
├── GET  /me/permissions                # 当前用户的权限汇总
├── GET  /permissions                   # 列出资源授权记录（可按 resource_type/resource_id 过滤）
├── POST /permissions                   # 授予权限（resource + subject + role）
├── DELETE /permissions                 # 撤销权限
├── GET  /users/{uid}/access            # 查询某用户对某类资源的全部访问
├── POST /check                         # 在线鉴权探测（调试用）
│
├── 组管理（group_members，SCIM 同步或管理台写入）
│   ├── GET    /groups                         # 组列表
│   ├── GET    /groups/{group_id}/members      # 组成员（含祖先链展开）
│   ├── POST   /groups                         # 新建组
│   ├── PATCH  /groups/{group_id}              # 更新组
│   ├── DELETE /groups/{group_id}              # 删除组
│   ├── POST   /groups/{group_id}/members      # 加成员
│   └── DELETE /groups/{group_id}/members/{uid}
│
└── ABAC 约束热管理（运行时，无需重启）
    ├── GET    /abac/policy                # 查看当前 Rego 策略
    ├── PUT    /abac/policy                # 更新策略
    ├── POST   /abac/policy/reload         # 重载策略（推送到 OPA）
    ├── GET    /abac/mode                  # 查看 abac_mode (off/log_only/enforce)
    ├── PATCH  /abac/mode                  # 切换模式
    ├── GET    /abac/risk-profiles         # 主体风险画像列表
    ├── PUT    /abac/risk-profiles/{subject_type}/{subject_id}  # 设置主体风险画像
    └── PUT    /abac/classification        # 设置资源密级
```

认证侧（`server/routers/auth.py`，`/v1/auth`）提供登录/注册/JWT 刷新/TOTP MFA（含一次性恢复码、动态码防重放、绑定/解绑 step-up 强校验，默认关闭）/OIDC SSO/WebAuthn Passkey；`mfa_verified` 状态会传入 ABAC 决策。

---

## 8. 行级隔离（RLS）与防篡改审计

权限系统之外，数据层另有两道纵深防御（与授权互补，不替代）：

- **行级隔离 RLS**：`alembic` 对 `plan_memory_v20` / `plan_feedback_v20` / `skill_usage_v20` / `agent_template_v20` / `skills_config_v20` / `plan_memory_archive_v20` / `audit_log` / `task_progress` / `tool_result_index` / `unified_config` 共 10 张表启用 `FORCE ROW LEVEL SECURITY`；`infrastructure/postgres/connection.py` 在每条连接建立时自动 `SET app.tenant_id`（asyncpg / psycopg / 异步 psycopg 三条路径），`unified_config` 挂载 `tenant_isolation` 策略。集成校验见 `tests/integration/test_rls_isolation.py`。
- **防篡改审计（哈希链）**：`infrastructure/audit/audit_logger.py` 为每条审计记录计算 `chain_hash = sha256(entry_fields + prev_hash)`，首条 `prev_hash = "genesis"`，任一中间记录被篡改都会导致后续哈希断裂。`infrastructure/authz/audit.py` 负责授权决策审计。

---

## 9. 部署架构（docker-compose）

`docker-compose.yml` 预置 authz-service 全栈（SpiceDB 复用主库实例的独立 `spicedb` database，与 `agentportcore` / `langfuse` 物理隔离）：

```
┌──────────────────────────────────────────────────────────────┐
│  Engine API :5050  (permission_adapter_impl=authz_service)   │
│      │  HTTP (带本地缓存)                                     │
│      ▼                                                        │
│  authz-service :5052  (FastAPI, AuthzService 决策管线)         │
│      │            │                                           │
│      │ SpiceDB    │ OPA Rego                                  │
│      ▼            ▼                                           │
│  spicedb :8443    opa :8181                                   │
│  (authzed/        (openpolicyagent/                           │
│   spicedb:v1.57.1)  opa:1.23.0)                               │
│      │                                                        │
│      ▼ postgres://.../spicedb  (主库实例独立 database)         │
│  PostgreSQL :5432  (agentportcore / langfuse / spicedb 三库)   │
└──────────────────────────────────────────────────────────────┘
```

关键配置（`config/settings.py`）：

| 环境变量 | 默认 | 说明 |
|---------|------|------|
| `AGENTPORTCORE_PERMISSION_ADAPTER_IMPL` | `postgres` | 适配器实现：postgres / authz_service / memory |
| `AGENTPORTCORE_AUTHZ_SERVICE_BASE_URL` | `http://localhost:5052` | authz-service 地址 |
| `AGENTPORTCORE_AUTHZ_SERVICE_TOKEN` | `""` | 服务间 Bearer token |
| `AGENTPORTCORE_AUTHZ_SERVICE_ABAC_MODE` | `off` | ABAC 模式：off / log_only / enforce |
| `AGENTPORTCORE_AUTHZ_SERVICE_SHADOW_ENABLED` | `false` | 双轨 diff 灰度 |
| `AGENTPORTCORE_SPICEDB_HTTP_URL` | `http://localhost:8443` | SpiceDB HTTP 地址 |
| `AGENTPORTCORE_SPICEDB_TOKEN` | `""` | SpiceDB preshared key |
| `AGENTPORTCORE_OPA_URL` | `http://localhost:8181` | OPA 地址 |

启动：

```bash
# 全栈（含 authz-service + spicedb + opa）
docker compose up -d authz-service
# 切到独立授权服务模式
export AGENTPORTCORE_PERMISSION_ADAPTER_IMPL=authz_service
export AGENTPORTCORE_AUTHZ_SERVICE_ABAC_MODE=enforce
```

---

## 10. 架构树形图

```
权限系统（RBAC + ReBAC + ABAC）
│
├── 契约层（端口，业务唯一入口）
│   └── domain/ports/acl.py :: PermissionPort
│         ├── authorize(resource_type, resource_id, uid, action, tenant_id, group_ids)
│         ├── get_user_resource_access(uid, resource_type, tenant_id)
│         └── filter_readable(...)
│
├── 适配器实现层（permission_adapter_impl 切换）
│   ├── infrastructure/postgres/permission_adapter.py :: PostgresPermissionAdapter   [默认]
│   ├── infrastructure/authz/authz_service_adapter.py :: AuthzServiceAdapter
│   └── infrastructure/authz/memory_adapter.py :: MemoryPermissionAdapter           [测试]
│
├── 决策模型
│   ├── RBAC   domain/value_objects/roles.py（代码兜底真源）
│   │         ├── SYSTEM_ACTION_ROLES（system:* 动作矩阵）
│   │         ├── RESOURCE_ROLE_PERMISSIONS（owner/member/viewer → 动作）
│   │         ├── ROLE_RANK（super_admin>ops>support>owner>member>viewer）
│   │         └── infrastructure/authz/matrix_store.py ← 5 张 authz_* 表加载到内存, 判定热路径读缓存
│   ├── ReBAC  infrastructure/authz/schema.py (SPICEDB_SCHEMA) + SpiceDB
│   │         ├── 资源：tenant/project/kb(→knowledge_base)/agent_instance/tool/skill/sandbox/mcp/minio
│   │         ├── 主体：user / group#inherited_member / tenant#member / agent
│   │         ├── 推理：组祖先链递归 + project→资源继承 + agent 直通 + 工具/技能穿透
│   │         └── 客户端：infrastructure/authz/spicedb_client.py
│   └── ABAC   infrastructure/authz/schema.py (OPA_POLICY, rego.v1) + OPA
│             ├── 模式：off / log_only / enforce
│             ├── 风险画像：infrastructure/authz/risk_profile.py
│             └── 客户端：infrastructure/authz/opa_client.py
│
├── 独立授权服务 authz_service/  :5052
│   ├── app.py      FastAPI 路由 + lifespan（写 schema / 推策略 / 全量同步）
│   ├── service.py  AuthzService 决策管线（RBAC→ReBAC→ABAC，fail-close）
│   ├── sync.py     full_sync_to_spicedb（PG 关系 → SpiceDB tuples）
│   └── user_resolver.py  PG 身份解析
│
├── 管理面（独立权限管理）server/routers/iam.py  /v1/iam
│   ├── 权限授予/撤销/查询  /permissions · /users/{uid}/access · /check
│   ├── 组管理              /groups（SCIM 同步 + 祖先链继承）
│   ├── ABAC 热管理         /abac/policy · /abac/mode · /abac/risk-profiles · /abac/classification
│   └── 矩阵动态化管理       /matrix/system-actions · /matrix/resource-role-actions · /matrix/risk-gate · /matrix/classification-allowed-roles · /matrix/classification-denied-actions · /matrix/reload
│   前端：admin-console/src/views/PermissionManagement.vue
│
├── 横切配套
│   ├── infrastructure/authz/cache.py + cache_invalidation.py   决策缓存与失效
│   ├── infrastructure/authz/delegation.py                      委托模式封装
│   ├── infrastructure/authz/audit.py                           授权审计
│   ├── infrastructure/authz/user_sync.py                       用户/组同步
│   ├── infrastructure/authz/token_revocation.py                令牌撤销
│   └── infrastructure/authz/skill_authz.py                     技能授权
│
└── 纵深防御（数据层，与授权互补）
    ├── PG RLS（10 张表 FORCE ROW LEVEL SECURITY，connection.py SET app.tenant_id）
    └── 审计哈希链（audit_logger.py chain_hash）
```