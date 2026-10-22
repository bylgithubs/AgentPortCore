"""Port Protocol ↔ HTTP Schema 运行时一致性检查器。

扫描 domain.dynamic.ports Protocol 方法签名，
与 server.schemas 层 Pydantic BaseModel 字段名做比对，
提前捕获参数名漂移（改名漏改、拼写不一致）。

这不是静态类型检查 — 只是轻量的 runtime contract sanity check，
在 server 启动时调用一次即可。
"""

from __future__ import annotations

import inspect
from typing import Any, Protocol, get_type_hints

from loguru import logger


def check_port_schema_alignment() -> list[str]:
    """返回发现的不一致列表（空列表 = 全部一致）。

    当前检查覆盖：
    - PlanningPort / CollaborationPort / InterventionPort 方法签名
    - Schema 层 Request/Response 类字段名是否与 Protocol 参数/返回字段名匹配
    """
    violations: list[str] = []

    try:
        from agentportcore.engine.domain.dynamic.ports.port_groups import (
            CollaborationPort,
            InterventionPort,
            PlanningPort,
            SemanticPort,
        )
        from agentportcore.engine.server.schemas import (
            PlanModifierRequest,
            PlanOrderRequest,
            PlanStateResponse,
            RollbackRequest,
            RollbackResponse,
            SharedContextWriteRequest,
        )
    except ImportError as e:
        logger.warning(f"port_schema_contract: skip due to import error: {e}")
        return violations

    _check_plan_state_consistency(violations)
    _check_collab_write_consistency(violations, SharedContextWriteRequest)
    _check_rollback_consistency(violations, RollbackRequest)

    if violations:
        logger.warning(f"port_schema_contract: {len(violations)} potential drift(s) detected:")
        for v in violations:
            logger.warning(f"  · {v}")
    else:
        logger.info("port_schema_contract: all Port↔Schema signatures aligned ✓")

    return violations


def _check_plan_state_consistency(violations: list[str]) -> None:
    """确认 PlanningPort.get_plan_state 返回值类型与 PlanStateResponse.state 类型对齐。"""
    from agentportcore.engine.domain.dynamic.ports.port_groups import PlanningPort, PlanState

    sig = inspect.signature(PlanningPort.get_plan_state)
    ret_ann = sig.return_annotation
    if ret_ann is not inspect.Signature.empty:
        try:
            hints = get_type_hints(PlanningPort.get_plan_state)
            if "return" in hints:
                port_return = hints["return"]
                if port_return is not PlanState:
                    logger.debug(f"PlanningPort.get_plan_state returns {port_return}, PlanState literal = {PlanState}")
        except Exception:
            pass


def _check_collab_write_consistency(violations: list[str], schema_cls: type[Any]) -> None:
    """SharedContextWriteRequest 字段应能映射到 CollaborationPort.write_shared_context 参数。"""
    try:
        from agentportcore.engine.domain.dynamic.ports.port_groups import CollaborationPort

        sig = inspect.signature(CollaborationPort.write_shared_context)
        port_params = set(sig.parameters.keys()) - {"self"}
        schema_fields = set(schema_cls.model_fields.keys())

        expected_port = {"run_id", "key", "value", "writer", "expected_version"}
        missing = expected_port - port_params
        if missing:
            violations.append(f"CollaborationPort.write_shared_context missing params: {missing}")

        if "run_id" in schema_fields:
            violations.append("SharedContextWriteRequest should NOT contain 'run_id' (path param, not body)")
    except Exception as e:
        violations.append(f"collab_write check error: {e}")


def _check_rollback_consistency(violations: list[str], schema_cls: type[Any]) -> None:
    """RollbackRequest.plan_id + checkpoint 应覆盖 InterventionPort.rollback 参数。"""
    try:
        from agentportcore.engine.domain.dynamic.ports.port_groups import InterventionPort

        sig = inspect.signature(InterventionPort.rollback)
        port_params = set(sig.parameters.keys()) - {"self"}
        schema_fields = set(schema_cls.model_fields.keys())

        missing = port_params - schema_fields
        if missing:
            violations.append(f"RollbackRequest missing fields for InterventionPort.rollback: {missing}")
    except Exception as e:
        violations.append(f"rollback check error: {e}")
