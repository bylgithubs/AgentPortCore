"""权限矩阵配置的内存缓存单例 (表为配置源, 判定走内存, 代码常量兜底).

矩阵动态化的核心:
  - 5 张配置表 (authz_system_action_roles / authz_resource_role_actions /
    authz_risk_gate_rules / authz_classification_allowed_roles /
    authz_classification_denied_actions) 是配置的唯一真源;
  - 本单例在启动时一次性加载到内存, 判定函数 (system_action_allowed /
    role_permissions / abac_risk_gate) 以零 IO 方式同步读取内存;
  - 表为空 / DB 不可用 / 加载失败时, getter 返回 None, 调用方回退 roles.py
    中的代码常量, 保证 fail-close (不放宽) 与本地无库可跑;
  - 管理接口写表后调用 refresh() 重载本实例, 并通过 Redis Pub/Sub 广播让
    其他实例同步刷新 (复用 AUTHZ_INVALIDATE_CHANNEL, payload="matrix").

注意: 矩阵4 (resource_role_actions) 在 SpiceDB 模式下不参与判定 (角色→动作翻译
由 SPICEDB_SCHEMA 完成), 本表仅供 PG 适配器使用; 变更本表须同步评估 schema.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from loguru import logger

from .cache_invalidation import AUTHZ_INVALIDATE_CHANNEL

# 兜底自动刷新间隔 (秒): 防止表被外部直接修改 (未走管理接口) 导致缓存长期陈旧.
# 仅作为兜底; 正常变更走管理接口 → refresh + pubsub, 不会等满 TTL.
_MATRIX_TTL_SECONDS = 600

_matrix_payload = "matrix"

_listener_task: asyncio.Task[Any] | None = None


class AuthzMatrixStore:
    """权限矩阵内存缓存单例.

    所有 getter 均为同步方法, 仅读内存; 加载/刷新为异步, 由 startup 与管理接口触发.
    """

    def __init__(self) -> None:
        # action -> frozenset[role]  (矩阵2)
        self._system_actions: dict[str, frozenset[str]] | None = None
        # (resource_type, role) -> frozenset[action]  (矩阵4)
        self._resource_role_actions: dict[tuple[str, str], frozenset[str]] | None = None
        # risk_level -> frozenset[action]  (矩阵7)
        self._risk_gate: dict[str, frozenset[str]] | None = None
        # classification -> frozenset[role]  (矩阵8a: 该密级及以上允许访问的角色)
        self._classification_allowed_roles: dict[str, frozenset[str]] | None = None
        # classification -> frozenset[action]  (矩阵8b: 该密级及以上禁止的动作)
        self._classification_denied_actions: dict[str, frozenset[str]] | None = None
        self._loaded_at: float = 0.0
        self._lock = asyncio.Lock()

    # ── 同步 getter (判定热路径, 零 IO) ─────────────────────────
    # 语义约定:
    #   未加载 (表全空 / DB 不可用 / 尚未 refresh) → 返回 None, 调用方回退代码常量;
    #   已加载 → 以表为全量真源, 键缺失返回空 frozenset (表示该键无授权/无约束).
    def get_system_action_roles(self, action: str) -> frozenset[str] | None:
        if not self.is_loaded():
            return None
        return self._system_actions.get(action, frozenset())

    def get_resource_role_actions(self, resource_type: str, role: str) -> frozenset[str] | None:
        if not self.is_loaded():
            return None
        key = (resource_type, role)
        if key in self._resource_role_actions:
            # 该 (资源类型, 角色) 已在表中显式配置 → 取表值 (即使为空集也尊重, 如 tool/viewer)
            return self._resource_role_actions[key]
        # 该资源类型未在表中配置 → 回退 default 行, 与代码常量路径
        # (未知资源类型 → RESOURCE_ROLE_PERMISSIONS["default"]) 行为保持一致
        return self._resource_role_actions.get(("default", role), frozenset())

    def get_risk_gate_actions(self, risk_level: str) -> frozenset[str] | None:
        if not self.is_loaded():
            return None
        return self._risk_gate.get(risk_level, frozenset())

    def get_classification_allowed_roles(self, classification: str) -> frozenset[str] | None:
        if not self.is_loaded():
            return None
        return self._classification_allowed_roles.get(classification, frozenset())

    def get_classification_denied_actions(self, classification: str) -> frozenset[str] | None:
        if not self.is_loaded():
            return None
        return self._classification_denied_actions.get(classification, frozenset())

    def is_loaded(self) -> bool:
        return self._system_actions is not None

    def snapshot(self) -> dict[str, dict[str, list[str]]] | None:
        """导出当前内存快照 (只读), 供管理接口展示; 未加载返回 None."""
        if not self.is_loaded():
            return None
        system_actions = self._system_actions or {}
        resource_role_actions = self._resource_role_actions or {}
        risk_gate = self._risk_gate or {}
        allowed_roles = self._classification_allowed_roles or {}
        denied_actions = self._classification_denied_actions or {}
        return {
            "system_actions": {k: sorted(v) for k, v in system_actions.items()},
            "resource_role_actions": {
                f"{rt}:{role}": sorted(v) for (rt, role), v in resource_role_actions.items()
            },
            "risk_gate": {k: sorted(v) for k, v in risk_gate.items()},
            "classification_allowed_roles": {k: sorted(v) for k, v in allowed_roles.items()},
            "classification_denied_actions": {k: sorted(v) for k, v in denied_actions.items()},
        }

    # ── 异步加载 / 刷新 ─────────────────────────────────────────
    async def ensure_loaded(self) -> None:
        """若未加载或超过 TTL, 触发一次刷新 (失败不影响调用方, getter 会回退常量)."""
        if self.is_loaded() and (time.time() - self._loaded_at) < _MATRIX_TTL_SECONDS:
            return
        await self.refresh()

    async def refresh(self) -> None:
        """从 DB 全量重载 5 张矩阵配置表到内存. 任一表加载异常时仅记日志, 不抛异常.

        采用"先构建新快照再原子替换"策略, 避免刷新过程中判定读到半新半旧数据.
        """
        async with self._lock:
            system_actions: dict[str, set[str]] = {}
            resource_role_actions: dict[tuple[str, str], set[str]] = {}
            risk_gate: dict[str, set[str]] = {}
            allowed_roles: dict[str, set[str]] = {}
            denied_actions: dict[str, set[str]] = {}
            try:
                from agentportcore.engine.infrastructure.postgres.database import db_manager
                from agentportcore.engine.infrastructure.postgres.models import (
                    AuthzClassificationAllowedRole,
                    AuthzClassificationDeniedAction,
                    AuthzResourceRoleAction,
                    AuthzRiskGateRule,
                    AuthzSystemActionRole,
                )
                from sqlalchemy import select

                async with db_manager.read_session() as db:
                    rows = (await db.execute(select(AuthzSystemActionRole))).scalars().all()
                    for r in rows:
                        system_actions.setdefault(r.action, set()).add(r.role)

                    rows = (await db.execute(select(AuthzResourceRoleAction))).scalars().all()
                    for r in rows:
                        resource_role_actions.setdefault((r.resource_type, r.role), set()).add(r.action)

                    rows = (await db.execute(select(AuthzRiskGateRule))).scalars().all()
                    for r in rows:
                        risk_gate.setdefault(r.risk_level, set()).add(r.action)

                    rows = (await db.execute(select(AuthzClassificationAllowedRole))).scalars().all()
                    for r in rows:
                        allowed_roles.setdefault(r.classification, set()).add(r.role)

                    rows = (await db.execute(select(AuthzClassificationDeniedAction))).scalars().all()
                    for r in rows:
                        denied_actions.setdefault(r.classification, set()).add(r.action)
            except Exception as exc:
                logger.warning(f"[authz] matrix store refresh failed, keep using fallback constants: {exc}")
                return

            # 保护: 5 张表全空 (迁移未跑 / 未初始化) 时不标记已加载, 保持 None 以回退常量,
            # 避免空表导致全量拒绝锁死系统. 只要任一表有数据即视为已初始化.
            total_rows = (
                len(system_actions) + len(resource_role_actions)
                + len(risk_gate) + len(allowed_roles) + len(denied_actions)
            )
            if total_rows == 0:
                logger.debug("[authz] matrix tables empty, keep using fallback constants (not initialized)")
                return

            # 原子替换 (转 frozenset 防外部篡改)
            self._system_actions = {k: frozenset(v) for k, v in system_actions.items()}
            self._resource_role_actions = {k: frozenset(v) for k, v in resource_role_actions.items()}
            self._risk_gate = {k: frozenset(v) for k, v in risk_gate.items()}
            self._classification_allowed_roles = {k: frozenset(v) for k, v in allowed_roles.items()}
            self._classification_denied_actions = {k: frozenset(v) for k, v in denied_actions.items()}
            self._loaded_at = time.time()
            logger.debug(
                "[authz] matrix store refreshed: "
                f"system_actions={len(self._system_actions)} "
                f"resource_role_actions={len(self._resource_role_actions)} "
                f"risk_gate={len(self._risk_gate)} "
                f"classification_allowed_roles={len(self._classification_allowed_roles)} "
                f"classification_denied_actions={len(self._classification_denied_actions)}"
            )


matrix_store = AuthzMatrixStore()


async def broadcast_matrix_invalidation() -> None:
    """矩阵配置变更后广播, 使所有实例重载矩阵缓存 (复用 authz 失效 channel, payload=matrix)."""
    from agentportcore.engine.infrastructure.cache import cache_publish

    try:
        await cache_publish(AUTHZ_INVALIDATE_CHANNEL, _matrix_payload)
    except Exception as exc:
        logger.debug(f"[authz] publish matrix invalidation failed: {exc}")


async def start_matrix_refresh_listener() -> None:
    """订阅失效 channel, 收到 matrix 载荷时刷新本实例矩阵缓存 (幂等, 单任务)."""
    global _listener_task
    if _listener_task is not None and not _listener_task.done():
        return

    from agentportcore.engine.infrastructure.cache import get_redis

    try:
        r = await get_redis()
    except Exception as exc:
        logger.debug(f"[authz] matrix refresh listener skipped (redis unavailable): {exc}")
        return
    if r is None:
        logger.debug("[authz] redis unavailable, skip matrix refresh listener")
        return

    async def _listen_loop() -> None:
        pubsub = r.pubsub()
        await pubsub.subscribe(AUTHZ_INVALIDATE_CHANNEL)
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            data = message.get("data")
            if isinstance(data, bytes):
                data = data.decode()
            if data != _matrix_payload:
                continue
            try:
                await matrix_store.refresh()
                logger.debug("[authz] matrix store refreshed via pubsub")
            except Exception as exc:
                logger.debug(f"[authz] matrix pubsub refresh failed: {exc}")

    async def _ttl_loop() -> None:
        # 兜底: 防止表被外部直接修改 (未走管理接口) 导致缓存长期陈旧.
        # ensure_loaded 内部按 TTL 判断是否真正刷新, 正常情况下不会产生无谓 IO.
        while True:
            await asyncio.sleep(_MATRIX_TTL_SECONDS)
            try:
                await matrix_store.ensure_loaded()
            except Exception as exc:
                logger.debug(f"[authz] matrix ttl refresh failed: {exc}")

    async def _runner() -> None:
        try:
            await asyncio.gather(_listen_loop(), _ttl_loop())
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug(f"[authz] matrix refresh listener stopped: {exc}")

    _listener_task = asyncio.create_task(_runner())
    logger.info(
        f"[authz] matrix refresh Pub/Sub listener + TTL({_MATRIX_TTL_SECONDS}s) loop started"
    )


def reset_matrix_listener_state() -> None:
    """重置订阅任务状态 (仅测试用)."""
    global _listener_task
    _listener_task = None