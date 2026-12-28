from __future__ import annotations

import json
import time
from typing import Any

from loguru import logger

# 主体风险等级 (7.4.7): low → elevated → high, 驱动 ABAC 自动收紧
RISK_LEVELS = ("low", "elevated", "high")
RISK_LOW = "low"
RISK_ELEVATED = "elevated"
RISK_HIGH = "high"

_KEY_PROFILE = "authz:risk:profile:{st}:{sid}"
_KEY_COUNT = "authz:risk:count:{st}:{sid}:{bucket}"
_KEY_TENANTS = "authz:risk:tenants:{st}:{sid}:{bucket}"
_PROFILE_TTL = 300

# ABAC 收紧动作集 (7.4.7: 敏感操作强制二次认证/审批、限制高密级、触发 review)
_ELEVATED_RESTRICTED_ACTIONS = frozenset({"delete", "manage", "share"})
_HIGH_RESTRICTED_ACTIONS = frozenset(
    {"delete", "manage", "share", "sandbox_execute", "write_mcp", "write", "invoke"}
)


def _risk_gate_actions(level: str) -> frozenset[str]:
    """矩阵7: 某风险等级下被收紧 (禁止) 的动作集.

    表为全量真源 (authz_risk_gate_rules), 未加载时回退代码常量, 不放宽.
    """
    try:
        from .matrix_store import matrix_store

        actions = matrix_store.get_risk_gate_actions(level)
    except Exception:
        actions = None
    if actions is not None:
        return actions
    return _HIGH_RESTRICTED_ACTIONS if level == RISK_HIGH else _ELEVATED_RESTRICTED_ACTIONS


def _cfg() -> Any | None:
    try:
        from agentportcore.engine.config.settings import get_settings

        return get_settings()
    except Exception:
        return None


def _detection_enabled() -> bool:
    c = _cfg()
    return True if c is None else bool(c.authz_risk_detection_enabled)


async def _redis() -> Any | None:
    if not _detection_enabled():
        return None
    try:
        from agentportcore.engine.infrastructure.cache.redis_cache import get_redis

        return await get_redis()
    except Exception:
        return None


def _level_index(level: str) -> int:
    try:
        return RISK_LEVELS.index(level)
    except ValueError:
        return 0


def _profile_key(subject_type: str, subject_id: str) -> str:
    return _KEY_PROFILE.format(st=subject_type, sid=subject_id)


def _bucket_key(pattern: str, subject_type: str, subject_id: str, bucket: int) -> str:
    return pattern.format(st=subject_type, sid=subject_id, bucket=bucket)


def _audit(action: str, subject_type: str, subject_id: str, level: str, reason: str, tenant_id: str) -> None:
    try:
        from agentportcore.engine.infrastructure.audit import audit_logger

        audit_logger.log(
            action=action,
            resource_type="authz",
            resource_id=f"{subject_type}:{subject_id}",
            actor_id=subject_id or "unknown",
            metadata={
                "layer": "abac",
                "risk_level": level,
                "reason": reason,
                "tenant_id": tenant_id,
            },
            is_security_event=True,
        )
    except Exception:
        pass


def _metrics_incr(name: str, labels: dict[str, str]) -> None:
    try:
        from agentportcore.engine.application.deps import metrics

        metrics.incr(name, labels=labels)
    except Exception:
        pass


async def _read_profile_pg(subject_id: str, subject_type: str) -> str | None:
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import RiskProfile
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            row = await db.execute(
                select(RiskProfile.risk_level).where(
                    RiskProfile.subject_type == subject_type,
                    RiskProfile.subject_id == subject_id,
                )
            )
            return row.scalar_one_or_none()
    except Exception as exc:
        logger.debug(f"[risk] pg read failed: {exc}")
        return None


async def _write_profile_pg(
    subject_type: str, subject_id: str, level: str, *, reason: str, tenant_id: str, last_event_at: float
) -> None:
    try:
        from datetime import datetime, timezone

        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import RiskProfile
        from sqlalchemy import select

        async with db_manager.session() as db:
            row = await db.execute(
                select(RiskProfile).where(
                    RiskProfile.subject_type == subject_type,
                    RiskProfile.subject_id == subject_id,
                )
            )
            rp = row.scalar_one_or_none()
            ts = datetime.fromtimestamp(last_event_at, tz=timezone.utc)
            if rp is not None:
                rp.risk_level = level
                rp.reason = reason
                if tenant_id:
                    rp.tenant_id = tenant_id
                rp.last_event_at = ts
            else:
                db.add(
                    RiskProfile(
                        subject_type=subject_type,
                        subject_id=subject_id,
                        tenant_id=tenant_id or "global",
                        risk_level=level,
                        reason=reason,
                        last_event_at=ts,
                    )
                )
            await db.commit()
    except Exception as exc:
        logger.debug(f"[risk] pg write failed: {exc}")


