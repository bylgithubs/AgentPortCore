from __future__ import annotations

import json
import time

import pytest

pytestmark = pytest.mark.asyncio


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.sets: dict[str, set] = {}
        self.ttl: dict[str, int] = {}

    async def get(self, key: str) -> bytes | None:
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value) -> None:
        self.store[key] = value if isinstance(value, (bytes, bytearray)) else str(value).encode()
        self.ttl[key] = int(ttl)

    async def incr(self, key: str) -> int:
        v = int(self.store.get(key, b"0")) + 1
        self.store[key] = str(v).encode()
        return v

    async def expire(self, key: str, ttl: int) -> int:
        self.ttl[key] = int(ttl)
        return 1

    async def sadd(self, key: str, *vals) -> int:
        s = self.sets.setdefault(key, set())
        before = len(s)
        for v in vals:
            s.add(v)
        return len(s) - before

    async def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()

    async def _get():
        return fake

    import agentportcore.engine.infrastructure.cache.redis_cache as rc

    monkeypatch.setattr(rc, "get_redis", _get)
    return fake


@pytest.fixture
def no_pg(monkeypatch):
    import agentportcore.engine.infrastructure.authz.risk_profile as rp_mod

    async def _read(*a, **k):
        return None

    async def _write(*a, **k):
        return None

    monkeypatch.setattr(rp_mod, "_read_profile_pg", _read)
    monkeypatch.setattr(rp_mod, "_write_profile_pg", _write)


def _patch_last_event_at(fake: _FakeRedis, uid: str, ago_seconds: float) -> None:
    key = f"authz:risk:profile:user:{uid}"
    raw = fake.store.get(key)
    if not raw:
        return
    data = json.loads(raw.decode())
    data["last_event_at"] = time.time() - ago_seconds
    fake.store[key] = json.dumps(data).encode()


async def test_constants_ordered():
    from agentportcore.engine.infrastructure.authz.risk_profile import RISK_LEVELS

    assert RISK_LEVELS == ("low", "elevated", "high")


async def test_default_low_mode_off_gate_always_allows(fake_redis, no_pg):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import abac_risk_gate, get_risk_level

    s = settings_mod.get_settings()
    assert s.authz_service_abac_mode == "off"
    assert await get_risk_level("u0") == "low"
    # mode=off 即使高风险也放行 (零行为变更)
    assert await abac_risk_gate(uid="u0", action="delete", resource_type="kb") is True


