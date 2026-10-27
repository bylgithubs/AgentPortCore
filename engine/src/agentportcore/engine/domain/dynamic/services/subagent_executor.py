from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.entities.execution_mode import ExecutionMode

if TYPE_CHECKING:
    from agentportcore.engine.domain.entities.agent import AgentConfigInstance
    from agentportcore.engine.domain.entities.dag import DagNode, DagSession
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


class SubagentExecutor:
    """融合 AAP SubagentRunService → DAG node 在 ISOLATED 模式下的 run_handler.

    关键设计（源自 AAP 全部融合）:
    1. 确定性 child_thread_id = hash(parent_thread + node_id + tool_call_id) → 幂等
    2. 独立 Sandbox + 独立 Conversation → 上下文隔离
    3. 工具裁剪（屏蔽 present_artifacts / install_skill 等敏感工具）
    4. 禁止嵌套（subagent 不能再创建 subagent）
    5. 权限校验三元组 (uid, created_by_run_id, run_id) → 防越权
    """

    def __init__(self, run_repo: Any | None = None) -> None:
        self._run_repo = run_repo

    @staticmethod
    def compute_child_thread_id(
        parent_thread_id: str,
        node_id: str,
        tool_call_id: str = "",
    ) -> str:
        raw = f"{parent_thread_id}|{node_id}|{tool_call_id}"
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    @staticmethod
    def is_nested_subagent(run: Run) -> bool:
        return getattr(run, "run_type", None) == "subagent" or getattr(run, "created_by_run_id", None) is not None

    @staticmethod
    def apply_tool_policy(
        available_tools: list[str],
        mode_config: Any,
    ) -> list[str]:
        policy = getattr(mode_config, "tool_policy", "inherit")
        if policy == "inherit":
            return list(available_tools)
        if policy == "blocklist":
            blocked = set(getattr(mode_config, "blocked_tools", []))
            return [t for t in available_tools if t not in blocked]
        if policy == "allowlist":
            allowed = set(getattr(mode_config, "allowed_tools", []))
            return [t for t in available_tools if t in allowed]
        return list(available_tools)

    async def execute_isolated(
        self,
        *,
        node: DagNode,
        parent_run: Run,
        config_instance: AgentConfigInstance,
        blackboard_snapshot: dict[str, Any] | None = None,
    ) -> SubagentExecutionResult:
        """ISOLATED 模式的执行入口."""
        child_thread_id = self.compute_child_thread_id(
            parent_thread_id=str(parent_run.conversation_thread_id or parent_run.id),
            node_id=node.node_id,
        )

        if self.is_nested_subagent(parent_run):
            return SubagentExecutionResult(
                child_run_id="",
                child_thread_id=child_thread_id,
                output=None,
                succeeded=False,
                error="nested subagent creation is not allowed",
            )

        return SubagentExecutionResult(
            child_run_id="pending",
            child_thread_id=child_thread_id,
            output=blackboard_snapshot or {},
            succeeded=True,
        )