async def _load_level(r: Any | None, subject_type: str, subject_id: str) -> str:
    if r is not None:
        try:
            raw = await r.get(_profile_key(subject_type, subject_id))
            if raw:
                data = json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
                if data.get("level") in RISK_LEVELS:
                    return data["level"]
        except Exception as exc:
            logger.debug(f"[risk] redis read failed: {exc}")
    pg_level = await _read_profile_pg(subject_id, subject_type)
    if pg_level in RISK_LEVELS:
        return pg_level
    return RISK_LOW


async def _set_profile(
    r: Any | None,
    subject_type: str,
    subject_id: str,
    level: str,
    *,
    reason: str,
    tenant_id: str,
    last_event_at: float | None,
    audit_action: str,
) -> None:
    evt = last_event_at if last_event_at is not None else time.time()
    data = {"level": level, "reason": reason, "updated_at": time.time(), "last_event_at": evt}
    if r is not None:
        try:
            await r.setex(_profile_key(subject_type, subject_id), _PROFILE_TTL, json.dumps(data))
        except Exception as exc:
            logger.debug(f"[risk] redis write failed: {exc}")
    await _write_profile_pg(
        subject_type, subject_id, level, reason=reason, tenant_id=tenant_id, last_event_at=evt
    )
    _audit(audit_action, subject_type, subject_id, level, reason, tenant_id)


async def get_risk_level(
    subject_id: str, *, subject_type: str = "user", tenant_id: str = ""
) -> str:
    """读取主体 risk_level (Redis 热 → PG 持久化 → 默认 low).

    读取时惰性触发观察期回落 (decay). 任一存储故障均降级为 low 放行, 避免基础设施故障锁死全站.
    """
    if not subject_id:
        return RISK_LOW
    r = await _redis()
    level = await _load_level(r, subject_type, subject_id)
    if level != RISK_LOW:
        await decay_risk_if_calm(subject_id, subject_type=subject_type, tenant_id=tenant_id)
        level = await _load_level(r, subject_type, subject_id)
    return level


async def escalate_risk(
    subject_id: str,
    target: str,
    *,
    reason: str,
    tenant_id: str = "",
    subject_type: str = "user",
) -> str:
    """提升 risk_level (不降级). 写 Redis + PG + 审计(abac 层)."""
    if target not in RISK_LEVELS or not subject_id:
        return RISK_LOW
    r = await _redis()
    current = await _load_level(r, subject_type, subject_id)
    if _level_index(target) <= _level_index(current):
        return current
    await _set_profile(
        r, subject_type, subject_id, target,
        reason=reason, tenant_id=tenant_id, last_event_at=time.time(),
        audit_action="authz.risk_escalate",
    )
    _metrics_incr("agentportcore_authz_risk_escalate", {"level": target})
    return target


async def decay_risk_if_calm(
    subject_id: str, *, subject_type: str = "user", tenant_id: str = ""
) -> None:
    """观察期 (authz_risk_decay_minutes) 内无新安全事件 → risk_level 回落一级 (7.4.7)."""
    if not subject_id:
        return
    cfg = _cfg()
    if cfg is None:
        return
    r = await _redis()
    level = await _load_level(r, subject_type, subject_id)
    if level == RISK_LOW:
        return
    last = 0.0
    if r is not None:
        try:
            raw = await r.get(_profile_key(subject_type, subject_id))
            if raw:
                data = json.loads(raw.decode() if isinstance(raw, (bytes, bytearray)) else raw)
                last = float(data.get("last_event_at") or 0)
        except Exception:
            pass
    if last <= 0:
        return
    if time.time() - last < cfg.authz_risk_decay_minutes * 60:
        return
    new_level = RISK_LEVELS[max(0, _level_index(level) - 1)]
    await _set_profile(
        r, subject_type, subject_id, new_level,
        reason="decay_calm_period", tenant_id=tenant_id, last_event_at=time.time(),
        audit_action="authz.risk_decay",
    )
    _metrics_incr("agentportcore_authz_risk_decay", {"level": new_level})


