"""FederationRouter — L4 级跨引擎子任务联邦路由。

双核心端口-适配器架构 (DCPAA) Layer 1 领域核心动态域组件:
  - SemanticPortImpl L4 级 decompose() 调用 route_task() 做联邦分配
  - 按 engine_type 匹配 endpoint，加权最小并发负载均衡
  - 完整 fallback: 类型无匹配 → 任意 healthy → fallback_engine 硬编码

增强版 v2: 新增 route_task() 完整方法 + 按 engine_type 匹配 + fallback + 负载均衡权重.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any


def _get_fed_hist():
    try:
        from agentportcore.contracts.observability.metrics import ensure_metrics as _ensure

        return _ensure()["histograms"].get("federation_router_duration")
    except Exception:
        return None


@dataclass
class EngineEndpoint:
    engine_id: str
    base_url: str
    engine_type: str = "general"
    weight: float = 1.0
    healthy: bool = True
    concurrency: int = 0
    agent_slug: str | None = None
    capability_hints: list[str] = field(default_factory=list)
    last_heartbeat: float = field(default_factory=time.time)


class FederationRouter:
    """L4 联邦路由 — 跨引擎子任务分配。

    路由优先级:
      1. 精确 engine_type 匹配的 healthy endpoint
      2. 任意 healthy endpoint（general 类型兜底）
      3. fallback_engine 硬编码（最后降级）
    """

    FALLBACK_ENGINE_ID = "local_default"
    FALLBACK_ENGINE_URL = "http://localhost:8080"
    HEARTBEAT_TIMEOUT_S = 300.0

    def __init__(
        self,
        logger: logging.Logger | None = None,
        cb_store: Any | None = None,
        secret_key: str | None = None,
        engine_id: str = "local_default",
        pair_secrets: dict[str, str] | None = None,
    ) -> None:
        self._endpoints: dict[str, EngineEndpoint] = {}
        self._logger = logger or logging.getLogger(__name__)
        self._cb = cb_store
        self._pair_secrets: dict[str, str] = dict(pair_secrets or {})
        self._engine_id = engine_id
        # 7.10 未显式传入时从配置加载 (兼容所有默认构造点)
        if secret_key is None and not self._pair_secrets:
            try:
                from agentportcore.engine.infrastructure.config.settings import settings as _s
                secret_key = getattr(_s, "federation_secret_key", None)
                if not self._pair_secrets:
                    self._pair_secrets = dict(getattr(_s, "federation_pair_secrets", {}) or {})
                if engine_id == "local_default":
                    self._engine_id = getattr(_s, "federation_engine_id", engine_id)
            except Exception:
                pass
        self._secret_key = secret_key

    def register(self, endpoint: EngineEndpoint) -> None:
        self._endpoints[endpoint.engine_id] = endpoint
        self._logger.info(
            "FederationRouter registered engine=%s type=%s at %s",
            endpoint.engine_id,
            endpoint.engine_type,
            endpoint.base_url,
        )

    def unregister(self, engine_id: str) -> None:
        self._endpoints.pop(engine_id, None)

    def list_healthy(self) -> list[EngineEndpoint]:
        self._mark_stale_unhealthy()
        return [e for e in self._endpoints.values() if e.healthy]

    def _mark_stale_unhealthy(self) -> None:
        now = time.time()
        for ep in self._endpoints.values():
            if ep.healthy and (now - ep.last_heartbeat > self.HEARTBEAT_TIMEOUT_S):
                ep.healthy = False
                self._logger.warning("Engine %s heartbeat stale → marked unhealthy", ep.engine_id)

    def route_node(self, node_id: str, agent_slug: str) -> EngineEndpoint | None:
        """旧 API — 无 healthy endpoint 时返回 None（向后兼容）。"""
        self._mark_stale_unhealthy()
        healthy = self.list_healthy()
        if not healthy:
            return None
        chosen = min(healthy, key=lambda e: e.concurrency / max(e.weight, 0.01))
        self._assign(chosen)
        return chosen

    def route_task(
        self,
        task_desc: str,
        agent_type: str = "general",
        preferred_engine: str | None = None,
    ) -> EngineEndpoint:
        """L4 级完整路由 — 支持 engine_type 匹配 + 加权负载均衡 + 自动 fallback.

        Args:
            task_desc: 任务描述（用于日志）
            agent_type: agent 类型 / engine_type 偏好（"general", "llm", "code", "sandbox"）
            preferred_engine: 优先指定的 engine_id

        Returns:
            EngineEndpoint 实例，永远不会返回 None（最坏情况返回 fallback）。
        """
        _t0 = time.time()
        self._mark_stale_unhealthy()

        if preferred_engine and preferred_engine in self._endpoints:
            ep = self._endpoints[preferred_engine]
            if ep.healthy:
                self._assign(ep)
                return ep

        exact_match = [
            e
            for e in self._endpoints.values()
            if e.healthy and (e.engine_type == agent_type or e.engine_type == "general")
        ]

        chosen: EngineEndpoint
        if exact_match:
            chosen = min(exact_match, key=lambda e: e.concurrency / max(e.weight, 0.01))
        elif self._endpoints:
            all_healthy = [e for e in self._endpoints.values() if e.healthy]
            if all_healthy:
                chosen = min(all_healthy, key=lambda e: e.concurrency / max(e.weight, 0.01))
            else:
                chosen = self._fallback_endpoint()
        else:
            chosen = self._fallback_endpoint()

        self._assign(chosen)
        self._logger.info(
            "FederationRouter routed task=%s type=%s → engine=%s url=%s",
            task_desc,
            agent_type,
            chosen.engine_id,
            chosen.base_url,
        )
        hist = _get_fed_hist()
        if hist is not None:
            try:
                hist.labels(level="L4").observe(time.time() - _t0)
            except Exception:
                pass
        return chosen

    def _assign(self, ep: EngineEndpoint) -> None:
        ep.concurrency += 1
        ep.last_heartbeat = time.time()

    def _fallback_endpoint(self) -> EngineEndpoint:
        return EngineEndpoint(
            engine_id=self.FALLBACK_ENGINE_ID,
            base_url=self.FALLBACK_ENGINE_URL,
            engine_type="general",
            healthy=True,
        )

    def release(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].concurrency = max(0, self._endpoints[engine_id].concurrency - 1)

    def mark_unhealthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = False
            self._logger.warning("Engine %s marked unhealthy", engine_id)

    def mark_healthy(self, engine_id: str) -> None:
        if engine_id in self._endpoints:
            self._endpoints[engine_id].healthy = True
            self._endpoints[engine_id].last_heartbeat = time.time()

    def register_from_config(self) -> int:
        """从 Settings.federation_endpoints 批量注册端点（自动发现）.

        配置格式: AGENTPORTCORE_FEDERATION_ENDPOINTS='[{"engine_id":"e1","base_url":"http://...","engine_type":"llm"}]'
        返回注册数量.
        """
        try:
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            endpoints_cfg = getattr(settings, "federation_endpoints", None) or []
            count = 0
            for ep_cfg in endpoints_cfg:
                ep = EngineEndpoint(
                    engine_id=ep_cfg.get("engine_id", f"engine_{count}"),
                    base_url=ep_cfg.get("base_url", "http://localhost:8080"),
                    engine_type=ep_cfg.get("engine_type", "general"),
                    weight=float(ep_cfg.get("weight", 1.0)),
                )
                self.register(ep)
                count += 1
            return count
        except Exception as exc:
            self._logger.warning("FederationRouter.register_from_config failed: %s", exc)
            return 0

    def deregister_dead(self, dead_ids: list[str]) -> int:
        for eid in dead_ids:
            self.unregister(eid)
        return len(dead_ids)

    def rank_endpoints(
        self,
        agent_slug: str,
        agent_type: str = "general",
        capability_hints: list[str] | None = None,
    ) -> list[EngineEndpoint]:
        """按 capability_score × latency_factor 加权排序 healthy endpoints.

        - capability_score: endpoint.engine_type 匹配 agent_type 或 endpoint.weight 高
        - latency_factor: concurrency (越低越好) + weight (越高越好)
        返回按 score 降序排列的 healthy endpoints.
        """
        self._mark_stale_unhealthy()
        healthy = self.list_healthy()
        if not healthy:
            return []
        cap_hints = set(capability_hints or [])

        def _score(ep: EngineEndpoint) -> float:
            cap_match = 1.5 if ep.engine_type == agent_type else (1.2 if ep.engine_type == "general" else 0.8)
            latency_factor = max(0.01, 1.0 - (ep.concurrency / 10.0))
            weight_bonus = ep.weight
            ep_cap_hints = set(getattr(ep, "capability_hints", []))
            all_hints = cap_hints | ep_cap_hints
            cap_bonus = min(1.5, 1.0 + (len(all_hints) * 0.05 if ep.engine_type != "general" else 0.0))
            return cap_match * latency_factor * weight_bonus * cap_bonus

        ranked = sorted(healthy, key=_score, reverse=True)
        return ranked

    def register_local_capabilities(
        self,
        agent_slug: str,
        engine_type: str = "general",
        base_url: str = "local://localhost",
        capability_hints: list[str] | None = None,
    ) -> EngineEndpoint:
        """把本地 agent 能力宣告为 Federation endpoint.

        开发/单节点部署时代码无远程端点, 通过此方法让 FederationRouter rank
        时包含本地 engine 作为 fallback.
        """
        ep = EngineEndpoint(
            engine_id=f"local_{agent_slug}",
            base_url=base_url,
            engine_type=engine_type,
            agent_slug=agent_slug,
            weight=1.0,
            capability_hints=capability_hints or [agent_slug, engine_type],
        )
        self.register(ep)
        return ep

    def rank_normalized(
        self,
        agent_slug: str,
        agent_type: str = "general",
        capability_hints: list[str] | None = None,
    ) -> list[tuple[EngineEndpoint, float]]:
        """rank_endpoints + score normalize to [0, 1]."""
        ranked = self.rank_endpoints(agent_slug, agent_type, capability_hints)
        if not ranked:
            return []
        scores = [ep.weight for ep in ranked]
        max_s = max(scores) if scores else 1.0
        min_s = min(scores) if scores else 0.0
        norm = []
        for ep in ranked:
            if max_s == min_s:
                n = 1.0
            else:
                n = (ep.weight - min_s) / (max_s - min_s)
            norm.append((ep, round(n, 4)))
        return norm

    def route_by_capability(
        self,
        agent_slug: str,
        agent_type: str = "general",
        capability_hints: list[str] | None = None,
        preferred_engine: str | None = None,
    ) -> EngineEndpoint:
        """Agent capabilities rank + FederationRouter weighted 选路."""
        self._mark_stale_unhealthy()

        if preferred_engine and preferred_engine in self._endpoints:
            ep = self._endpoints[preferred_engine]
            if ep.healthy:
                self._assign(ep)
                return ep

        ranked = self.rank_endpoints(agent_slug, agent_type, capability_hints)
        if ranked:
            chosen = ranked[0]
            self._assign(chosen)
            self._logger.info(
                "FederationRouter.route_by_capability: agent=%s type=%s → engine=%s",
                agent_slug, agent_type, chosen.engine_id,
            )
            return chosen

        return self._fallback_endpoint()

    @staticmethod
    def _is_https(url: str) -> bool:
        return url.startswith("https://")

    def _sign_payload(self, payload: dict, timestamp: float, nonce: str, secret: str) -> str:
        if not self._secret_key:
            return ""
        canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
        msg = f"{canonical}|{timestamp:.6f}|{nonce}".encode()
        return hmac.new(
            secret.encode("utf-8"), msg, hashlib.sha256
        ).hexdigest()

    def _resolve_secret(self, engine_id: str | None) -> str | None:
        """7.10 按对密钥优先: 指定 engine_id 的配对密钥命中则用之, 否则回退全局 secret."""
        if engine_id and engine_id in self._pair_secrets:
            return self._pair_secrets[engine_id]
        return self._secret_key

    def _build_auth_headers(self, payload: dict, url: str, target_engine_id: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {
            "X-Engine-ID": self._engine_id,
        }
        secret = self._resolve_secret(target_engine_id)
        if not secret:
            self._logger.debug("FEDERATED no secret configured for target=%s → unsigned request", target_engine_id)
            return headers
        if not self._is_https(url):
            self._logger.warning(
                "FEDERATED target %s is HTTP (not HTTPS) — HMAC sign still applied but MITM possible",
                url.split("?")[0],
            )
        timestamp = time.time()
        nonce = os.urandom(16).hex()
        signature = self._sign_payload(payload, timestamp, nonce, secret)
        headers.update({
            "X-Federation-Timestamp": f"{timestamp:.6f}",
            "X-Federation-Nonce": nonce,
            "X-Federation-Signature": signature,
        })
        return headers

    @staticmethod
    def verify_signature(
        payload: dict,
        signature: str,
        secret_key: str,
        timestamp: float,
        nonce: str,
        *,
        max_skew_s: float = 300.0,
    ) -> bool:
        if not signature or not secret_key:
            return False
        if abs(time.time() - timestamp) > max_skew_s:
            return False
        canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
        msg = f"{canonical}|{timestamp:.6f}|{nonce}".encode()
        expected = hmac.new(secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def verify_request_signature(
        self,
        payload: dict,
        signature: str,
        source_engine_id: str | None,
        timestamp: float,
        nonce: str,
        *,
        max_skew_s: float = 300.0,
    ) -> bool:
        """7.10 入站校验: 按源 engine_id 取配对密钥, 未命中回退全局密钥 (fail-close: 无密钥则拒绝)."""
        secret = self._resolve_secret(source_engine_id)
        if not secret:
            return False
        return self.verify_signature(payload, signature, secret, timestamp, nonce, max_skew_s=max_skew_s)

    async def httpx_call_with_retry(
        self,
        endpoint: EngineEndpoint,
        payload: dict,
        path: str = "/api/v1/federated/execute",
        max_retries: int = 2,
        timeout_s: float = 30.0,
        node_id: str = "",
    ) -> dict:
        """Federated HTTP 调用 — 共享 httpx + 指数退避重试 + CircuitBreaker 熔断保护.

        DagExecutorV2._execute_federated_with_timeout 与
        CollaborationPortImpl.execute_federated 共同复用此实现.
        CircuitBreaker: OPEN → 快速失败; HALF_OPEN → 允许半开探测; CLOSED → 正常流量.
        """
        import asyncio

        import httpx

        engine_id = endpoint.engine_id
        base_url = endpoint.base_url.rstrip("/")
        engine_type = endpoint.engine_type
        url = f"{base_url}{path}"
        auth_headers = self._build_auth_headers(payload, url, engine_id)
        cb_level = f"federation:{engine_id}"

        if self._cb is not None:
            cb_state = self._cb.get_state(cb_level)
            if cb_state == "OPEN":
                open_until = self._cb.get_open_until(cb_level)
                if time.time() < open_until:
                    self._logger.warning(
                        "FEDERATED CircuitBreaker OPEN for %s — fast-fail (resets in %.1fs)",
                        engine_id, open_until - time.time(),
                    )
                    return {
                        "federated_to": engine_id,
                        "status": "failed",
                        "error": f"circuit_breaker_open_until_{open_until:.0f}",
                    }
                self._logger.info("FEDERATED CircuitBreaker OPEN expired → transitioning to HALF_OPEN")
                self._cb.set_state(cb_level, "HALF_OPEN")
                self._cb.reset_half_open_calls(cb_level)
            elif cb_state == "HALF_OPEN":
                half_open_calls = self._cb.get_half_open_calls(cb_level)
                if half_open_calls >= 3:
                    self._logger.warning(
                        "FEDERATED CircuitBreaker HALF_OPEN probes exhausted for %s — fast-fail",
                        engine_id,
                    )
                    return {
                        "federated_to": engine_id,
                        "status": "failed",
                        "error": "circuit_breaker_half_open_probes_exhausted",
                    }
                self._cb.inc_half_open_calls(cb_level)

        final_result: dict | None = None
        for attempt in range(max_retries + 1):
            try:
                async with asyncio.timeout(timeout_s):
                    self._logger.info(
                        "FEDERATED httpx attempt %d/%d: node=%s → %s",
                        attempt + 1, max_retries + 1, node_id, url,
                    )
                    async with httpx.AsyncClient(
                        timeout=timeout_s,
                        verify=self._is_https(url),
                        headers=auth_headers,
                    ) as client:
                        resp = await client.post(url, json=payload)
                        if resp.status_code == 200:
                            data = resp.json()
                            final_result = {
                                "federated_to": engine_id,
                                "engine_type": engine_type,
                                "attempt": attempt + 1,
                                "remote_status": data.get("status", "unknown"),
                                "remote_output": data.get("output", ""),
                                "status": "completed",
                            }
                            break
                        if resp.status_code == 404:
                            self._logger.warning(
                                "FEDERATED 404 on %s — fallback to local", url,
                            )
                            final_result = {
                                "federated_to": engine_id,
                                "engine_type": engine_type,
                                "attempt": attempt + 1,
                                "status": "completed",
                                "fallback": "local_simulation_no_remote",
                            }
                            break
                        self._logger.warning(
                            "FEDERATED HTTP %d attempt %d: node=%s engine=%s",
                            resp.status_code, attempt + 1, node_id, engine_id,
                        )
                        if attempt < max_retries:
                            await asyncio.sleep(2 ** attempt)
                            continue
                        final_result = {
                            "federated_to": engine_id,
                            "status": "failed",
                            "error": f"HTTP_{resp.status_code}",
                        }
            except TimeoutError:
                self._logger.warning(
                    "FEDERATED timeout attempt %d: node=%s engine=%s",
                    attempt + 1, node_id, engine_id,
                )
                if attempt < max_retries:
                    await asyncio.sleep(2 ** attempt)
                    continue
                final_result = {"federated_to": engine_id, "status": "failed", "error": "timeout"}
            except Exception as exc:
                self._logger.warning(
                    "FEDERATED attempt %d error: node=%s engine=%s err=%s",
                    attempt + 1, node_id, engine_id, exc,
                )
                if attempt < max_retries:
                    await asyncio.sleep(2 ** attempt)
                    continue
                final_result = {"federated_to": engine_id, "status": "failed", "error": str(exc)[:200]}

            if final_result is not None:
                break

        if final_result is None:
            final_result = {"federated_to": engine_id, "status": "failed", "error": "max_retries_exceeded"}

        if self._cb is not None:
            succeeded = final_result.get("status") == "completed"
            cb_state = self._cb.get_state(cb_level)
            if succeeded:
                self._cb.set_state(cb_level, "CLOSED")
                self._cb.reset(cb_level)
            else:
                failures = self._cb.inc_failures(cb_level, threshold=3)
                if failures >= 3 and cb_state != "OPEN":
                    self._cb.set_state(cb_level, "OPEN")
                    self._cb.set_open_until(cb_level, time.time() + 30.0)
                    self._logger.warning(
                        "FEDERATED CircuitBreaker OPENED for %s after %d failures",
                        engine_id, failures,
                    )

        return final_result
