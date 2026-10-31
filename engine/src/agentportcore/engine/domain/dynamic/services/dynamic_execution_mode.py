"""Phase 15: DynamicExecutionModeClassifier — 运行时动态 ExecutionMode 重分类器.

输入: 当前节点 + Blackboard 状态 + 执行历史
输出: (建议 ExecutionMode, 建议理由, 置信度)

触发时机: SupervisorLoop supervise_node 中, 或 Replanner 批处理中.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger


def _get_settings() -> Any:
    try:
        from agentportcore.engine.config.settings import get_settings
        return get_settings()
    except Exception:
        class _Fallback:
            enable_dynamic_execution_mode = False
            enable_dynamic_mode_llm = False
            dynamic_mode_confidence_threshold = 0.7
            dynamic_mode_per_node_limit = 3
        return _Fallback()


def _enum_from_value(value: Any, enum: Any) -> Any:
    try:
        return enum(value)
    except Exception:
        return None


@dataclass
class DynamicModeDecision:
    """Phase 15: DynamicExecutionModeClassifier 输出."""
    mode: str = "ISOLATED"
    reason: str = ""
    confidence: float = 0.5
    is_change: bool = False


@dataclass
class _ExecutionHistory:
    node_latency_ms: dict[str, float] = field(default_factory=dict)
    node_error_count: dict[str, int] = field(default_factory=dict)
    node_mode_switch_count: dict[str, int] = field(default_factory=dict)


class DynamicExecutionModeClassifier:
    """Phase 15: 运行时 ExecutionMode 动态分类."""

    _INSTANCE: "DynamicExecutionModeClassifier | None" = None

    def __init__(self) -> None:
        self._history = _ExecutionHistory()

    @classmethod
    def instance(cls) -> "DynamicExecutionModeClassifier":
        if cls._INSTANCE is None:
            cls._INSTANCE = DynamicExecutionModeClassifier()
        return cls._INSTANCE

    def record_node_result(self, node_id: str, *, latency_ms: float = 0.0, error: bool = False) -> None:
        self._history.node_latency_ms[node_id] = latency_ms
        if error:
            self._history.node_error_count[node_id] = self._history.node_error_count.get(node_id, 0) + 1

    async def classify(
        self,
        node: Any,
        blackboard: Any | None = None,
        session: Any | None = None,
    ) -> DynamicModeDecision:
        settings = _get_settings()
        current_mode = getattr(node, "execution_mode", None)
        current_mode_str = str(current_mode) if current_mode is not None else "COLLABORATIVE"

        # 收集信号
        signals = self._collect_signals(node, blackboard)
        rule_based = self._rule_engine(signals, current_mode_str)
        if rule_based.confidence >= 0.9:
            return self._enforce_limit(node.node_id, rule_based, current_mode_str)

        # LLM 辅助
        if settings.enable_dynamic_mode_llm:
            llm_based = await self._llm_classify(node, signals)
            if llm_based.confidence >= settings.dynamic_mode_confidence_threshold:
                return self._enforce_limit(node.node_id, llm_based, current_mode_str)

        return self._enforce_limit(
            node.node_id, rule_based if rule_based.mode != current_mode_str else DynamicModeDecision(mode=current_mode_str, reason="no change needed", confidence=0.5),
            current_mode_str,
        )

    def _collect_signals(self, node: Any, blackboard: Any | None) -> dict[str, Any]:
        node_id = node.node_id if hasattr(node, "node_id") else ""
        latency = self._history.node_latency_ms.get(node_id, 0.0)
        errors = self._history.node_error_count.get(node_id, 0)
        deps = getattr(node, "depends_on", []) or []
        has_critical_input = False
        try:
            if blackboard is not None:
                snapshot = blackboard.read_all() if hasattr(blackboard, "read_all") else None
                if snapshot:
                    has_critical_input = any(k.startswith("critical:") or k.startswith("plan:") for k in snapshot.keys())
        except Exception:
            pass
        return {
            "latency_ms": latency,
            "error_count": errors,
            "dep_count": len(deps),
            "has_critical_input": has_critical_input,
            "priority": getattr(node, "priority", 50),
            "current_mode": str(getattr(node, "execution_mode", "COLLABORATIVE")),
            "thread_id": bool(getattr(node, "thread_id", None)),
        }

    def _rule_engine(self, signals: dict[str, Any], current_mode: str) -> DynamicModeDecision:
        """规则引擎: 快速判断, 不依赖 LLM."""
        errors = signals["error_count"]
        latency = signals["latency_ms"]
        deps = signals["dep_count"]
        priority = signals["priority"]
        has_critical = signals["has_critical_input"]
        thread_id = signals["thread_id"]

        # 场景 1: 节点超时 3 次 → ISOLATED
        if errors >= 3 and current_mode in ("COLLABORATIVE", "PARALLEL"):
            return DynamicModeDecision(
                mode="ISOLATED", reason=f"error_count={errors}≥3, switch to ISOLATED for isolation",
                confidence=0.95, is_change=True,
            )

        # 场景 2: 依赖只剩 1 个且已完成 → PARALLEL (加速)
        if deps <= 1 and not has_critical and current_mode == "COLLABORATIVE":
            return DynamicModeDecision(
                mode="COLLABORATIVE", reason="single dep ready, keep collaborative",
                confidence=0.55, is_change=False,
            )

        # 场景 3: Federation 熔断后需要本地降级 → ISOLATED
        if thread_id and current_mode == "FEDERATED":
            return DynamicModeDecision(
                mode="ISOLATED", reason="fallback from FEDERATED → ISOLATED",
                confidence=0.9, is_change=True,
            )

        # 场景 4: 长耗时节点 (≥30s) → 保持 ISOLATED
        if latency > 30000 and current_mode == "COLLABORATIVE":
            return DynamicModeDecision(
                mode="ISOLATED", reason=f"latency={latency:.0f}ms high → ISOLATED to prevent wave blocking",
                confidence=0.8, is_change=True,
            )

        return DynamicModeDecision(mode=current_mode, reason="no rule triggered", confidence=0.5, is_change=False)

    async def _llm_classify(self, node: Any, signals: dict[str, Any]) -> DynamicModeDecision:
        """LLM 辅助模式分类 (低置信度触发)."""
        try:
            from agentportcore.engine.config.settings import get_settings
            settings = get_settings()
            if not settings.enable_dynamic_mode_llm:
                return DynamicModeDecision(mode=signals["current_mode"], reason="llm disabled", confidence=0.5)

            try:
                from agentportcore.engine.infrastructure.llm_gateway.factory_adapter import get_llm_factory
                _factory = get_llm_factory()
                llm = _factory.create_llm() if _factory is not None else None
            except Exception:
                llm = None
            if llm is None:
                return DynamicModeDecision(mode=signals["current_mode"], reason="llm unavailable", confidence=0.5)

            prompt = (
                f"Classify best execution mode for node {getattr(node, 'node_id', '')}.\n"
                f"Signals: {signals}\n"
                f"Options: ISOLATED, COLLABORATIVE, FEDERATED, CONDITIONAL, HANDOFF\n"
                f"Respond JSON: {{\"mode\": str, \"confidence\": float, \"reason\": str}}"
            )
            response = await llm.ainvoke(prompt)
            import json
            text = getattr(response, "content", str(response))
            result = json.loads(text)
            mode = str(result.get("mode", signals["current_mode"])).upper()
            conf = float(result.get("confidence", 0.5))
            return DynamicModeDecision(
                mode=mode, reason=str(result.get("reason", "llm")), confidence=conf,
                is_change=(mode != signals["current_mode"]),
            )
        except Exception as exc:
            logger.debug("DynamicMode LLM classify fallback: %s", exc)
            return DynamicModeDecision(mode=signals["current_mode"], reason=f"llm_fallback:{exc}", confidence=0.5)

    def _enforce_limit(
        self, node_id: str, decision: DynamicModeDecision, current_mode: str,
    ) -> DynamicModeDecision:
        settings = _get_settings()
        current_switches = self._history.node_mode_switch_count.get(node_id, 0)
        if decision.is_change and decision.mode != current_mode:
            if current_switches >= settings.dynamic_mode_per_node_limit:
                logger.warning("DynamicMode node %s reached switch limit (%d), blocked", node_id, settings.dynamic_mode_per_node_limit)
                decision.is_change = False
                decision.reason = f"blocked: per_node_limit={settings.dynamic_mode_per_node_limit}"
            else:
                self._history.node_mode_switch_count[node_id] = current_switches + 1
        return decision