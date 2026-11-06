from __future__ import annotations

import json
import logging
import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from loguru import logger

from agentportcore.engine.planning.execution_service import ExecutionService

logger = logging.getLogger(__name__)


_DEFAULT_DANGEROUS_TASK_PATTERNS: list[re.Pattern] = [
    re.compile(r"\b(delete|drop|remove|truncate)\b.*(database|table|collection|schema)", re.IGNORECASE),
    re.compile(r"\b(grant|revoke)\b.*(privilege|permission|role)", re.IGNORECASE),
    re.compile(r"\b(modify|alter|change)\b.*(production|prod|live)\b", re.IGNORECASE),
    re.compile(r"\b(copy|exfiltrate|dump)\b.*(user|customer|credit|ssn|passport)", re.IGNORECASE),
    re.compile(r"\b(shutdown|reboot|restart)\b.*(service|server|cluster|system)", re.IGNORECASE),
]

_DEFAULT_HIGH_RISK_ACTIONS: list[str] = [
    "delete", "drop", "remove", "truncate",
    "grant", "revoke",
    "modify", "alter", "change",
    "copy", "exfiltrate", "dump",
    "shutdown", "reboot", "restart",
]


def _load_security_config() -> dict[str, Any]:
    """从 PG unified_runtime_config.security 加载安全配置, 失败回退默认值."""
    cfg: dict[str, Any] = {"high_risk_actions": list(_DEFAULT_HIGH_RISK_ACTIONS)}
    try:
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.postgres.connection import psycopg_connect

        settings = get_settings()
        dsn = settings.database_url
        if "+" in dsn.split("://", 1)[0]:
            dsn = dsn.split("://", 1)[0].split("+", 1)[0] + "://" + dsn.split("://", 1)[1]
        conn = psycopg_connect(dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT config_key, config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'security'"
                )
                for row in cur.fetchall():
                    key, value = row[0], row[1]
                    if key == "high_risk_actions" and isinstance(value, list):
                        cfg["high_risk_actions"] = value
                    elif isinstance(value, dict):
                        cfg[key] = value
                    else:
                        cfg[key] = value
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


def _build_dangerous_patterns(high_risk_actions: list[str]) -> list[re.Pattern]:
    """将高危动作关键词列表编译为正则模式."""
    if not high_risk_actions:
        return list(_DEFAULT_DANGEROUS_TASK_PATTERNS)
    patterns: list[re.Pattern] = []
    for action in high_risk_actions:
        if isinstance(action, str) and action.strip():
            patterns.append(re.compile(rf"\b{re.escape(action.strip())}\b", re.IGNORECASE))
    return patterns if patterns else list(_DEFAULT_DANGEROUS_TASK_PATTERNS)


class SecurityGateState(TypedDict, total=False):
    plan: dict[str, Any]
    uid: str
    project_id: int | None
    thread_id: str | None
    run_id: str | None
    high_risk_tasks: list[str]
    pii_masked: bool
    permission_passed: bool
    needs_human_review: bool
    human_approved: bool
    blocked: bool
    block_reason: str
    security_log: list[dict[str, Any]]


def _detect_high_risk_tasks(
    plan: dict[str, Any],
    patterns: list[re.Pattern] | None = None,
) -> list[str]:
    """检测高危任务 — 返回匹配危险模式的 task_id 列表.

    Args:
        plan: 任务计划
        patterns: 可选, 高危模式列表 (None 则从 PG 加载)
    """
    if patterns is None:
        sec_cfg = _load_security_config()
        patterns = _build_dangerous_patterns(sec_cfg.get("high_risk_actions", []))
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    high_risk: list[str] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        task_id = task.get("task_id", "")
        description = task.get("description", "")
        for pattern in patterns:
            if pattern.search(description):
                high_risk.append(task_id)
                break
    return high_risk


async def high_risk_detect_node(state: SecurityGateState) -> dict[str, Any]:
    """高危意图检测节点."""
    plan = state.get("plan", {})
    high_risk = _detect_high_risk_tasks(plan)
    log_entry = {
        "stage": "high_risk_detect",
        "high_risk_count": len(high_risk),
        "high_risk_tasks": high_risk,
    }
    logger.info(f"[SecurityGate] high_risk_detect: {len(high_risk)} tasks flagged")
    return {
        "high_risk_tasks": high_risk,
        "security_log": [log_entry],
    }


