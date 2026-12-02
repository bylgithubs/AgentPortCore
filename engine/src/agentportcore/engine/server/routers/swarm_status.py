"""swarm 状态查询 API —— 供前端 SwarmMonitor 面板使用.

GET /v1/swarm/status       → 整体配置 + 运行时状态
GET /v1/swarm/agents      → 已注册 agent 列表 + subagent capability
GET /v1/swarm/federation  → Federation 远程 agent 状态
GET /v1/swarm/canary      → canary 灰度分流统计
GET /v1/swarm/checkpoints → checkpoint 存储统计 + 清理任务状态
"""

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agentportcore.engine.config.settings import get_settings

router = APIRouter(prefix="/swarm", tags=["swarm"])


def _effective_swarm_mode() -> tuple[str, int]:
    """与 core.py create_run 对齐的实际生效 mode / canary 百分比.

    灰度总开关 swarm_gray_enabled=False 时, canary/shadow 回退为 on (未分流),
    此时 canary 百分比固定为 0, 避免监控面板展示与运行时实际行为不一致.
    """
    s = get_settings()
    mode = getattr(s, "swarm_mode", "off")
    gray = getattr(s, "swarm_gray_enabled", False)
    if not gray and mode in ("canary", "shadow"):
        mode = "on"
    canary_pct = getattr(s, "swarm_canary_percent", 10) if mode == "canary" else 0
    return mode, canary_pct


class SwarmStatusResponse(BaseModel):
    mode: str
    canary_percent: int
    total_agents: int
    enabled_agents: int
    checkpoint_enabled: bool
    checkpointer_type: str
    checkpoint_cleanup_running: bool
    federation_remote_agents: list[str]
    active_parallel_threads: int
    uptime_since: float | None = None
    started_at: str | None = None


class AgentInfo(BaseModel):
    slug: str
    is_local: bool
    is_subagent_capable: bool
    has_handoff_tools: bool
    has_remote_dispatch: bool


@router.get("/status")
async def get_swarm_status() -> SwarmStatusResponse:
    mode, canary_pct = _effective_swarm_mode()

    local_slugs = ["chatbot", "legal_reviewer", "risk_assessor", "critic",
                   "deep_researcher", "subagent", "deep_agent"]

    remote_slugs: list[str] = []
    try:
        from agentportcore.engine.agents.swarm.remote_handoff import scan_remote_agents
        remote_slugs = scan_remote_agents()
    except Exception:
        pass

    checkpoint_enabled = False
    checkpointer_type = "none"
    cleanup_running = False
    try:
        from agentportcore.engine.agents.swarm.swarm import _last_checkpointer_resolve
        info = _last_checkpointer_resolve()
        checkpoint_enabled = info.get("connected", False)
        checkpointer_type = info.get("type", "unknown")
    except Exception:
        pass

    try:
        from agentportcore.engine.agents.swarm.checkpoint_cleanup import _cleanup_state
        cleanup_running = _cleanup_state.get("running", False)
    except Exception:
        pass

    active_parallel = 0
    try:
        from agentportcore.engine.agents.swarm.swarm import _active_parallel_groups
        active_parallel = len(_active_parallel_groups)
    except Exception:
        pass

    return SwarmStatusResponse(
        mode=mode,
        canary_percent=canary_pct,
        total_agents=len(local_slugs) + len(remote_slugs),
        enabled_agents=len(local_slugs) + len(remote_slugs),
        checkpoint_enabled=checkpoint_enabled,
        checkpointer_type=checkpointer_type,
        checkpoint_cleanup_running=cleanup_running,
        federation_remote_agents=remote_slugs,
        active_parallel_threads=active_parallel,
        uptime_since=time.time() - _START_TIME,
        started_at=_START_TIME_ISO,
    )


@router.get("/agents")
async def list_swarm_agents() -> list[AgentInfo]:
    local_slugs = ["chatbot", "legal_reviewer", "risk_assessor", "critic",
                   "deep_researcher", "subagent", "deep_agent"]

    remote_slugs: list[str] = []
    try:
        from agentportcore.engine.agents.swarm.remote_handoff import scan_remote_agents
        remote_slugs = scan_remote_agents()
    except Exception:
        pass

    agent_infos: list[AgentInfo] = []

    for slug in local_slugs:
        agent_infos.append(AgentInfo(
            slug=slug,
            is_local=True,
            is_subagent_capable=slug in ("chatbot", "critic", "legal_reviewer"),
            has_handoff_tools=True,
            has_remote_dispatch=False,
        ))

    for slug in remote_slugs:
        agent_infos.append(AgentInfo(
            slug=slug,
            is_local=False,
            is_subagent_capable=False,
            has_handoff_tools=False,
            has_remote_dispatch=True,
        ))

    return agent_infos


@router.get("/federation")
async def get_federation_detail() -> dict[str, Any]:
    try:
        from agentportcore.engine.agents.swarm.remote_handoff import get_federation_status
        return get_federation_status()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Federation status unavailable: {exc}")


class CanaryBucketStat(BaseModel):
    bucket_id: int
    hit_count: int
    target: str


@router.get("/canary")
async def get_canary_stats() -> dict[str, Any]:
    mode, pct = _effective_swarm_mode()

    buckets = []
    for i in range(100):
        target = "swarm" if i < pct else "legacy"
        buckets.append(CanaryBucketStat(bucket_id=i, hit_count=0, target=target))

    canary_stats: dict[str, Any] = {
        "mode": mode,
        "canary_percent": pct,
        "buckets": [b.model_dump() for b in buckets],
        "canary_bucket_range": list(range(pct)),
        "legacy_bucket_range": list(range(pct, 100)),
    }

    return canary_stats


@router.get("/checkpoints")
async def get_checkpoint_stats() -> dict[str, Any]:
    stats: dict[str, Any] = {
        "checkpointer_type": "none",
        "connected": False,
        "cleanup_task_running": False,
        "cleanup_interval_s": 3600,
        "retention_hours": {"keep_latest": 72, "delete": 168},
        "total_threads_tracked": 0,
        "last_cleanup_cycle": None,
    }

    try:
        from agentportcore.engine.agents.swarm.swarm import _last_checkpointer_resolve
        info = _last_checkpointer_resolve()
        stats["checkpointer_type"] = info.get("type", "unknown")
        stats["connected"] = info.get("connected", False)
    except Exception:
        pass

    try:
        from agentportcore.engine.agents.swarm.checkpoint_cleanup import _cleanup_state
        stats["cleanup_task_running"] = _cleanup_state.get("running", False)
        stats["last_cleanup_cycle"] = _cleanup_state.get("last_cycle")
    except Exception:
        pass

    try:
        from agentportcore.engine.agents.swarm.swarm import _active_parallel_groups
        stats["total_threads_tracked"] = len(_active_parallel_groups)
    except Exception:
        pass

    return stats


_START_TIME = time.time()
_START_TIME_ISO = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_START_TIME))
