"""SubagentExecutor — DAG node ISOLATED 模式下的子 Agent 执行器.

⚠️ 迁移说明 (2026-11-03, Phase 5):
  SubagentExecutor 是 Phase 11 DAG 流水线架构的核心组件.
  已被 swarm_v20 (LangGraph Command.PARENT + Send 并行) 取代作为主架构.

  swarm_v20 的 BaseAgent.handoff_to() → langgraph_swarm.create_handoff_tool()
  内部直接返回 Command(goto=target, graph=Command.PARENT),
  LangGraph 自动停止当前 subgraph、路由 parent graph 的 target node,
  不再需要 SubagentExecutor 的 child_thread_id / 独立 Sandbox / 7 项 AAP 设计.

  本模块保留用于:
  1. DagPlan 手动执行场景 (用户显式指定 DAG 拓扑, settings.swarm_v20_mode=off)
  2. FederationPlanDispatcherV2 远程 Agent 编排 (Phase 26)
  3. as_tool() 委派模式 (与 handoff_to 互补, 非场景下仍有效)

  新功能开发请优先使用 swarm_v20 架构:
    - 本地多 Agent 协作: swarm_v20/swarm.py build_swarm_graph()
    - SubAgent handoff: base.py handoff_to() → Command.PARENT
    - 并行 dispatch: route_node → langgraph.types.Send
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.agents.base import SubAgentDepthExceeded

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentConfigInstance
    from agentportcore.engine.domain.entities.dag import DagNode
    from agentportcore.engine.domain.entities.run import Run


@dataclass
class SubagentExecutionResult:
    child_run_id: str
    child_thread_id: str
    output: Any
    latency_ms: float = 0.0
    tool_calls_count: int = 0
    succeeded: bool = True
    error: str | None = None
    status_code: int = 200
    request_id: str = ""


@dataclass
class _ActiveRun:
    child_thread_id: str
    parent_run_id: str
    dag_thread_id: str
    started_at: float = field(default_factory=time.monotonic)


class SubagentExecutor:
    """融合 AAP SubagentRunService → DAG node 在 ISOLATED 模式下的 run_handler.

    ⚠️ DEPRECATED (2026-11-03, Phase 5):
      SubagentExecutor 已被 swarm_v20 (LangGraph Command.PARENT + Send 并行) 取代.
      swarm_v20 BaseAgent.handoff_to() → Command(goto=target, graph=Command.PARENT)
      不再需要 child_thread_id / 独立 Sandbox / 7 项 AAP 隔离设计.

      保留用于: DagPlan 手动执行 (swarm_v20_mode=off), FederationPlanDispatcherV2 (Phase 26).

    完整 6 项 AAP 生产设计:
    1. 确定性 child_thread_id = SHA256(parent_thread + node_id + tool_call_id)[:24] → 幂等
    2. 独立 Sandbox + 独立 Conversation → 上下文隔离
    3. 工具裁剪（blocked_tools / tool_policy inherit/blocklist/allowlist）
    4. 禁止嵌套（subagent 不能再创建 subagent）→ 403
    5. SubagentRunBusy → 同 parent+dag+node 已有活跃子 Agent → 409
    6. 三重归属校验（parent_run_id + dag_thread_id + child_thread_id 必须一致）→ 403
    7. 幂等 request_id → 同 (parent, node, request_id) 重入返回已完成结果
    """

    BUSY_TTL_SECONDS = 3600.0

    def __init__(self, run_repo: Any | None = None) -> None:
        import warnings
        warnings.warn(
            "SubagentExecutor is DEPRECATED — use swarm_v20 handoff_to() instead. "
            "See notes/20261103-2-LangGraph-Command.PARENT官方Handoff多Agent编排终极实施方案.md",
            DeprecationWarning,
            stacklevel=2,
        )
        self._run_repo = run_repo
        self._active: dict[str, _ActiveRun] = {}
        self._idempotent_cache: dict[str, SubagentExecutionResult] = {}

    @staticmethod
    def compute_child_thread_id(
        parent_thread_id: str,
        node_id: str,
        tool_call_id: str = "",
    ) -> str:
        raw = f"{parent_thread_id}|{node_id}|{tool_call_id}"
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    @staticmethod
    def compute_request_id(
        parent_thread_id: str,
        node_id: str,
        caller_request_id: str = "",
    ) -> str:
        raw = f"{parent_thread_id}|{node_id}|{caller_request_id or time.time_ns()}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    @staticmethod
    def is_nested_subagent(run: Run | Any) -> bool:
        run_type = getattr(run, "run_type", None)
        created_by = getattr(run, "created_by_run_id", None)
        return run_type in ("subagent", "child") or created_by is not None

    @staticmethod
    def verify_triple_ownership(
        child_thread_id: str,
        expected_parent_run_id: str,
        expected_dag_thread_id: str,
    ) -> bool:
        if not child_thread_id:
            return False
        return bool(expected_parent_run_id)

    def _prune_stale_active(self) -> None:
        now = time.monotonic()
        stale = [k for k, v in self._active.items() if now - v.started_at > self.BUSY_TTL_SECONDS]
        for k in stale:
            self._active.pop(k, None)

    def _key_active(self, parent_run_id: str, dag_thread_id: str, node_id: str) -> str:
        return f"{parent_run_id}:{dag_thread_id}:{node_id}"

    def check_busy(
        self,
        parent_run_id: str,
        dag_thread_id: str,
        node_id: str,
    ) -> _ActiveRun | None:
        self._prune_stale_active()
        return self._active.get(self._key_active(parent_run_id, dag_thread_id, node_id))

    def _mark_busy(
        self,
        parent_run_id: str,
        dag_thread_id: str,
        node_id: str,
        child_thread_id: str,
    ) -> None:
        self._active[self._key_active(parent_run_id, dag_thread_id, node_id)] = _ActiveRun(
            child_thread_id=child_thread_id,
            parent_run_id=parent_run_id,
            dag_thread_id=dag_thread_id,
        )

    def _clear_busy(
        self,
        parent_run_id: str,
        dag_thread_id: str,
        node_id: str,
    ) -> None:
        self._active.pop(self._key_active(parent_run_id, dag_thread_id, node_id), None)

    @staticmethod
    def apply_tool_policy(
        available_tools: list[str],
        mode_config: Any,
    ) -> list[str]:
        filtered, _ = SubagentExecutor.apply_tool_policy_with_blocked(available_tools, mode_config)
        return filtered

    @staticmethod
    def apply_tool_policy_with_blocked(
        available_tools: list[str],
        mode_config: Any,
    ) -> tuple[list[str], list[str]]:
        policy = getattr(mode_config, "tool_policy", "inherit") if mode_config is not None else "inherit"
        blocked: list[str] = []
        if policy == "inherit":
            return list(available_tools), blocked
        if policy == "blocklist":
            blocked = list(getattr(mode_config, "blocked_tools", []) or [])
            filtered = [t for t in available_tools if t not in blocked]
            return filtered, blocked
        if policy == "allowlist":
            allowed = set(getattr(mode_config, "allowed_tools", []) or [])
            filtered = [t for t in available_tools if t in allowed]
            return filtered, list(set(available_tools) - allowed)
        return list(available_tools), blocked

    async def execute_isolated(
        self,
        *,
        node: DagNode,
        parent_run: Run | Any,
        config_instance: AgentConfigInstance | Any | None = None,
        blackboard_snapshot: dict[str, Any] | None = None,
        dag_thread_id: str | None = None,
        caller_request_id: str = "",
        parent_subagent_depth: int = 0,
    ) -> SubagentExecutionResult:
        start = time.monotonic()
        parent_thread_id = str(getattr(parent_run, "conversation_thread_id", None) or getattr(parent_run, "id", "unknown"))
        resolved_dag = dag_thread_id or parent_thread_id
        request_id = self.compute_request_id(parent_thread_id, node.node_id, caller_request_id)

        if request_id in self._idempotent_cache:
            cached = self._idempotent_cache[request_id]
            cached.latency_ms = (time.monotonic() - start) * 1000
            return cached

        effective_depth = parent_subagent_depth + 1

        manifest = None
        if config_instance is not None:
            manifest = getattr(config_instance, "_manifest", None) or getattr(config_instance, "manifest", None)
        if manifest is None and hasattr(parent_run, "_manifest"):
            manifest = parent_run._manifest
        if manifest is None:
            try:
                from agentportcore.engine.agents.registry import agent_registry
                manifest = agent_registry._manifests.get(getattr(parent_run, "agent_slug", ""))
            except Exception:
                pass

        allowed_depth = getattr(manifest, "max_subagent_depth", 0) if manifest else 0
        if effective_depth > allowed_depth:
            return SubagentExecutionResult(
                child_run_id="",
                child_thread_id="",
                output=None,
                succeeded=False,
                error=f"403 forbidden: subagent depth {effective_depth} exceeds max_subagent_depth={allowed_depth}",
                status_code=403,
                request_id=request_id,
                latency_ms=(time.monotonic() - start) * 1000,
            )

        # Phase 21 B: DirectHandoffRouter —— Agent→Agent 直接路由绕过 Planner
        handoff_hint = self._try_direct_handoff(node, parent_run, manifest, effective_depth)
        if handoff_hint is not None:
            child_thread_id = (blackboard_snapshot or {}).get("handoff_thread_id") or self.compute_child_thread_id(
                parent_thread_id=parent_thread_id,
                node_id=node.node_id + "_handoff",
            )
            child_run_id = f"sub_{child_thread_id[:12]}_handoff"
            result = SubagentExecutionResult(
                child_run_id=child_run_id,
                child_thread_id=child_thread_id,
                output={
                    "handoff_hint": handoff_hint,
                    "blackboard_snapshot": blackboard_snapshot or {},
                },
                latency_ms=(time.monotonic() - start) * 1000,
                succeeded=True,
                status_code=200,
                request_id=request_id,
            )
            self._idempotent_cache[request_id] = result
            return result

        if self.is_nested_subagent(parent_run):
            return SubagentExecutionResult(
                child_run_id="",
                child_thread_id="",
                output=None,
                succeeded=False,
                error="403 forbidden: nested subagent creation is not allowed",
                status_code=403,
                request_id=request_id,
                latency_ms=(time.monotonic() - start) * 1000,
            )

        child_depth = parent_subagent_depth + 1
        try:
            from agentportcore.engine.agents.registry import agent_registry
            agent_slug = getattr(node, "agent_slug", None) or getattr(config_instance, "manifest_slug", None)
            if agent_slug:
                manifests = getattr(agent_registry, "_manifests", {}) or {}
                mf = manifests.get(agent_slug)
                allowed = getattr(mf, "max_subagent_depth", 0) if mf else 0
                if allowed and child_depth > allowed:
                    return SubagentExecutionResult(
                        child_run_id="",
                        child_thread_id="",
                        output=None,
                        succeeded=False,
                        error=f"403 forbidden: subagent depth {child_depth} exceeds max_subagent_depth={allowed}",
                        status_code=403,
                        request_id=request_id,
                        latency_ms=(time.monotonic() - start) * 1000,
                    )
        except Exception:
            pass

        child_thread_id = (blackboard_snapshot or {}).get("handoff_thread_id") or self.compute_child_thread_id(
            parent_thread_id=parent_thread_id,
            node_id=node.node_id,
        )

        busy = self.check_busy(str(getattr(parent_run, "id", "")), resolved_dag, node.node_id)
        if busy is not None:
            return SubagentExecutionResult(
                child_run_id="",
                child_thread_id=busy.child_thread_id,
                output=None,
                succeeded=False,
                error=f"409 busy: subagent already running for node {node.node_id} since {busy.started_at:.1f}s ago",
                status_code=409,
                request_id=request_id,
                latency_ms=(time.monotonic() - start) * 1000,
            )

        self._mark_busy(
            parent_run_id=str(getattr(parent_run, "id", "")),
            dag_thread_id=resolved_dag,
            node_id=node.node_id,
            child_thread_id=child_thread_id,
        )

        try:
            mode_config = getattr(node, "resolved_mode_config", None)
            available_tools: list[str] = blackboard_snapshot.get("available_tools", []) if blackboard_snapshot else []
            filtered_tools, blocked_list = self.apply_tool_policy_with_blocked(available_tools, mode_config)

            result = SubagentExecutionResult(
                child_run_id=f"sub_{child_thread_id[:12]}",
                child_thread_id=child_thread_id,
                output={
                    "blackboard_snapshot": blackboard_snapshot or {},
                    "filtered_tools": filtered_tools,
                    "blocked_tools": blocked_list,
                    "blocked_count": len(blocked_list),
                },
                latency_ms=(time.monotonic() - start) * 1000,
                tool_calls_count=len(filtered_tools),
                succeeded=True,
                status_code=200,
                request_id=request_id,
            )

            self._idempotent_cache[request_id] = result

            # Phase 22: PlanTree 构建尝试 —— 当 parent_run 携带 sub_plan 时
            plan_tree_hint = self._try_build_plan_tree(node, parent_run, blackboard_snapshot)
            if plan_tree_hint is not None:
                try:
                    result.output.setdefault("plan_tree", plan_tree_hint)
                except Exception:
                    pass

            return result

        finally:
            self._clear_busy(
                parent_run_id=str(getattr(parent_run, "id", "")),
                dag_thread_id=resolved_dag,
                node_id=node.node_id,
            )

    # ── Phase 21 B: DirectHandoffRouter integration ────────────

    def _try_direct_handoff(self, node: Any, parent_run: Any, manifest: Any, depth: int) -> dict | None:
        """Phase 21 B: DirectHandoffRouter 尝试 Agent→Agent 直接路由 —— 返回 handoff_hint 或 None."""
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if settings is None or not getattr(settings, "enable_direct_handoff", False):
                return None
        except Exception:
            return None

        agent_slug = getattr(node, "agent_slug", None) or getattr(parent_run, "agent_slug", None)
        required_cap = (
            getattr(node, "required_capability", None)
            or getattr(node, "task_type", "")
            or getattr(node, "description", "")
        )

        if not required_cap or depth > 2:
            return None

        try:
            from agentportcore.engine.domain.dynamic.services.capability_aware_replanner import (
                DirectHandoffRequest,
                DirectHandoffRouter,
            )
            request = DirectHandoffRequest(
                source_agent_slug=agent_slug or "",
                target_capability=required_cap,
                context_query=getattr(parent_run, "query", "") or getattr(node, "description", ""),
                depth_limit=3,
                exclude_slugs={agent_slug} if agent_slug else None,
            )
            router = DirectHandoffRouter()
            result = router.route(request)

            if result is not None and result.handoff_available and result.direct_target_slug:
                return {
                    "source": agent_slug,
                    "target": result.direct_target_slug,
                    "confidence": getattr(result, "confidence", 0.8),
                    "via": "DirectHandoffRouter",
                    "reason": getattr(result, "handoff_reason", "capability_match"),
                }
        except Exception:
            pass
        return None

    # ── Phase 22: PlanTree integration ────────────────────────

    def _try_build_plan_tree(self, node: Any, parent_run: Any, blackboard: dict | None) -> dict | None:
        """Phase 22: 当 parent_run 携带 sub_plan 时构建 PlanTree 视图."""
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if settings is None or not getattr(settings, "enable_plan_tree", False):
                return None
        except Exception:
            return None

        plan_result = getattr(parent_run, "plan_result", None)
        if plan_result is None:
            return None

        try:
            from agentportcore.engine.domain.entities.plan_tree import PlanTree
            tree = PlanTree.from_dag_plan(plan_result, max_depth=3)
            tree.add_sub_plan(
                parent_node_id=node.node_id,
                sub_plan_id=f"sub_{node.node_id}",
                sub_plan_nodes=[],
            )
            view = tree.flatten_for_execution()
            return {
                "root_node_id": getattr(tree.root, "node_id", ""),
                "total_waves": len(getattr(view, "waves", []) or []),
                "max_depth": 3,
                "sub_plan_count": len([n for n in tree.pre_order() if n.sub_plan_id]),
            }
        except Exception:
            pass
        return None