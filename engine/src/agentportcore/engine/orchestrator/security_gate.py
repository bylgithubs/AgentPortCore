from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, TypedDict

from agentportcore.engine.planning.risk_governance import (
    RiskLevel,
    get_risk_governance_engine,
    load_governance_config_from_pg,
)
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from loguru import logger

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
                    "SELECT config_value FROM agentportcore.unified_runtime_config "
                    "WHERE config_group = 'security'"
                )
                row = cur.fetchone()
                if row and row[0]:
                    pg_cfg = row[0]
                    if isinstance(pg_cfg, dict):
                        cfg.update(pg_cfg)
                    if isinstance(cfg.get("high_risk_actions"), list):
                        cfg["high_risk_actions"] = cfg["high_risk_actions"]
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


def _build_dangerous_patterns(high_risk_actions: list[str]) -> list[re.Pattern]:
    if not high_risk_actions:
        return list(_DEFAULT_DANGEROUS_TASK_PATTERNS)
    patterns: list[re.Pattern] = []
    for action in high_risk_actions:
        if isinstance(action, str) and action.strip():
            patterns.append(re.compile(rf"\b{re.escape(action.strip())}\b", re.IGNORECASE))
    return patterns if patterns else list(_DEFAULT_DANGEROUS_TASK_PATTERNS)


_PATTERNS_CACHE_TTL_SECONDS = 60.0
_patterns_cache: list[re.Pattern] | None = None
_patterns_cache_ts: float = 0.0


def _get_dangerous_patterns() -> list[re.Pattern]:
    """返回编译后的危险模式，带 60s TTL 缓存，避免每次调用都查 Postgres.

    unified_runtime_config 可能在运行期变更，TTL 保证配置在 60s 内传播，
    同时消除高频调用下的重复连接/编译开销。
    """
    global _patterns_cache, _patterns_cache_ts
    now = time.monotonic()
    if _patterns_cache is not None and (now - _patterns_cache_ts) < _PATTERNS_CACHE_TTL_SECONDS:
        return _patterns_cache
    cfg = _load_security_config()
    patterns = _build_dangerous_patterns(cfg.get("high_risk_actions", []))
    _patterns_cache = patterns
    _patterns_cache_ts = now
    return patterns


class SecurityGateState(TypedDict, total=False):
    plan: dict[str, Any]
    uid: str
    project_id: int | None
    thread_id: str | None
    run_id: str | None
    complexity_level: str | None
    high_risk_tasks: list[str]
    risk_levels: list[dict[str, Any]]
    max_risk_level: int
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
    if patterns is None:
        patterns = _get_dangerous_patterns()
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


async def risk_assess_node(state: SecurityGateState) -> dict[str, Any]:
    """分级风险评估节点 — 替代原 high_risk_detect.

    对每个 task 调用 RiskGovernanceEngine.assess_tool，结合复杂度等级
    计算最终风险等级，输出 risk_levels 列表与 max_risk_level。
    """
    plan = state.get("plan", {})
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    complexity_level = state.get("complexity_level")

    engine = get_risk_governance_engine()
    gov_cfg = await load_governance_config_from_pg()
    if gov_cfg:
        engine.load_config(gov_cfg)

    assessments = engine.assess_plan(tasks, complexity_level)

    desc_high_risk = _detect_high_risk_tasks(plan)
    for a in assessments:
        if a.task_id in desc_high_risk and a.risk_level < RiskLevel.L2_APPROVAL:
            a.risk_level = RiskLevel.L2_APPROVAL
            a.requires_approval = True
            a.reason = (a.reason + "; description high-risk pattern") if a.reason else "description high-risk pattern"

    high_risk_tasks = [a.task_id for a in assessments if a.risk_level >= RiskLevel.L2_APPROVAL]
    max_level = max((a.risk_level.value for a in assessments), default=RiskLevel.L0_AUTO.value)

    risk_levels_serialized = [
        {
            "task_id": a.task_id,
            "tool_name": a.tool_name,
            "risk_level": a.risk_level.value,
            "risk_name": a.risk_level.name,
            "reason": a.reason,
            "requires_approval": a.requires_approval,
            "requires_review": a.requires_review,
        }
        for a in assessments
    ]

    log_entry = {
        "stage": "risk_assess",
        "complexity_level": complexity_level,
        "total_tasks": len(assessments),
        "high_risk_count": len(high_risk_tasks),
        "max_risk_level": max_level,
        "high_risk_tasks": high_risk_tasks,
    }
    logger.info(
        f"[SecurityGate] risk_assess: max_level={RiskLevel(max_level).name} "
        f"high_risk={len(high_risk_tasks)}/{len(assessments)}"
    )

    return {
        "high_risk_tasks": high_risk_tasks,
        "risk_levels": risk_levels_serialized,
        "max_risk_level": max_level,
        "security_log": [log_entry],
    }


