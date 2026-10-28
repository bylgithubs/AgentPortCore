"""Mock Port 实现 — 双核心六边形架构 (DCHA) Layer 1 领域核心的单元测试隔离层。

所有 Mock Port 实现满足 Core Domain Port Protocol，
但使用完全独立的内存状态（无 LangGraph / eval_engine / 真实存储依赖）。

用法：
    from agentportcore.engine.domain.mocks import MockPlanningPort, MockDynamicBundle
    bundle = MockDynamicBundle()
    # 注入到 Layer 2 应用门面层进行隔离测试
"""

from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.dynamic.ports.port_groups import (
    CollaborationPort,
    InterventionPort,
    PlanningPort,
    SemanticPort,
)
from agentportcore.engine.domain.stable.ports.core_facade import (
    ConsistencyPort,
    DataModelPort,
    EngineServicePort,
    PermissionPort,
    QuotaPort,
)


class MockPermissionPort(PermissionPort):
    def __init__(self, allow_all: bool = True) -> None:
        self.allow_all = allow_all
        self.calls: list[tuple[str, str, str]] = []

    def check(self, subject: str, action: str, resource: str) -> bool:
        self.calls.append((subject, action, resource))
        return self.allow_all


class MockQuotaPort(QuotaPort):
    def __init__(self, initial_budget: int = 100000) -> None:
        self.balances: dict[str, int] = {}
        self.budget = initial_budget
        self.consumed: list[tuple[str, int]] = []

    async def check(self, agent_slug: str, cost: int = 1) -> bool:
        used = self.balances.get(agent_slug, 0)
        return (used + cost) <= self.budget

    async def consume(self, agent_slug: str, cost: int = 1) -> None:
        self.balances[agent_slug] = self.balances.get(agent_slug, 0) + cost
        self.consumed.append((agent_slug, cost))

    async def check_multi_dimension(
        self,
        agent_slug: str,
        *,
        tokens: int = 0,
        calls: int = 1,
        duration_s: float = 0.0,
        concurrency: int = 1,
    ) -> dict[str, bool]:
        tokens_ok = await self.check(agent_slug, tokens) if tokens > 0 else True
        return {
            "tokens": tokens_ok,
            "daily_calls": True,
            "concurrency": True,
            "execution_time": True,
            "overall": tokens_ok,
        }

    async def get_status(self, agent_slug: str) -> dict[str, Any]:
        used = self.balances.get(agent_slug, 0)
        return {
            "tokens_used": used,
            "tokens_total": self.budget,
            "tokens_remaining": self.budget - used,
            "daily_calls_24h": 0,
            "daily_calls_limit": 5000,
            "current_concurrency": 0,
            "max_concurrency": 10,
            "recent_execution_count": 0,
        }


class MockConsistencyPort(ConsistencyPort):
    def __init__(self) -> None:
        self._leases: dict[str, str] = {}

    async def acquire_lease(self, resource: str, holder: str, ttl: float) -> bool:
        if resource in self._leases and self._leases[resource] != holder:
            return False
        self._leases[resource] = holder
        return True

    async def release_lease(self, resource: str, holder: str) -> None:
        if self._leases.get(resource) == holder:
            del self._leases[resource]


class MockDataModelPort(DataModelPort):
    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self.saved: list[tuple[str, str, Any]] = []
        self.deleted: list[tuple[str, str]] = []

    def _model_store(self, model: str) -> dict[str, Any]:
        return self._store.setdefault(model, {})

    async def get(self, model: str, key: str) -> Any:
        return self._model_store(model).get(key)

    async def save(self, model: str, key: str, data: Any) -> None:
        self._model_store(model)[key] = data
        self.saved.append((model, key, data))

    async def delete(self, model: str, key: str) -> bool:
        store = self._model_store(model)
        if key in store:
            del store[key]
            self.deleted.append((model, key))
            return True
        return False

    async def list(self, model: str, limit: int = 50) -> list[Any]:  # type: ignore[valid-type]
        return list(self._model_store(model).values())[:limit]

    async def query(self, model: str, filter_expr: dict[str, Any] | None = None) -> list[Any]:  # type: ignore[valid-type]
        store = self._model_store(model)
        if not filter_expr:
            return list(store.values())
        results: list[Any] = []
        for item in store.values():
            if isinstance(item, dict) and all(item.get(k) == v for k, v in filter_expr.items()):
                results.append(item)
        return results


class MockEngineServicePort(EngineServicePort):
    def __init__(self, routing_table: dict[str, Any] | None = None) -> None:
        self._routing = routing_table or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def route(self, engine_type: str, **kwargs: Any) -> Any:
        self.calls.append((engine_type, kwargs))
        return self._routing.get(engine_type, {"engine": engine_type, "status": "mock"})