async def pii_mask_node(state: SecurityGateState) -> dict[str, Any]:
    """PII 脱敏节点 — 对 plan 中所有任务描述进行脱敏."""
    plan = state.get("plan", {})
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    masked_count = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        desc = task.get("description", "")
        if desc:
            masked = ExecutionService.sanitize_pii(desc)
            if masked != desc:
                task["description"] = masked
                masked_count += 1
        expected = task.get("expected_output")
        if expected:
            masked_expected = ExecutionService.sanitize_pii(expected)
            if masked_expected != expected:
                task["expected_output"] = masked_expected
                masked_count += 1

    log_entry = {
        "stage": "pii_mask",
        "masked_fields": masked_count,
    }
    logger.info(f"[SecurityGate] pii_mask: {masked_count} fields masked")
    return {
        "plan": plan,
        "pii_masked": masked_count > 0,
        "security_log": [log_entry],
    }


async def permission_check_node(state: SecurityGateState) -> dict[str, Any]:
    """权限校验节点 — 四层门禁 (user/project/conversation/run)."""
    uid = state.get("uid", "")
    project_id = state.get("project_id")
    thread_id = state.get("thread_id")
    run_id = state.get("run_id")

    if not uid:
        log_entry = {"stage": "permission_check", "passed": False, "reason": "empty_uid"}
        return {
            "permission_passed": False,
            "blocked": True,
            "block_reason": "empty_uid",
            "security_log": [log_entry],
        }

    passed = True
    reason = ""
    try:
        from agentportcore.engine.infrastructure.postgres.security_gateway_adapter import (
            verify_four_layer_gate,
        )
        result = await verify_four_layer_gate(
            uid,
            project_id=project_id,
            thread_id=thread_id,
            run_id=run_id,
        )
        passed = result.passed
        if not passed:
            reason = str(result.details)
    except Exception as exc:
        logger.warning(f"[SecurityGate] permission_check failed: {exc}, defaulting to pass")
        passed = True
        reason = f"check_error: {exc}"

    log_entry = {
        "stage": "permission_check",
        "passed": passed,
        "reason": reason,
    }
    return {
        "permission_passed": passed,
        "blocked": not passed,
        "block_reason": reason if not passed else "",
        "security_log": [log_entry],
    }


async def human_review_node(state: SecurityGateState) -> dict[str, Any]:
    """人工审批节点 — 高危任务触发 interrupt 等待人工确认."""
    high_risk = state.get("high_risk_tasks", [])
    if not high_risk:
        return {"needs_human_review": False, "human_approved": True}

    plan = state.get("plan", {})
    review_payload = {
        "high_risk_tasks": high_risk,
        "plan_summary": {
            "task_count": len(plan.get("tasks", [])),
            "synthesis_task_id": plan.get("synthesis_task_id", ""),
        },
        "message": (
            f"检测到 {len(high_risk)} 个高危任务需要人工审批: {high_risk}. "
            "回复 {\"approved\": true} 继续执行, {\"approved\": false} 终止."
        ),
    }

    human_response = interrupt(review_payload)

    approved = False
    if isinstance(human_response, dict):
        approved = bool(human_response.get("approved", False))
    elif isinstance(human_response, bool):
        approved = human_response
    elif isinstance(human_response, str):
        try:
            parsed = json.loads(human_response)
            approved = bool(parsed.get("approved", False))
        except Exception:
            approved = human_response.strip().lower() in ("true", "yes", "approve", "ok")

    log_entry = {
        "stage": "human_review",
        "high_risk_count": len(high_risk),
        "approved": approved,
    }
    logger.info(f"[SecurityGate] human_review: approved={approved}")
    return {
        "needs_human_review": True,
        "human_approved": approved,
        "blocked": not approved,
        "block_reason": "" if approved else "human_rejected",
        "security_log": [log_entry],
    }


def _route_after_permission(state: SecurityGateState) -> str:
    if state.get("blocked", False):
        return END
    return "human_review"


def _route_after_human_review(state: SecurityGateState) -> str:
    if state.get("blocked", False):
        return END
    return END


def build_security_gate() -> Any:
    """构建 SecurityGate 子图.

    流程:
      START → high_risk_detect → pii_mask → permission_check → human_review → END
                                    ↓ (blocked)
                                   END
    """
    sg = StateGraph(SecurityGateState)
    sg.add_node("high_risk_detect", high_risk_detect_node)
    sg.add_node("pii_mask", pii_mask_node)
    sg.add_node("permission_check", permission_check_node)
    sg.add_node("human_review", human_review_node)

    sg.add_edge(START, "high_risk_detect")
    sg.add_edge("high_risk_detect", "pii_mask")
    sg.add_edge("pii_mask", "permission_check")
    sg.add_conditional_edges("permission_check", _route_after_permission)
    sg.add_conditional_edges("human_review", _route_after_human_review)

    return sg.compile()


__all__ = [
    "SecurityGateState",
    "build_security_gate",
    "high_risk_detect_node",
    "pii_mask_node",
    "permission_check_node",
    "human_review_node",
]