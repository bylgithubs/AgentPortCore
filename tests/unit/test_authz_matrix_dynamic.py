"""权限矩阵动态化测试 — 表为全量真源, 代码常量兜底 (纯内存, 无需 DB).

验证矩阵缓存 (AuthzMatrixStore) 的两条路径:
  1. 未加载 (表全空 / DB 不可用): 判定函数回退 roles.py / risk_profile.py 代码常量,
     行为与改造前完全一致 (不锁死, 不放宽).
  2. 已加载: 以表为全量真源, 命中键取表值, 键缺失返回空集 → 拒绝 (不与常量取并集).

通过直接设置 matrix_store 内部字段模拟"已加载", 避免依赖真实 DB.
"""
from __future__ import annotations

import pytest
from agentportcore.engine.domain.value_objects.roles import (
    CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS,
    CLASSIFICATION_RESTRICTED_ALLOWED_ROLES,
    RESOURCE_ROLE_PERMISSIONS,
    RISK_GATE_ELEVATED_ACTIONS,
    RISK_GATE_HIGH_ACTIONS,
    SYSTEM_ACTION_ROLES,
    role_permissions,
    system_action_allowed,
)
from agentportcore.engine.infrastructure.authz import risk_profile
from agentportcore.engine.infrastructure.authz.matrix_store import matrix_store


@pytest.fixture(autouse=True)
def _reset_matrix_store():
    """每个用例前保存并清空矩阵缓存, 用例后恢复, 防止跨用例污染."""
    saved = (
        matrix_store._system_actions,
        matrix_store._resource_role_actions,
        matrix_store._risk_gate,
        matrix_store._classification_allowed_roles,
        matrix_store._classification_denied_actions,
        matrix_store._loaded_at,
    )
    matrix_store._system_actions = None
    matrix_store._resource_role_actions = None
    matrix_store._risk_gate = None
    matrix_store._classification_allowed_roles = None
    matrix_store._classification_denied_actions = None
    matrix_store._loaded_at = 0.0
    yield
    (
        matrix_store._system_actions,
        matrix_store._resource_role_actions,
        matrix_store._risk_gate,
        matrix_store._classification_allowed_roles,
        matrix_store._classification_denied_actions,
        matrix_store._loaded_at,
    ) = saved


# ── 矩阵2: system_action_allowed ────────────────────────────────
def test_system_action_fallback_when_not_loaded():
    """未加载时回退代码常量: 行为与原 SYSTEM_ACTION_ROLES 一致."""
    assert matrix_store.is_loaded() is False
    assert matrix_store.snapshot() is None
    for action, roles in SYSTEM_ACTION_ROLES.items():
        for role in roles:
            assert system_action_allowed(action, role) is True
        assert system_action_allowed(action, "viewer") is False


def test_system_action_uses_table_when_loaded():
    """已加载时以表为全量真源, 覆盖代码常量."""
    matrix_store._system_actions = {"system:view": frozenset({"super_admin"})}
    assert matrix_store.is_loaded() is True
    assert system_action_allowed("system:view", "super_admin") is True
    # 表中只允许 super_admin, ops 即使在常量里也拒绝 (表是全量源, 不取并集)
    assert system_action_allowed("system:view", "ops") is False


def test_system_action_missing_key_denied_when_loaded():
    """已加载但键缺失 → 空集 → 拒绝 (表为全量真源, 不再回退常量)."""
    matrix_store._system_actions = {"system:view": frozenset({"super_admin"})}
    assert system_action_allowed("user:manage", "super_admin") is False


# ── 矩阵4: role_permissions ─────────────────────────────────────
def test_role_permissions_fallback_when_not_loaded():
    for rt, matrix in RESOURCE_ROLE_PERMISSIONS.items():
        for role, actions in matrix.items():
            assert role_permissions(rt, role) == actions


def test_role_permissions_uses_table_when_loaded():
    matrix_store._system_actions = {}  # 标记已加载
    matrix_store._resource_role_actions = {
        ("tool", "owner"): frozenset({"invoke", "manage"}),
        ("default", "owner"): frozenset({"read", "write"}),
    }
    assert role_permissions("tool", "owner") == frozenset({"invoke", "manage"})
    # tool/member 未在表中显式配置 → 回退 default/member; 表中也无 default/member → 空集
    assert role_permissions("tool", "member") == frozenset()
    # 未知资源类型 → 回退 default 行 (与代码常量路径一致)
    assert role_permissions("unknown_type", "owner") == frozenset({"read", "write"})


# ── 矩阵7: risk gate ────────────────────────────────────────────
def test_risk_gate_fallback_when_not_loaded():
    elevated = risk_profile._risk_gate_actions("elevated")
    high = risk_profile._risk_gate_actions("high")
    assert elevated == RISK_GATE_ELEVATED_ACTIONS
    assert high == RISK_GATE_HIGH_ACTIONS