async def test_escalate_and_abac_enforce_blocks_sensitive(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        abac_risk_gate,
        escalate_risk,
        get_risk_level,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_service_abac_mode", "enforce")

    await escalate_risk("u1", "elevated", reason="test", tenant_id="t1")
    assert await get_risk_level("u1") == "elevated"
    # elevated 限制 delete/manage/share, 放行 read
    assert await abac_risk_gate(uid="u1", action="delete", resource_type="kb") is False
    assert await abac_risk_gate(uid="u1", action="read", resource_type="kb") is True

    await escalate_risk("u1", "high", reason="test", tenant_id="t1")
    assert await get_risk_level("u1") == "high"
    # high 额外限制 invoke/write 等
    assert await abac_risk_gate(uid="u1", action="invoke", resource_type="mcp") is False
    assert await abac_risk_gate(uid="u1", action="read", resource_type="kb") is True


async def test_log_only_hits_but_still_allows(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        abac_risk_gate,
        escalate_risk,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_service_abac_mode", "log_only")

    await escalate_risk("u2", "high", reason="test")
    # log_only: 命中敏感动作仅记审计, 仍放行
    assert await abac_risk_gate(uid="u2", action="delete", resource_type="kb") is True


async def test_record_security_event_sliding_window_escalates(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        get_risk_level,
        record_security_event,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_risk_window_seconds", 60)
    monkeypatch.setattr(s, "authz_risk_elevated_threshold", 3)
    monkeypatch.setattr(s, "authz_risk_high_threshold", 10)
    monkeypatch.setattr(s, "authz_risk_cross_tenant_probes", 5)

    for _ in range(2):
        await record_security_event("u3", event_type="authz_deny", tenant_id="t1")
    assert await get_risk_level("u3") == "low"

    await record_security_event("u3", event_type="authz_deny", tenant_id="t1")
    assert await get_risk_level("u3") == "elevated"

    for _ in range(7):
        await record_security_event("u3", event_type="authz_deny", tenant_id="t1")
    assert await get_risk_level("u3") == "high"


async def test_cross_tenant_probes_escalate_high_early(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        get_risk_level,
        record_security_event,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_risk_elevated_threshold", 100)
    monkeypatch.setattr(s, "authz_risk_high_threshold", 100)
    monkeypatch.setattr(s, "authz_risk_cross_tenant_probes", 2)

    await record_security_event("u4", event_type="authz_deny", tenant_id="t1")
    assert await get_risk_level("u4") == "low"
    await record_security_event("u4", event_type="authz_deny", tenant_id="t2")
    assert await get_risk_level("u4") == "high"


async def test_decay_calm_period_downgrades(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        escalate_risk,
        get_risk_level,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_risk_decay_minutes", 30)

    await escalate_risk("u5", "high", reason="test")
    assert await get_risk_level("u5") == "high"

    _patch_last_event_at(fake_redis, "u5", 31 * 60)
    assert await get_risk_level("u5") == "elevated"

    _patch_last_event_at(fake_redis, "u5", 31 * 60)
    assert await get_risk_level("u5") == "low"


async def test_within_calm_period_no_decay(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        escalate_risk,
        get_risk_level,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_risk_decay_minutes", 30)

    await escalate_risk("u6", "elevated", reason="test")
    _patch_last_event_at(fake_redis, "u6", 10 * 60)
    assert await get_risk_level("u6") == "elevated"


async def test_redis_unavailable_degrades_to_low(monkeypatch):
    async def _none():
        return None

    import agentportcore.engine.infrastructure.cache.redis_cache as rc

    monkeypatch.setattr(rc, "get_redis", _none)

    import agentportcore.engine.infrastructure.authz.risk_profile as rp_mod

    async def _read(*a, **k):
        return None

    monkeypatch.setattr(rp_mod, "_read_profile_pg", _read)

    from agentportcore.engine.infrastructure.authz.risk_profile import (
        abac_risk_gate,
        get_risk_level,
    )

    assert await get_risk_level("u7") == "low"
    # 基础设施不可读 → 视为 low 放行, 不锁死全站
    assert await abac_risk_gate(uid="u7", action="delete", resource_type="kb") is True


async def test_detection_disabled_no_recording(fake_redis, no_pg, monkeypatch):
    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        get_risk_level,
        record_security_event,
    )

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_risk_detection_enabled", False)
    monkeypatch.setattr(s, "authz_risk_elevated_threshold", 1)

    for _ in range(5):
        await record_security_event("u8", event_type="authz_deny", tenant_id="t1")
    assert await get_risk_level("u8") == "low"
    # 未写入任何计数键
    assert not any("authz:risk:count:user:u8" in k for k in fake_redis.store)


async def test_escalate_does_not_downgrade(fake_redis, no_pg):
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        escalate_risk,
        get_risk_level,
    )

    await escalate_risk("u9", "high", reason="test")
    await escalate_risk("u9", "low", reason="should_not_downgrade")
    assert await get_risk_level("u9") == "high"

async def test_end_to_end_deny_escalation_drives_abac_block(fake_redis, no_pg, monkeypatch):
    """7.4.7 闭环端到端: record_authz_deny → record_security_event(异步) → risk_level 升级
    → abac_risk_gate(enforce) 拦截敏感动作, 放行非敏感动作."""
    import asyncio

    from agentportcore.engine.config import settings as settings_mod
    from agentportcore.engine.infrastructure.authz.audit import record_authz_deny
    from agentportcore.engine.infrastructure.authz.risk_profile import abac_risk_gate, get_risk_level

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "authz_service_abac_mode", "enforce")
    monkeypatch.setattr(s, "authz_risk_elevated_threshold", 3)

    for _ in range(3):
        record_authz_deny(
            resource_type="kb", resource_id="r-loop", uid="u-loop",
            action="read", tenant_id="t1", layer="rebac", reason="probe",
        )
    for _ in range(10):
        await asyncio.sleep(0)

    assert await get_risk_level("u-loop") == "elevated"
    assert await abac_risk_gate(uid="u-loop", action="delete", resource_type="kb") is False
    assert await abac_risk_gate(uid="u-loop", action="read", resource_type="kb") is True
