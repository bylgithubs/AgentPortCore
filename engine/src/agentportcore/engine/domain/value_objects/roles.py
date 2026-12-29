"""角色与权限矩阵定义.

统一控制台 + 产品端的角色体系:
  - 控制台角色 (system-level): super_admin / ops / support
  - 产品端角色 (tenant-level): owner / member / viewer

users.role 字段存储全局身份, 具体资源权限由 resource_permissions 表控制.
"""
from __future__ import annotations

from typing import Final

# ── 控制台角色 (跨租户, 系统级) ──────────────────────────────
ROLE_SUPER_ADMIN: Final[str] = "super_admin"
ROLE_OPS: Final[str] = "ops"
ROLE_SUPPORT: Final[str] = "support"

# ── 产品端角色 (租户内) ──────────────────────────────────────
ROLE_OWNER: Final[str] = "owner"
ROLE_MEMBER: Final[str] = "member"
ROLE_VIEWER: Final[str] = "viewer"

SYSTEM_ROLES: frozenset[str] = frozenset({ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT})
PRODUCT_ROLES: frozenset[str] = frozenset({ROLE_OWNER, ROLE_MEMBER, ROLE_VIEWER})
ALL_ROLES: frozenset[str] = SYSTEM_ROLES | PRODUCT_ROLES

DEFAULT_ROLE: Final[str] = ROLE_MEMBER

# ── 角色层级 (用于权限继承判断) ──────────────────────────────
ROLE_RANK: dict[str, int] = {
    ROLE_SUPER_ADMIN: 100,
    ROLE_OPS: 80,
    ROLE_SUPPORT: 60,
    ROLE_OWNER: 50,
    ROLE_MEMBER: 20,
    ROLE_VIEWER: 10,
}


def role_rank(role: str) -> int:
    return ROLE_RANK.get(role, 0)


def is_system_role(role: str) -> bool:
    return role in SYSTEM_ROLES


def is_at_least(role: str, required: str) -> bool:
    """判断 role 的层级是否 >= required."""
    return role_rank(role) >= role_rank(required)


# ── 控制台功能权限矩阵 (resource_type=system) ────────────────
# system 资源的 action → 允许的角色集合
SYSTEM_ACTION_ROLES: dict[str, frozenset[str]] = {
    "system:manage": frozenset({ROLE_SUPER_ADMIN}),
    "system:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT}),
    "user:manage": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS}),
    "user:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT}),
    "tenant:manage": frozenset({ROLE_SUPER_ADMIN}),
    "tenant:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS}),
    "billing:manage": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS}),
    "billing:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT}),
    "audit:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT}),
    "metrics:view": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS}),
    "config:manage": frozenset({ROLE_SUPER_ADMIN, ROLE_OPS}),
}


def system_action_allowed(action: str, role: str) -> bool:
    if not action or not role:
        return False
    # 矩阵动态化: 表为全量真源, 未加载 (表全空/DB 不可用) 时回退代码常量, 不放宽.
    try:
        from ...infrastructure.authz.matrix_store import matrix_store

        allowed = matrix_store.get_system_action_roles(action)
    except Exception:
        allowed = None
    if allowed is None:
        allowed = SYSTEM_ACTION_ROLES.get(action, frozenset())
    return role in allowed


def authorize_tenant(
    user_role: str, user_tenant_id: str, target_tenant_id: str, action: str
) -> bool:
    """租户级 RBAC 判定 (system / tenant 资源): 系统角色可跨租户, 产品角色仅限本租户.

    纯函数, 仅依赖角色矩阵; 身份 (role / tenant_id) 由调用方解析后传入,
    PG 适配器查 DB 解析、authz-service 经 user_resolver 解析, 判定逻辑仅此一份.
    """
    if not user_role:
        return False
    if is_at_least(user_role, ROLE_SUPPORT):
        return system_action_allowed(action, user_role)
    if user_tenant_id != target_tenant_id:
        return False
    return system_action_allowed(action, user_role)