async def record_security_event(
    subject_id: str,
    *,
    event_type: str,
    tenant_id: str = "",
    detail: dict[str, Any] | None = None,
    subject_type: str = "user",
) -> None:
    """记录一次安全异常事件, 滑动窗口计数命中阈值则升级 risk_level (7.4.7).

    规则: 窗口内授权失败次数 ≥ elevated_threshold → elevated;
    ≥ high_threshold 或跨租户探测租户数 ≥ cross_tenant_probes → high.
    Redis 不可用时仅 debug, 不阻塞主流程.
    """
    if not subject_id:
        return
    cfg = _cfg()
    if cfg is None or not cfg.authz_risk_detection_enabled:
        return
    r = await _redis()
    if r is None:
        return
    window = max(1, int(cfg.authz_risk_window_seconds))
    bucket = int(time.time() // window)
    try:
        cnt = await r.incr(_bucket_key(_KEY_COUNT, subject_type, subject_id, bucket))
        await r.expire(_bucket_key(_KEY_COUNT, subject_type, subject_id, bucket), window + 5)
        tenant_cnt = 0
        if tenant_id:
            tkey = _bucket_key(_KEY_TENANTS, subject_type, subject_id, bucket)
            await r.sadd(tkey, tenant_id)
            await r.expire(tkey, window + 5)
            tenant_cnt = await r.scard(tkey)
    except Exception as exc:
        logger.debug(f"[risk] incr failed: {exc}")
        return

    target = RISK_LOW
    if cnt >= int(cfg.authz_risk_high_threshold) or tenant_cnt >= int(cfg.authz_risk_cross_tenant_probes):
        target = RISK_HIGH
    elif cnt >= int(cfg.authz_risk_elevated_threshold):
        target = RISK_ELEVATED
    if target == RISK_LOW:
        return

    current = await _load_level(r, subject_type, subject_id)
    if _level_index(target) > _level_index(current):
        reason = f"{event_type}:count={cnt},tenants={tenant_cnt}"
        if detail:
            reason = f"{reason},detail={detail}"
        await escalate_risk(
            subject_id, target, reason=reason, tenant_id=tenant_id, subject_type=subject_type
        )


# 资源密级 (7.4.6 ABAC 属性供给): 低 → 高, 驱动数据策略收紧
CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")
_CLASSIFICATION_INDEX = {c: i for i, c in enumerate(CLASSIFICATIONS)}

# restricted 资源仅系统角色可访问 (7.4: 高密级检索要求审计/合规角色)
_RESTRICTED_ALLOWED_ROLES = frozenset({"super_admin", "ops", "support"})
# confidential 及以上: 写类型动作 / 下载原文禁止 (7.4 数据策略)
_CONFIDENTIAL_WRITE_ACTIONS = frozenset({"write", "delete", "manage", "share", "download"})

# 矩阵8 rule_type 取值 (与 authz_classification_rules 表对齐)
_RULE_RESTRICTED_ALLOWED_ROLE = "restricted_allowed_role"
_RULE_CONFIDENTIAL_WRITE_ACTION = "confidential_write_action"


def _classification_rule_values(
    classification: str, rule_type: str, default: frozenset[str]
) -> frozenset[str]:
    """矩阵8: 某密级某类约束规则的值集合.

    表为全量真源 (authz_classification_rules), 未加载时回退代码常量, 不放宽.
    """
    try:
        from .matrix_store import matrix_store

        vals = matrix_store.get_classification_values(classification, rule_type)
    except Exception:
        vals = None
    return vals if vals is not None else default


def classification_index(value: str | None) -> int:
    return _CLASSIFICATION_INDEX.get((value or "internal").lower(), 1)


async def get_resource_classification(resource_type: str, resource_id: str) -> str:
    """供给 resource.classification 属性 (7.4.6).

    kb 优先取自身密级, 为 internal 时回退其归属 project 的密级 (project→kb 继承);
    project 取自身; 其余资源 / 查询失败 → 默认 internal (不改变现有行为).
    """
    if not resource_id or resource_type not in ("kb", "project"):
        return "internal"
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import KnowledgeBase, Project
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            if resource_type == "kb":
                row = await db.execute(
                    select(KnowledgeBase.classification, KnowledgeBase.project_id).where(
                        KnowledgeBase.id == resource_id
                    )
                )
                kb_row = row.first()
                if kb_row is None:
                    return "internal"
                cls, project_id = kb_row
                if cls and cls != "internal":
                    return cls
                if project_id:
                    prow = await db.execute(
                        select(Project.classification).where(Project.id == project_id)
                    )
                    pcls = prow.scalar_one_or_none()
                    if pcls:
                        return pcls
                return cls or "internal"
            row = await db.execute(select(Project.classification).where(Project.id == resource_id))
            return row.scalar_one_or_none() or "internal"
    except Exception as exc:
        logger.debug(f"[abac] classification lookup failed ({resource_type}:{resource_id}): {exc}")
        return "internal"


async def _user_system_role(uid: str) -> str:
    if not uid:
        return ""
    try:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import AppUser
        from sqlalchemy import select

        async with db_manager.read_session() as db:
            row = await db.execute(select(AppUser.role).where(AppUser.uid == uid))
            return row.scalar_one_or_none() or ""
    except Exception as exc:
        logger.debug(f"[abac] user role lookup failed ({uid}): {exc}")
        return ""


async def abac_risk_gate(
    *,
    uid: str,
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    tenant_id: str = "",
    mode: str | None = None,
) -> bool:
    """ABAC 收紧门 (7.4.6 / 7.4.7): 须在 ReBAC 通过后调用.

    - mode=off: 直接放行 (默认, 零行为变更)
    - 主体风险等级 elevated/high + 命中敏感动作: log_only 仅记审计放行, enforce 拒绝
    - 资源密级 restricted → 仅系统角色; confidential → 禁止写/下载: 同 mode 语义
    风险画像 / 密级属性不可读 → 视为 low/internal 放行, 避免基础设施故障锁死全站.

    mode 显式传入时优先 (authz-service 按请求 mode 收紧), 否则取全局配置.
    """
    cfg = _cfg()
    effective = mode if mode is not None else ("off" if cfg is None else cfg.authz_service_abac_mode)
    if effective == "off":
        return True

    level = await get_risk_level(uid, tenant_id=tenant_id)

    # 7.4.7 主体风险收紧
    if level != RISK_LOW:
        restricted = _risk_gate_actions(level)
        if action in restricted:
            _audit(
                "authz.abac_tighten", "user", uid, level,
                reason=f"restricted_action:{action}", tenant_id=tenant_id,
            )
            if effective == "enforce":
                return False

    # 7.4.6 资源密级数据策略收紧
    if resource_type in ("kb", "project") and resource_id:
        classification = await get_resource_classification(resource_type, resource_id)
        ci = classification_index(classification)
        deny = False
        reason = ""
        if ci >= classification_index("restricted"):
            role = await _user_system_role(uid)
            allowed_roles = _classification_rule_values(
                "restricted", _RULE_RESTRICTED_ALLOWED_ROLE, _RESTRICTED_ALLOWED_ROLES
            )
            if role not in allowed_roles:
                deny = True
                reason = f"restricted_classification:{classification}:role={role or 'unknown'}"
        elif ci >= classification_index("confidential") and action in _classification_rule_values(
            "confidential", _RULE_CONFIDENTIAL_WRITE_ACTION, _CONFIDENTIAL_WRITE_ACTIONS
        ):
            deny = True
            reason = f"confidential_write_action:{classification}:{action}"
        if deny:
            _audit(
                "authz.abac_tighten", "user", uid, level, reason=reason, tenant_id=tenant_id,
            )
            if effective == "enforce":
                return False

    return True


async def set_risk_level(
    subject_id: str,
    level: str,
    *,
    reason: str = "manual_adjust",
    tenant_id: str = "",
    subject_type: str = "user",
) -> str:
    """手动设置主体 risk_level (可升可降, 覆盖当前值), 供控制台/测试使用.

    写 Redis 热数据 + PG 持久化 + 审计, 立即可被 get_risk_level 读取.
    escalate_risk 仅升不降, 此函数用于任意级别覆盖 (含降级到 low).
    """
    if level not in RISK_LEVELS or not subject_id:
        return RISK_LOW
    r = await _redis()
    await _set_profile(
        r, subject_type, subject_id, level,
        reason=reason, tenant_id=tenant_id, last_event_at=time.time(),
        audit_action="authz.risk_manual",
    )
    return level