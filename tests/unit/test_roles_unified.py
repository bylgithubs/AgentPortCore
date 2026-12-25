"""统一角色体系测试 — 控制台(system) + 产品端(product) 共用一套角色定义."""
from __future__ import annotations

import pytest

from agentportcore.engine.domain.value_objects.roles import (
    ALL_ROLES,
    PRODUCT_ROLES,
    RESOURCE_ROLE_PERMISSIONS,
    SYSTEM_ACTION_ROLES,
    SYSTEM_ROLES,
    authorize_tenant,
    is_at_least,
    role_permissions,
    system_action_allowed,
    validate_role,
)


def test_system_and_product_roles_are_disjoint():
    """系统角色与产品角色不可重叠, 避免身份语义混淆."""
    assert SYSTEM_ROLES.isdisjoint(PRODUCT_ROLES)
    assert ALL_ROLES == SYSTEM_ROLES | PRODUCT_ROLES


def test_validate_role_accepts_all_valid_roles():
    for role in ALL_ROLES:
        validate_role(role)


def test_validate_role_rejects_invalid():
    with pytest.raises(ValueError):
        validate_role("god_mode")


def test_is_at_least_role_hierarchy():
    """角色层级: super_admin > ops > support > owner > member > viewer."""
    assert is_at_least("super_admin", "ops") is True
    assert is_at_least("super_admin", "support") is True
    assert is_at_least("ops", "support") is True
    assert is_at_least("support", "owner") is True
    assert is_at_least("owner", "member") is True
    assert is_at_least("member", "viewer") is True
    assert is_at_least("viewer", "viewer") is True

    assert is_at_least("viewer", "member") is False
    assert is_at_least("member", "owner") is False
    assert is_at_least("support", "ops") is False
    assert is_at_least("ops", "super_admin") is False


def test_system_action_matrix_covers_all_system_actions():
    """SYSTEM_ACTION_ROLES 必须包含所有控制台系统级动作."""
    expected_actions = {
        "system:manage", "system:view",
        "user:manage", "user:view",
        "tenant:manage", "tenant:view",
        "billing:manage", "billing:view",
        "audit:view", "metrics:view",
        "config:manage",
    }
    assert set(SYSTEM_ACTION_ROLES.keys()) == expected_actions


def test_super_admin_can_all_system_actions():
    """super_admin 拥有所有系统级动作权限."""
    for action in SYSTEM_ACTION_ROLES:
        assert system_action_allowed(action, "super_admin") is True


def test_support_has_limited_system_actions():
    """support 有审计/账单/用户/系统查看权限, 但无管理权限."""
    assert system_action_allowed("audit:view", "support") is True
    assert system_action_allowed("billing:view", "support") is True
    assert system_action_allowed("user:view", "support") is True
    assert system_action_allowed("system:view", "support") is True
    assert system_action_allowed("user:manage", "support") is False
    assert system_action_allowed("tenant:manage", "support") is False
    assert system_action_allowed("config:manage", "support") is False
    assert system_action_allowed("metrics:view", "support") is False


def test_product_roles_have_no_system_access():
    """产品端角色(owner/member/viewer)无任何系统级动作权限."""
    for role in PRODUCT_ROLES:
        for action in SYSTEM_ACTION_ROLES:
            assert system_action_allowed(action, role) is False


def test_resource_role_permissions_cover_all_roles():
    """资源级角色权限矩阵 default 子矩阵必须覆盖所有产品端角色."""
    assert set(RESOURCE_ROLE_PERMISSIONS["default"].keys()) == PRODUCT_ROLES


def test_owner_has_full_resource_permissions():
    """owner 拥有资源的全部权限: read/write/delete/share/manage."""
    owner_perms = RESOURCE_ROLE_PERMISSIONS["default"]["owner"]
    assert owner_perms >= {"read", "write", "delete", "share", "manage"}


def test_viewer_can_only_read():
    """viewer 只有 read 权限."""
    assert RESOURCE_ROLE_PERMISSIONS["default"]["viewer"] == {"read"}


def test_editor_like_member_has_read_write():
    """member 角色拥有 read + write."""
    member_perms = RESOURCE_ROLE_PERMISSIONS["default"]["member"]
    assert "read" in member_perms
    assert "write" in member_perms
    assert "delete" not in member_perms


# ── P2: 矩阵单一声明源 + 跨模块对齐 ─────────────────────────────
def test_matrix_single_source_of_truth():
    """roles.py 是矩阵唯一声明源; schema 仅 re-export, 杜绝双份拷贝漂移."""
    from agentportcore.engine.infrastructure.authz import schema as authz_schema

    assert authz_schema.RESOURCE_ROLE_PERMISSIONS is RESOURCE_ROLE_PERMISSIONS
    assert authz_schema.role_permissions is role_permissions


def test_all_resource_submatrices_cover_product_roles():
    """每个资源类型子矩阵都必须覆盖全部产品端角色 (含空集)."""
    for resource_type, matrix in RESOURCE_ROLE_PERMISSIONS.items():
        assert set(matrix.keys()) == PRODUCT_ROLES, f"{resource_type} 子矩阵角色不完整"


def test_role_permissions_fallback_and_unknown_role():
    """未知资源回退 default; 未知角色返回空集; 显式资源矩阵优先."""
    default_owner = RESOURCE_ROLE_PERMISSIONS["default"]["owner"]
    assert role_permissions("kb", "owner") == default_owner
    assert role_permissions("nonexistent", "owner") == default_owner
    assert role_permissions("tool", "owner") == frozenset({"invoke", "manage", "share"})
    assert role_permissions("tool", "god_mode") == frozenset()


# ── P1: authorize_tenant 共享纯函数 (PG 适配器与 authz-service 共用) ──
def test_authorize_tenant_empty_role_denied():
    assert authorize_tenant("", "t1", "t1", "audit:view") is False
    assert authorize_tenant(None, "t1", "t1", "audit:view") is False  # type: ignore[arg-type]


def test_authorize_tenant_system_role_cross_tenant_allowed():
    """系统角色 (support 及以上) 可跨租户访问."""
    assert authorize_tenant("support", "t1", "t2", "audit:view") is True
    assert authorize_tenant("ops", "t1", "t2", "user:manage") is True
    assert authorize_tenant("super_admin", "t1", "t2", "system:manage") is True


def test_authorize_tenant_product_role_cross_tenant_denied():
    """产品角色仅限本租户, 跨租户一律拒绝."""
    assert authorize_tenant("owner", "t1", "t2", "read") is False
    assert authorize_tenant("member", "t1", "t2", "read") is False


def test_authorize_tenant_product_role_same_tenant_action_gated():
    """产品角色同租户时, 仍受 system_action_allowed 动作矩阵约束."""
    assert authorize_tenant("owner", "t1", "t1", "audit:view") is False
    assert authorize_tenant("owner", "t1", "t1", "nonexistent_action") is False


def test_authorize_tenant_matches_is_at_least_support_boundary():
    """support 是跨租户门槛: owner/member/viewer 不可跨租户, support/ops/super_admin 可."""
    for cross_allowed in ("support", "ops", "super_admin"):
        assert authorize_tenant(cross_allowed, "t1", "t2", "audit:view") is True
    for cross_denied in ("owner", "member", "viewer"):
        assert authorize_tenant(cross_denied, "t1", "t2", "read") is False