def test_risk_gate_uses_table_when_loaded():
    matrix_store._system_actions = {}  # 标记已加载
    matrix_store._risk_gate = {"high": frozenset({"delete"})}
    assert risk_profile._risk_gate_actions("high") == frozenset({"delete"})
    assert risk_profile._risk_gate_actions("elevated") == frozenset()  # 键缺失 → 空集


# ── 矩阵8a/8b: classification (拆分为允许角色 / 禁止动作两张平铺表) ──
def test_classification_fallback_when_not_loaded():
    assert risk_profile._classification_allowed_roles(
        "restricted"
    ) == CLASSIFICATION_RESTRICTED_ALLOWED_ROLES
    assert risk_profile._classification_denied_actions(
        "confidential"
    ) == CLASSIFICATION_CONFIDENTIAL_DENIED_ACTIONS


def test_classification_uses_table_when_loaded():
    matrix_store._system_actions = {}  # 标记已加载
    matrix_store._classification_allowed_roles = {"restricted": frozenset({"super_admin"})}
    matrix_store._classification_denied_actions = {"confidential": frozenset({"write"})}
    assert risk_profile._classification_allowed_roles("restricted") == frozenset({"super_admin"})
    assert risk_profile._classification_denied_actions("confidential") == frozenset({"write"})
    # 键缺失 → 空集 (表为全量真源, 不回退常量)
    assert risk_profile._classification_allowed_roles("internal") == frozenset()
    assert risk_profile._classification_denied_actions("internal") == frozenset()


# ── snapshot 只读导出 ───────────────────────────────────────────
def test_snapshot_reflects_loaded_state():
    matrix_store._system_actions = {"system:view": frozenset({"ops", "super_admin"})}
    snap = matrix_store.snapshot()
    assert snap is not None
    assert snap["system_actions"]["system:view"] == ["ops", "super_admin"]


def test_snapshot_none_when_not_loaded():
    assert matrix_store.snapshot() is None


# ── 展示层一致性: _effective_* 取当前生效矩阵 (前端与判定对齐) ──
def test_effective_system_actions_fallback_when_not_loaded():
    """未加载时展示层回退代码常量, 与原 SYSTEM_ACTION_ROLES 完全一致."""
    from agentportcore.engine.server.routers.iam import _effective_system_actions

    eff = _effective_system_actions()
    assert set(eff.keys()) == set(SYSTEM_ACTION_ROLES.keys())
    for action, roles in SYSTEM_ACTION_ROLES.items():
        assert eff[action] == frozenset(roles)


def test_effective_system_actions_uses_table_when_loaded():
    """已加载时展示层取表: 表中新增动作会出现在展示列表, 表中删除的动作不再展示."""
    from agentportcore.engine.server.routers.iam import _effective_system_actions

    matrix_store._system_actions = {
        "system:view": frozenset({"super_admin"}),
        "matrix:smoke_test": frozenset({"ops"}),  # 代码常量中不存在的新动作
    }
    eff = _effective_system_actions()
    assert "matrix:smoke_test" in eff
    assert eff["matrix:smoke_test"] == frozenset({"ops"})
    # 代码常量里的 system:manage 若表中未配置, 展示层也不再包含 (表为全量源)
    assert "system:manage" not in eff


def test_effective_default_resource_permissions_uses_table_when_loaded():
    from agentportcore.engine.server.routers.iam import (
        _effective_default_resource_permissions,
    )

    matrix_store._system_actions = {}  # 标记已加载
    matrix_store._resource_role_actions = {
        ("default", "owner"): frozenset({"read"}),
        ("default", "viewer"): frozenset({"read"}),
        ("tool", "owner"): frozenset({"invoke"}),
    }
    eff = _effective_default_resource_permissions()
    assert set(eff.keys()) == {"owner", "viewer"}
    assert eff["owner"] == frozenset({"read"})
    # 非 default 行不混入 default 展示
    assert "tool" not in eff


# ── ensure_loaded: TTL 兜底刷新语义 ─────────────────────────────
def test_ensure_loaded_refreshes_when_not_loaded(monkeypatch):
    """未加载时 ensure_loaded 触发 refresh."""
    import asyncio

    calls = {"n": 0}

    async def _fake_refresh():
        calls["n"] += 1
        matrix_store._system_actions = {}

    monkeypatch.setattr(matrix_store, "refresh", _fake_refresh)
    asyncio.run(matrix_store.ensure_loaded())
    assert calls["n"] == 1


def test_ensure_loaded_skips_when_fresh(monkeypatch):
    """已加载且未过期时 ensure_loaded 不触发 refresh (避免无谓 IO)."""
    import asyncio
    import time

    calls = {"n": 0}

    async def _fake_refresh():
        calls["n"] += 1

    monkeypatch.setattr(matrix_store, "refresh", _fake_refresh)
    matrix_store._system_actions = {}
    matrix_store._loaded_at = time.time()  # 刚加载, 未过期
    asyncio.run(matrix_store.ensure_loaded())
    assert calls["n"] == 0