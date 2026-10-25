"""CoreFacadePort 默认绑定实现 — 稳定域唯一对外 Port 组 Facade。

DCHA 硬边界关键：Layer 2 Application 和 Layer 1 动态域，
只能通过此 Facade Port 组访问稳定域，禁止直连稳定域内部 Service。
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from agentportcore.engine.domain.stable.services.agent_market import AgentMarket
from agentportcore.engine.domain.stable.services.governance import GovernanceEngine
from agentportcore.engine.domain.stable.services.manifest import ManifestComputer
from agentportcore.engine.domain.stable.services.manifest_loader import load_agent_manifest_yaml, load_all_agent_manifests
from agentportcore.engine.domain.stable.services.token_governor import TokenBudget, TokenGovernor
from agentportcore.engine.domain.stable.ports.core_facade import (
    ConsistencyPort,
    CoreFacadePort,
    DataModelPort,
    EngineServicePort,
    PermissionPort,
    QuotaPort,
    ToolRiskPort,
)


class _PermissionAdapter(PermissionPort):
    ROLE_PERMISSIONS: dict[str, set[str]] = {
        "admin": {"*"},
        "agent": {"read_*", "run_*", "write_*"},
        "user": {"read_*", "run_*"},
        "guest": {"read_*"},
    }
    RESOURCE_CLASS: dict[str, str] = {
        "user_db": "sensitive",
        "cost_data": "sensitive",
        "kb": "standard",
        "knowledge": "standard",
        "sandbox": "standard",
        "app_sandbox": "standard",
        "public": "public",
        "system": "system",
        "config": "system",
    }
    ROLE_RESOURCE_MATRIX: dict[str, set[str]] = {
        "admin": {"sensitive", "standard", "public", "system"},
        "agent": {"standard", "public"},
        "user": {"standard", "public"},
        "guest": {"public"},
    }
    SUBJECT_ROLE_MAP: dict[str, str] = {}

    def __init__(self, governance: GovernanceEngine) -> None:
        self._governance = governance

    def set_role(self, subject: str, role: str) -> None:
        self.SUBJECT_ROLE_MAP[subject] = role

    def _role_allows(self, role: str, action: str) -> bool:
        perms = self.ROLE_PERMISSIONS.get(role, self.ROLE_PERMISSIONS["guest"])
        if "*" in perms:
            return True
        action_lower = action.lower()
        action_prefix = action_lower.split("_")[0] if "_" in action_lower else action_lower
        for p in perms:
            p_lower = p.lower()
            if p_lower == "*":
                return True
            if p_lower.endswith("*"):
                prefix = p_lower[:-1].rstrip("_")
                if action_lower.startswith(prefix) or action_prefix == prefix:
                    return True
            if p_lower == action_lower:
                return True
        return False

    def _resource_allowed(self, role: str, resource: str) -> bool:
        res_key = resource.lower().split("/")[0].split(":")[0] if resource else ""
        res_class = self.RESOURCE_CLASS.get(res_key, "standard")
        allowed = self.ROLE_RESOURCE_MATRIX.get(role, set())
        return res_class in allowed

    def check(self, subject: str, action: str, resource: str) -> bool:
        role = self.SUBJECT_ROLE_MAP.get(subject, "agent")
        if not self._role_allows(role, action):
            return False
        if not self._resource_allowed(role, resource):
            return False
        risk = self._governance.assess_tool(action)
        return not (risk.requires_approval and role not in ("admin",))


class _QuotaAdapter(QuotaPort):
    DAILY_CALL_LIMIT = 5000
    MAX_CONCURRENCY = 10
    MAX_EXECUTION_S = 600.0

    def __init__(self, token_governor: TokenGovernor, clock: Any | None = None) -> None:
        self._governor = token_governor
        from agentportcore.engine.domain.stable.ports.clock import make_system_clock

        self._clock = clock if clock is not None else make_system_clock()
        self._agent_quotas: dict[str, TokenBudget] = {}
        self._daily_calls: dict[str, list[float]] = defaultdict(list)
        self._current_concurrency: dict[str, int] = defaultdict(int)
        self._execution_times: dict[str, list[float]] = defaultdict(list)

    def _budget_for(self, agent_slug: str) -> TokenBudget:
        if agent_slug not in self._agent_quotas:
            self._agent_quotas[agent_slug] = TokenBudget(total=100000)
        return self._agent_quotas[agent_slug]

    def _prune_expired(self, agent_slug: str) -> None:
        now = self._clock.now()
        self._daily_calls[agent_slug] = [t for t in self._daily_calls[agent_slug] if now - t < 86400]
        self._execution_times[agent_slug] = [t for t in self._execution_times[agent_slug] if now - t < 86400]

    async def check(self, agent_slug: str, cost: int = 1) -> bool:
        budget = self._budget_for(agent_slug)
        return not budget.would_exceed(agent_slug, cost)

    async def consume(self, agent_slug: str, cost: int = 1) -> None:
        budget = self._budget_for(agent_slug)
        budget.consume(agent_slug, cost)

    async def check_multi_dimension(
        self,
        agent_slug: str,
        *,
        tokens: int = 0,
        calls: int = 1,
        duration_s: float = 0.0,
        concurrency: int = 1,
    ) -> dict[str, bool]:
        self._prune_expired(agent_slug)
        budget_ok = await self.check(agent_slug, tokens) if tokens > 0 else True
        daily_ok = len(self._daily_calls[agent_slug]) + calls <= self.DAILY_CALL_LIMIT
        concurrency_ok = self._current_concurrency[agent_slug] + concurrency <= self.MAX_CONCURRENCY
        duration_ok = duration_s <= self.MAX_EXECUTION_S
        if daily_ok:
            now = self._clock.now()
            self._daily_calls[agent_slug].extend([now] * calls)
        return {
            "tokens": budget_ok,
            "daily_calls": daily_ok,
            "concurrency": concurrency_ok,
            "execution_time": duration_ok,
            "overall": budget_ok and daily_ok and concurrency_ok and duration_ok,
        }

    async def get_status(self, agent_slug: str) -> dict[str, Any]:
        self._prune_expired(agent_slug)
        budget = self._budget_for(agent_slug)
        return {
            "tokens_used": budget.used,
            "tokens_total": budget.total,
            "tokens_remaining": budget.total - budget.used,
            "daily_calls_24h": len(self._daily_calls[agent_slug]),
            "daily_calls_limit": self.DAILY_CALL_LIMIT,
            "current_concurrency": self._current_concurrency[agent_slug],
            "max_concurrency": self.MAX_CONCURRENCY,
            "recent_execution_count": len(self._execution_times[agent_slug]),
        }


class _ConsistencyAdapter(ConsistencyPort):
    def __init__(self) -> None:
        self._leases: dict[str, tuple[str, float]] = {}

    async def acquire_lease(self, resource: str, holder: str, ttl: float) -> bool:
        if resource in self._leases:
            existing_holder, expiry = self._leases[resource]
            if existing_holder != holder:
                return False
        self._leases[resource] = (holder, ttl)
        return True

    async def release_lease(self, resource: str, holder: str) -> None:
        if resource in self._leases:
            existing_holder, _ = self._leases[resource]
            if existing_holder == holder:
                del self._leases[resource]


class _DataModelAdapter(DataModelPort):
    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}

    def _model_store(self, model: str) -> dict[str, Any]:
        return self._store.setdefault(model, {})

    async def get(self, model: str, key: str) -> Any:
        if model == "agent_manifest":
            try:
                return load_agent_manifest_yaml(key)
            except (FileNotFoundError, Exception):
                return None
        return self._model_store(model).get(key)

    async def save(self, model: str, key: str, data: Any) -> None:
        self._model_store(model)[key] = data

    async def delete(self, model: str, key: str) -> bool:
        store = self._model_store(model)
        if key in store:
            del store[key]
            return True
        return False

    async def list(self, model: str, limit: int = 50) -> list[Any]:
        return list(self._model_store(model).values())[:limit]

    async def query(self, model: str, filter_expr: dict[str, Any] | None = None) -> list[Any]:
        store = self._model_store(model)
        if not filter_expr:
            return list(store.values())
        results: list[Any] = []
        for item in store.values():
            if isinstance(item, dict):
                if all(item.get(k) == v for k, v in filter_expr.items()):
                    results.append(item)
        return results


class _EngineServiceAdapter(EngineServicePort):
    def __init__(self, agent_market: AgentMarket) -> None:
        self._market = agent_market

    async def route(self, engine_type: str, **kwargs: Any) -> Any:
        if engine_type == "agent":
            slug = kwargs.get("agent_slug", "")
            return self._market.find(slug)
        if engine_type == "all_agents":
            return load_all_agent_manifests()
        return None


class _ToolRiskAdapter(ToolRiskPort):
    def __init__(self, governance: GovernanceEngine) -> None:
        self._governance = governance

    def assess_tool(self, tool_name: str, tool_args: dict | None = None) -> Any:
        return self._governance.assess_tool(tool_name, tool_args)


class CoreFacade(CoreFacadePort):
    """稳定域唯一对外 Port 组 Facade 默认实现。"""

    def __init__(
        self,
        governance: GovernanceEngine | None = None,
        token_governor: TokenGovernor | None = None,
        agent_market: AgentMarket | None = None,
        clock: Any | None = None,
    ) -> None:
        g = governance or GovernanceEngine()
        tg = token_governor or TokenGovernor()
        am = agent_market or AgentMarket()

        self._permission = _PermissionAdapter(g)
        self._quota = _QuotaAdapter(tg, clock=clock)
        self._consistency = _ConsistencyAdapter()
        self._data_model = _DataModelAdapter()
        self._engine_service = _EngineServiceAdapter(am)
        self._tool_risk = _ToolRiskAdapter(g)

    @property
    def permission(self) -> PermissionPort:
        return self._permission

    @property
    def quota(self) -> QuotaPort:
        return self._quota

    @property
    def consistency(self) -> ConsistencyPort:
        return self._consistency

    @property
    def data_model(self) -> DataModelPort:
        return self._data_model

    @property
    def engine_service(self) -> EngineServicePort:
        return self._engine_service

    @property
    def tool_risk(self) -> ToolRiskPort:
        return self._tool_risk


_core_facade_singleton: CoreFacade | None = None


def get_core_facade() -> CoreFacade:
    global _core_facade_singleton
    if _core_facade_singleton is None:
        _core_facade_singleton = CoreFacade()
    return _core_facade_singleton


__all__ = [
    "CoreFacade",
    "get_core_facade",
]