# ── 资源级角色 → 动作矩阵 (resource_type → role → 动作集) ──────────
# 全体系唯一声明源 (single source of truth): ReBAC 角色翻译 (各适配器经
# role_permissions 读取) 与展示层 /meta 元数据均从此处取值; schema 模块仅 re-export,
# 不再维护第二份拷贝, 杜绝双处漂移.
RESOURCE_ROLE_PERMISSIONS: dict[str, dict[str, frozenset[str]]] = {
    "default": {
        ROLE_OWNER: frozenset({"read", "write", "delete", "share", "manage"}),
        ROLE_MEMBER: frozenset({"read", "write"}),
        ROLE_VIEWER: frozenset({"read"}),
    },
    "tool": {
        ROLE_OWNER: frozenset({"invoke", "manage", "share"}),
        ROLE_MEMBER: frozenset({"invoke"}),
        ROLE_VIEWER: frozenset(),
    },
    "skill": {
        ROLE_OWNER: frozenset({"invoke", "manage", "share"}),
        ROLE_MEMBER: frozenset({"invoke"}),
        ROLE_VIEWER: frozenset(),
    },
    "sandbox": {
        ROLE_OWNER: frozenset({"execute", "manage"}),
        ROLE_MEMBER: frozenset({"execute"}),
        ROLE_VIEWER: frozenset(),
    },
    "mcp": {
        ROLE_OWNER: frozenset({"invoke", "manage"}),
        ROLE_MEMBER: frozenset({"invoke"}),
        ROLE_VIEWER: frozenset(),
    },
    "minio": {
        ROLE_OWNER: frozenset({"read", "write", "manage", "share"}),
        ROLE_MEMBER: frozenset({"read"}),
        ROLE_VIEWER: frozenset(),
    },
}

# ── ABAC 收紧门兜底常量 (矩阵7/8 未加载时回退; 表为全量真源) ──
# 矩阵7: 风险等级 → 被收紧 (禁止) 的动作集
RISK_GATE_ELEVATED_ACTIONS: Final[frozenset[str]] = frozenset({"delete", "manage", "share"})
RISK_GATE_HIGH_ACTIONS: Final[frozenset[str]] = frozenset(
    {"delete", "manage", "share", "sandbox_execute", "write_mcp", "write", "invoke"}
)
# 矩阵8a: 密级 → 允许访问的角色集 (restricted 及以上)
CLASSIFICATION_RESTRICTED_ALLOWED_ROLES: Final[frozenset[str]] = frozenset(
    {ROLE_SUPER_ADMIN, ROLE_OPS, ROLE_SUPPORT}
)
# 矩阵8b: 密级 → 禁止的动作集 (confidential 及以上)
CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS: Final[frozenset[str]] = frozenset(
    {"write", "delete", "manage", "share", "download"}
)


def role_permissions(resource_type: str, role: str) -> frozenset[str]:
    """resource_type 命中则取该资源矩阵, 否则回退 default; 未知角色返回空集.

    矩阵动态化: 表为全量真源 (PG 适配器), 未加载时回退代码常量.
    SpiceDB 模式下角色→动作翻译由 SPICEDB_SCHEMA 完成, 不依赖本表.
    """
    if not resource_type:
        return frozenset()
    role = role or ROLE_VIEWER
    try:
        from ...infrastructure.authz.matrix_store import matrix_store

        perms = matrix_store.get_resource_role_actions(resource_type, role)
    except Exception:
        perms = None
    if perms is not None:
        return perms
    matrix = RESOURCE_ROLE_PERMISSIONS.get(resource_type) or RESOURCE_ROLE_PERMISSIONS["default"]
    return matrix.get(role, frozenset())


def validate_role(role: str) -> str:
    if role not in ALL_ROLES:
        raise ValueError(f"invalid role: {role}, must be one of {sorted(ALL_ROLES)}")
    return role