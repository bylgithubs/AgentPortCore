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
    allowed = SYSTEM_ACTION_ROLES.get(action)
    if allowed is None:
        return False
    return role in allowed


# ── 资源级角色权限矩阵 (resource_type=kb/project/agent_instance) ──
RESOURCE_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ROLE_OWNER: frozenset({"read", "write", "delete", "share", "manage"}),
    ROLE_MEMBER: frozenset({"read", "write"}),
    ROLE_VIEWER: frozenset({"read"}),
}


def resource_role_allows(role: str, action: str) -> bool:
    return action in RESOURCE_ROLE_PERMISSIONS.get(role or ROLE_VIEWER, frozenset())


def validate_role(role: str) -> str:
    if role not in ALL_ROLES:
        raise ValueError(f"invalid role: {role}, must be one of {sorted(ALL_ROLES)}")
    return role
