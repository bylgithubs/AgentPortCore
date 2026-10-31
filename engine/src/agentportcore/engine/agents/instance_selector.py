from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from loguru import logger


@dataclass
class InstanceCandidate:
    manifest_slug: str
    instance_id: str | None
    instance_score: float
    is_default: bool
    share_scope: str
    success_rate_7d: float = 0.0
    runtime_available: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_slug": self.manifest_slug,
            "instance_id": self.instance_id,
            "instance_score": self.instance_score,
            "is_default": self.is_default,
            "share_scope": self.share_scope,
            "success_rate_7d": self.success_rate_7d,
            "runtime_available": self.runtime_available,
        }


def _scope_priority(scope: str) -> float:
    return {"private": 0.0, "department": 0.3, "tenant": 0.6, "public": 0.9}.get(scope, 0.9)


async def select_best_instances_for_agents(
    agent_slugs: list[str],
    *,
    uid: str,
    tenant_id: str = "default",
    department_id: str = "default",
) -> dict[str, InstanceCandidate]:
    """对每个骨架 slug 选择最优的 AgentConfigInstance (Layer B).

    打分公式 (升级后):
        score = is_default * 2.0
              + owner_match * 1.5
              - scope_priority * 0.3
              + success_rate * 0.3      (24h 成功率, from capability_graph)
              - runtime_load * 0.2      (运行时负载, from capability_graph, 负载高则扣分)
    """
    from agentportcore.engine.application.deps import get_agent_config_instance_repo

    _cap_graph = None
    try:
        from agentportcore.engine.domain.dynamic.services.capability_graph import get_capability_graph
        _cap_graph = get_capability_graph()
    except Exception:
        pass

    try:
        instance_port = get_agent_config_instance_repo()
        all_visible = await instance_port.list_visible(
            tenant_id=tenant_id,
            user_id=uid,
            department_id=department_id,
        )
    except Exception as exc:
        logger.debug(f"[Layer B] instance list_visible failed: {exc}, using empty fallback")
        all_visible = []

    result: dict[str, InstanceCandidate] = {}

    for slug in agent_slugs:
        same_manifest = [i for i in all_visible if i.manifest_slug == slug]

        if not same_manifest:
            result[slug] = InstanceCandidate(
                manifest_slug=slug,
                instance_id=None,
                instance_score=0.5,
                is_default=False,
                share_scope="public",
                success_rate_7d=0.5,
                runtime_available=True,
            )
            continue

        scored: list[tuple[Any, float, float, float]] = []
        for inst in same_manifest:
            base_score = 0.0
            base_score += 2.0 if inst.is_default else 0.0
            base_score += 1.5 if str(inst.owner_user_id) == uid else 0.0
            scope_val = inst.share_policy.scope.value
            base_score -= _scope_priority(scope_val) * 0.3

            inst_id_str = str(inst.instance_id) if inst.instance_id else None
            sr = 0.5
            runtime_load = 0.0
            if _cap_graph is not None and inst_id_str:
                try:
                    snap = _cap_graph.get_snapshot(slug, inst_id_str)
                    sr = snap.success_rate
                    runtime_load = snap.runtime_load
                except Exception:
                    pass

            base_score += sr * 0.3
            base_score -= min(runtime_load, 1.0) * 0.2
            scored.append((inst, round(base_score, 4), sr, runtime_load))

        scored.sort(key=lambda x: x[1], reverse=True)
        best, best_score, best_sr, best_load = scored[0]

        result[slug] = InstanceCandidate(
            manifest_slug=slug,
            instance_id=str(best.instance_id),
            instance_score=best_score,
            is_default=best.is_default,
            share_scope=best.share_policy.scope.value,
            success_rate_7d=best_sr,
            runtime_available=best_load < 0.9,
        )
        logger.debug(
            f"[Layer B] {slug} → instance={result[slug].instance_id} "
            f"(score={best_score}, default={best.is_default}, "
            f"scope={best.share_policy.scope.value}, sr={best_sr:.2f}, load={best_load:.2f})"
        )

    return result