async def high_risk_detect_node(state: SecurityGateState) -> dict[str, Any]:
    """兼容旧接口 — 委托给 risk_assess_node."""
    result = await risk_assess_node(state)
    return {
        "high_risk_tasks": result["high_risk_tasks"],
        "security_log": result["security_log"],
    }


async def pii_mask_node(state: SecurityGateState) -> dict[str, Any]:
    from agentportcore.engine.planning.execution_service import ExecutionService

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

    passed = False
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
        logger.error(
            f"[SecurityGate] permission_check error, fail-close (blocked): uid={uid} "
            f"project_id={project_id} thread_id={thread_id} run_id={run_id}: {exc}",
            exc_info=True,
        )
        passed = False
        reason = f"check_error_fail_close: {exc}"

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
    """分级人工审批节点.

    L0_AUTO (0)      → 自动通过，无需审批
    L1_THRESHOLD (1) → 自动通过（参数阈值内安全）
    L2_APPROVAL (2)  → 仅审批高危 task
    L3_REVIEW (3)    → 全量 review，interrupt 等待人工确认
    """
    high_risk = state.get("high_risk_tasks", [])
    has_risk_data = "max_risk_level" in state or "risk_levels" in state
    if has_risk_data:
        max_level = state.get("max_risk_level", RiskLevel.L0_AUTO.value)
    elif high_risk:
        max_level = RiskLevel.L2_APPROVAL.value
    else:
        max_level = RiskLevel.L0_AUTO.value

    if max_level <= RiskLevel.L1_THRESHOLD.value:
        log_entry = {
            "stage": "human_review",
            "max_risk_level": max_level,
            "approved": True,
            "mode": "auto_pass",
        }
        logger.info(f"[SecurityGate] human_review: auto_pass (max_level={max_level})")
        return {
            "needs_human_review": False,
            "human_approved": True,
            "security_log": [log_entry],
        }

    if not high_risk:
        return {"needs_human_review": False, "human_approved": True}

    plan = state.get("plan", {})
    risk_levels = state.get("risk_levels", [])

    if max_level >= RiskLevel.L3_REVIEW.value:
        review_payload = {
            "mode": "full_review",
            "high_risk_tasks": high_risk,
            "risk_levels": risk_levels,
            "plan_summary": {
                "task_count": len(plan.get("tasks", [])),
                "synthesis_task_id": plan.get("synthesis_task_id", ""),
            },
            "message": (
                f"[L3 REVIEW] 检测到 {len(high_risk)} 个高危任务需全量审核: {high_risk}. "
                "回复 {\"approved\": true} 继续执行, {\"approved\": false} 终止."
            ),
        }
    else:
        review_payload = {
            "mode": "approval",
            "high_risk_tasks": high_risk,
            "risk_levels": [r for r in risk_levels if r.get("task_id") in high_risk],
            "message": (
                f"[L2 APPROVAL] 检测到 {len(high_risk)} 个高危任务需审批: {high_risk}. "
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
        "max_risk_level": max_level,
        "approved": approved,
        "mode": review_payload["mode"],
    }
    logger.info(f"[SecurityGate] human_review: mode={review_payload['mode']} approved={approved}")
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
      START → risk_assess → pii_mask → permission_check → human_review → END
    """
    sg = StateGraph(SecurityGateState)
    sg.add_node("risk_assess", risk_assess_node)
    sg.add_node("high_risk_detect", high_risk_detect_node)
    sg.add_node("pii_mask", pii_mask_node)
    sg.add_node("permission_check", permission_check_node)
    sg.add_node("human_review", human_review_node)

    sg.add_edge(START, "risk_assess")
    sg.add_edge("risk_assess", "pii_mask")
    sg.add_edge("pii_mask", "permission_check")
    sg.add_conditional_edges("permission_check", _route_after_permission)
    sg.add_conditional_edges("human_review", _route_after_human_review)

    return sg.compile()


__all__ = [
    "SecurityGateState",
    "build_security_gate",
    "high_risk_detect_node",
    "human_review_node",
    "permission_check_node",
    "pii_mask_node",
    "risk_assess_node",
]