class MockPlanningPort(PlanningPort):
    def __init__(self, plan_response: Any = None) -> None:
        self._plan_response = plan_response
        self.graphs: list[str] = []
        self.executed: list[Any] = []
        self.replans: list[tuple[str, str, str]] = []

    async def build_graph(self, intent: str, available_agents: list[dict[str, Any]]) -> Any:
        self.graphs.append(intent)
        if self._plan_response is not None:
            return self._plan_response
        return {"type": "mock_plan", "intent": intent, "agents": available_agents}

    async def execute_plan(self, plan: Any, context: dict[str, Any]) -> dict[str, Any]:
        self.executed.append(plan)
        return {"plan_type": "mock_execution", "plan": plan, "context": context, "status": "completed"}

    async def replan(self, session_id: str, failed_node_id: str, reason: str) -> Any:
        self.replans.append((session_id, failed_node_id, reason))
        return {"type": "mock_replan", "session": session_id, "failed_node": failed_node_id}


class MockCollaborationPort(CollaborationPort):
    def __init__(self) -> None:
        self.routes: list[str] = []
        self.waves: list[Any] = []
        self.consensus_calls: list[list[dict[str, Any]]] = []

    async def route_federation(self, task: str, engine_type: str | None = None) -> Any:
        self.routes.append(task)
        return {"engine": "mock_federated", "task": task}

    async def wave_execute(self, dag_plan: Any, context: dict[str, Any]) -> list[Any]:
        self.waves.append(dag_plan)
        return [{"node": f"node_{i}", "status": "completed"} for i in range(3)]

    async def weighted_consensus(self, proposals: list[dict[str, Any]], weights: dict[str, float]) -> float:
        self.consensus_calls.append(proposals)
        if not proposals:
            return 0.5
        return sum(float(p.get("score", 0.5)) for p in proposals) / len(proposals)


class MockSemanticPort(SemanticPort):
    def __init__(self, intent_map: dict[str, str] | None = None) -> None:
        self._intent_map = intent_map or {}
        self.intents: list[str] = []
        self.decompositions: list[str] = []

    async def classify_intent(self, user_input: str) -> str:
        self.intents.append(user_input)
        return self._intent_map.get(user_input, "general")

    async def decompose(self, user_input: str) -> list[dict[str, Any]]:
        self.decompositions.append(user_input)
        return [{"index": 0, "subtask": user_input}]

    async def match_agents(self, subtask: dict[str, Any], agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return agents[:2] if agents else []


class MockInterventionPort(InterventionPort):
    def __init__(self, auto_approve: bool = True) -> None:
        self.auto_approve = auto_approve
        self.human_requests: list[tuple[str, str]] = []
        self.clarifications: list[str] = []
        self.evaluations: list[tuple[Any, str]] = []

    async def request_human(self, node_id: str, reason: str) -> dict[str, Any]:
        self.human_requests.append((node_id, reason))
        return {"node_id": node_id, "status": "approved" if self.auto_approve else "pending"}

    async def request_clarification(self, question: str, context: dict[str, Any]) -> str:
        self.clarifications.append(question)
        return question

    async def evaluate(self, output: Any, level: str = "l1") -> dict[str, Any]:
        self.evaluations.append((output, level))
        return {
            "level": level,
            "score": 0.9 if self.auto_approve else 0.3,
            "status": "pass" if self.auto_approve else "fail",
        }


class MockCoreFacade:
    """稳定域 CoreFacade Mock — 所有 5 个 Port 的 Fake 实现聚合。"""

    def __init__(self) -> None:
        self.permission = MockPermissionPort()
        self.quota = MockQuotaPort()
        self.consistency = MockConsistencyPort()
        self.data_model = MockDataModelPort()
        self.engine_service = MockEngineServicePort()


class MockDynamicBundle:
    """动态域 Port 组 Mock — 4 组 Port 的 Fake 实现聚合。"""

    def __init__(self) -> None:
        self.planning = MockPlanningPort()
        self.collaboration = MockCollaborationPort()
        self.semantic = MockSemanticPort()
        self.intervention = MockInterventionPort()


__all__ = [
    "MockCollaborationPort",
    "MockConsistencyPort",
    "MockCoreFacade",
    "MockDataModelPort",
    "MockDynamicBundle",
    "MockEngineServicePort",
    "MockInterventionPort",
    "MockPermissionPort",
    "MockPlanningPort",
    "MockQuotaPort",
    "MockSemanticPort",
]
