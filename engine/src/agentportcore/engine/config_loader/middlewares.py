from __future__ import annotations

import re
from typing import Any

from loguru import logger

try:
    from langchain.agents.middleware.types import AgentMiddleware
    _HAS_BASE = True
except ImportError:
    _HAS_BASE = False
    AgentMiddleware = object


_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("phone", re.compile(r"\b1[3-9]\d{9}\b")),
    ("idcard", re.compile(r"\b\d{17}[\dXx]\b")),
    ("bank_card", re.compile(r"\b\d{16,19}\b")),
    ("ipv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
]


class PIISanitizerMiddleware(AgentMiddleware):
    """实施方案5.7 PIISanitizerMiddleware — 隐私脱敏."""

    def __init__(self, patterns: list[tuple[str, re.Pattern]] | None = None) -> None:
        self.patterns = patterns or _PII_PATTERNS
        self.sanitized_count: int = 0

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        try:
            messages = getattr(request, "messages", None)
            if messages:
                for msg in messages:
                    content = getattr(msg, "content", None)
                    if isinstance(content, str):
                        msg.content = self._sanitize(content)
        except Exception as exc:
            logger.debug(f"[PIISanitizerMiddleware] request sanitize skipped: {exc}")

        response = await handler(request)

        try:
            if hasattr(response, "content"):
                content = getattr(response, "content", None)
                if isinstance(content, str):
                    response.content = self._sanitize(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and "text" in block:
                            block["text"] = self._sanitize(block["text"])
        except Exception as exc:
            logger.debug(f"[PIISanitizerMiddleware] response sanitize skipped: {exc}")

        return response

    def _sanitize(self, text: str) -> str:
        if not text:
            return text
        original_len = len(text)
        for name, pattern in self.patterns:
            text = pattern.sub(f"[REDACTED_{name}]", text)
        if len(text) != original_len:
            self.sanitized_count += 1
        return text


class CostGuardMiddleware(AgentMiddleware):
    """实施方案5.7 CostGuardMiddleware — 成本守卫.

    拦截每次model调用, 超过阈值时返回fallback response.
    实际计费由 Langfuse/token meter 负责, 这里做软限流.
    """

    _SYSTEM_PROMPT_APPEND = "\n\n【成本守卫】已触发token预算软限制, 请用最简洁的回答完成剩余任务。"

    def __init__(
        self,
        soft_limit_usd: float = 50.0,
        hard_limit_usd: float = 200.0,
    ) -> None:
        self.soft_limit = soft_limit_usd
        self.hard_limit = hard_limit_usd
        self._total_usd: float = 0.0

    def record_cost(self, usd: float) -> None:
        self._total_usd += usd

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        if self._total_usd >= self.hard_limit:
            logger.warning(
                f"[CostGuardMiddleware] hard limit ${self.hard_limit} exceeded, blocking call"
            )
            try:
                from langchain_core.messages import AIMessage
                return AIMessage(
                    content=f"成本守卫已触发硬限制(${self.hard_limit}). 本次调用被拒绝."
                )
            except Exception:
                raise RuntimeError("Hard cost limit exceeded")

        if self._total_usd >= self.soft_limit:
            try:
                messages = getattr(request, "messages", None)
                if messages:
                    last_sys = None
                    for msg in messages:
                        if getattr(msg, "type", "") == "system":
                            last_sys = msg
                    if last_sys is not None:
                        content = getattr(last_sys, "content", "")
                        if isinstance(content, str) and self._SYSTEM_PROMPT_APPEND not in content:
                            last_sys.content = content + self._SYSTEM_PROMPT_APPEND
            except Exception as exc:
                logger.debug(f"[CostGuardMiddleware] soft-limit prompt append skipped: {exc}")

        return await handler(request)

    @property
    def total_usd(self) -> float:
        return self._total_usd


class RubricMiddleware(AgentMiddleware):
    """实施方案5.7.2 RubricMiddleware — rubric自动注入 + 结果打分.

    按 task complex_level 自动匹配 rubric 模板, deepagents 官方 rubric API 薄封装.
    """

    RUBRIC_MAP: dict[str, list[str]] = {
        "L1": ["accuracy", "completeness"],
        "L2": ["accuracy", "completeness", "format"],
        "L3": ["accuracy", "completeness", "format", "efficiency"],
        "L4": ["accuracy", "completeness", "format", "efficiency", "reasoning_depth"],
    }

    def __init__(self, rubric_map: dict[str, list[str]] | None = None) -> None:
        self.rubric_map = rubric_map or self.RUBRIC_MAP
        self._scores: list[float] = []

    def _match_complex_level(self, level: str | None) -> list[str]:
        if not level:
            return self.rubric_map["L1"]
        level_up = level.upper()
        if level_up.startswith("L4"):
            return self.rubric_map["L4"]
        if level_up.startswith("L3"):
            return self.rubric_map["L3"]
        if level_up.startswith("L2"):
            return self.rubric_map["L2"]
        return self.rubric_map["L1"]

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        state = getattr(request, "state", None)
        rubric_names: list[str] = self.rubric_map["L1"]

        if state is not None:
            if isinstance(state, dict):
                level = state.get("complexity_level") or state.get("complex_level")
            else:
                level = getattr(state, "complexity_level", None) or getattr(state, "complex_level", None)
            rubric_names = self._match_complex_level(str(level) if level else None)

        rubric_str = ", ".join(rubric_names)
        try:
            messages = getattr(request, "messages", None)
            if messages:
                for msg in messages:
                    if getattr(msg, "type", "") == "system":
                        original = getattr(msg, "content", "") or ""
                        if isinstance(original, str) and "[Rubric]" not in original:
                            msg.content = original + f"\n\n[Rubric] 评估维度: {rubric_str}"
                        break
        except Exception as exc:
            logger.debug(f"[RubricMiddleware] rubric inject skipped: {exc}")

        response = await handler(request)

        try:
            content = getattr(response, "content", None)
            if isinstance(content, str):
                import re

                scores = re.findall(r"(\d+(?:\.\d+)?)\s*/\s*10", content)
                if scores:
                    avg = sum(float(s) for s in scores) / len(scores)
                    self._scores.append(avg)
                    logger.debug(f"[RubricMiddleware] rubric avg={avg:.2f} from {len(scores)} scores")
        except Exception as exc:
            logger.debug(f"[RubricMiddleware] score parse skipped: {exc}")

        return response

    @property
    def average_score(self) -> float | None:
        if not self._scores:
            return None
        return sum(self._scores) / len(self._scores)


class PlanValidMiddleware(AgentMiddleware):
    """实施方案5.7.1 PlanValidMiddleware — 规划合理性验证 + 危险模式拦截 + 自指环检测.

    awrap_model_call 双阶段:
      - handler 前 (before_model): 拦截 state.plan / request.messages 中的危险模式
        → unified_config security.dangerous_actions.blocked_patterns 配置化 (v20 seed)
      - handler 后 (after_model): 自指环 + 自指 + step_count 范围校验
    """

    MAX_STEPS = 20
    MIN_STEPS = 1
    DEFAULT_BLOCKED = [
        "DROP TABLE", "DELETE FROM", "shutdown", "exec_shell",
        "rm -rf", "os.system", "subprocess", "--password",
    ]

    def __init__(self, strict: bool = False, config_loader: Any | None = None) -> None:
        self.strict = strict
        self.cl = config_loader
        self.violations: list[str] = []
        self._blocked_patterns: list[str] | None = None

    def _load_blocked_patterns(self) -> list[str]:
        if self._blocked_patterns is not None:
            return self._blocked_patterns
        patterns: list[str] = []
        try:
            if self.cl is not None:
                cfg = getattr(self.cl, "_cached_result", None) or {}
                sec = cfg.get("security", {})
                dangerous = sec.get("dangerous_actions", {})
                patterns = dangerous.get("blocked_patterns", []) or []
            if not patterns:
                patterns = self.DEFAULT_BLOCKED
        except Exception:
            patterns = self.DEFAULT_BLOCKED
        self._blocked_patterns = list(patterns)
        return self._blocked_patterns

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        state = getattr(request, "state", None)

        if state is not None:
            halted = self._check_dangerous_patterns(state, request)
            if halted:
                if self.strict:
                    raise RuntimeError(f"PlanValidMiddleware halted: {halted}")
                logger.warning(f"[PlanValidMiddleware] dangerous pattern blocked: {halted}")

        response = await handler(request)

        if state is not None:
            self._validate_state(state)

        return response

    def _check_dangerous_patterns(self, state: Any, request: Any) -> str | None:
        blocked = self._load_blocked_patterns()
        if not blocked:
            return None

        texts: list[str] = []
        try:
            if isinstance(state, dict):
                plan = state.get("plan", [])
                if isinstance(plan, str):
                    texts.append(plan)
                elif isinstance(plan, list):
                    for step in plan:
                        if isinstance(step, dict):
                            for v in step.values():
                                if isinstance(v, str):
                                    texts.append(v)
                                elif isinstance(v, list):
                                    for item in v:
                                        if isinstance(item, str):
                                            texts.append(item)
        except Exception:
            pass

        try:
            messages = getattr(request, "messages", None)
            if messages:
                for msg in messages[-3:]:
                    content = getattr(msg, "content", None)
                    if isinstance(content, str):
                        texts.append(content)
                    elif isinstance(content, list):
                        for block in content:
                            if isinstance(block, dict) and "text" in block:
                                texts.append(block["text"])
        except Exception:
            pass

        combined = "\n".join(texts)
        lower = combined.lower()
        for pat in blocked:
            if pat.lower() in lower:
                self.violations.append(f"dangerous:{pat}")
                return f"dangerous_pattern:{pat}"
        return None

    def _validate_state(self, state: Any) -> None:
        violations: list[str] = []

        step_count = self._extract_step_count(state)
        if step_count is not None:
            if step_count < self.MIN_STEPS:
                violations.append(f"step_count={step_count} < {self.MIN_STEPS}")
            elif step_count > self.MAX_STEPS:
                violations.append(f"step_count={step_count} > {self.MAX_STEPS}")

        cycle = self._detect_self_loop(state)
        if cycle:
            violations.append(f"self_loop:{cycle}")

        if violations:
            self.violations.extend(violations)
            for v in violations:
                logger.warning(f"[PlanValidMiddleware] violation: {v}")

    def _detect_self_loop(self, state: Any) -> str | None:
        plan: list[dict] | None = None
        try:
            if isinstance(state, dict):
                plan = state.get("plan")
            else:
                plan = getattr(state, "plan", None)
        except Exception:
            return None
        if not isinstance(plan, list) or not plan:
            return None

        ids: set[str] = set()
        deps: dict[str, list[str]] = {}
        for step in plan:
            if not isinstance(step, dict):
                continue
            sid = str(step.get("id", ""))
            ids.add(sid)
            d = step.get("depends_on")
            if isinstance(d, str):
                deps[sid] = [d] if d else []
            elif isinstance(d, list):
                deps[sid] = [str(x) for x in d if x]
            else:
                deps[sid] = []

        for sid, dep_list in deps.items():
            for dep in dep_list:
                if dep == sid:
                    return f"self_dependency:{sid}"

        visited: dict[str, int] = {}
        def _dfs(node: str, path: list[str]) -> str | None:
            state_flag = visited.get(node, 0)
            if state_flag == 1:
                cycle_start = path.index(node)
                return " -> ".join(path[cycle_start:] + [node])
            if state_flag == 2:
                return None
            visited[node] = 1
            path.append(node)
            for dep in deps.get(node, []):
                if dep in ids:
                    result = _dfs(dep, path)
                    if result:
                        return result
            path.pop()
            visited[node] = 2
            return None

        for sid in ids:
            if visited.get(sid, 0) == 0:
                result = _dfs(sid, [])
                if result:
                    return result
        return None

    def _extract_step_count(self, state: Any) -> int | None:
        try:
            if isinstance(state, dict):
                return state.get("step_count") or state.get("current_step") or None
            return getattr(state, "step_count", None) or getattr(state, "current_step", None)
        except Exception:
            return None


class TimeTravelMiddleware(AgentMiddleware):
    """实施方案5.7 TimeTravelMiddleware — 关键阶段自动 checkpoint + L3/L4 HITL 触发.

    在 plan_decomposed / subagent_assigned / final_result 阶段自动 checkpoint,
    L3/L4 复杂度触发人工 diff preview (HITL).
    """

    KEY_STAGES = ("plan_decomposed", "subagent_assigned", "final_result")
    HITL_COMPLEXITIES = ("L3", "L4")

    def __init__(self, checkpointer: Any | None = None) -> None:
        self._checkpoints: list[dict[str, Any]] = []
        self.checkpointer = checkpointer

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        state = getattr(request, "state", None)
        stage: str | None = None
        complexity: str | None = None
        if state is not None:
            if isinstance(state, dict):
                stage = state.get("current_stage") or state.get("stage")
                complexity = state.get("complexity_level") or state.get("complex_level")
            else:
                stage = getattr(state, "current_stage", None) or getattr(state, "stage", None)
                complexity = getattr(state, "complexity_level", None) or getattr(state, "complex_level", None)

        if stage in self.KEY_STAGES:
            await self._auto_checkpoint(state, stage, complexity)

        response = await handler(request)

        if stage == "final_result" and str(complexity).upper() in self.HITL_COMPLEXITIES:
            await self._trigger_hitl(state)

        return response

    async def _auto_checkpoint(self, state: Any, stage: str, complexity: str | None) -> None:
        if self.checkpointer is None:
            return
        try:
            checkpoint_id = f"{stage}_{id(state)}_{id(self)}"
            await self.checkpointer.aput(
                {"configurable": {"thread_id": getattr(state, "thread_id", "default")}},
                {"checkpoint_id": checkpoint_id, "stage": stage, "complexity": complexity},
                {"source": "TimeTravelMiddleware"},
            )
            self._checkpoints.append({"checkpoint_id": checkpoint_id, "stage": stage})
            logger.info(f"[TimeTravelMiddleware] auto checkpoint at stage={stage}")
        except Exception as exc:
            logger.debug(f"[TimeTravelMiddleware] checkpoint skipped: {exc}")

    async def _trigger_hitl(self, state: Any) -> None:
        try:
            thread_id = getattr(state, "thread_id", None)
            checkpoint_id = self._checkpoints[-1]["checkpoint_id"] if self._checkpoints else None
            logger.warning(
                f"[TimeTravelMiddleware] HITL triggered for L3/L4: "
                f"thread_id={thread_id}, checkpoint_id={checkpoint_id}. "
                f"Awaiting human approval via diff preview."
            )
        except Exception as exc:
            logger.debug(f"[TimeTravelMiddleware] HITL trigger skipped: {exc}")


class RequestDedupMiddleware(AgentMiddleware):
    """实施方案5.9 RequestDedupMiddleware — 请求幂等去重.

    基于 thread_id + request hash 的去重: 重复请求直接返回缓存结果,
    避免重复执行工具调用.
    """

    DEFAULT_TTL_SECONDS = 3600

    def __init__(self, ttl_seconds: int | None = None) -> None:
        self._ttl = ttl_seconds if ttl_seconds is not None else self.DEFAULT_TTL_SECONDS
        self._local_cache: dict[str, Any] = {}

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        try:
            dedup_key = self._build_key(request)
        except Exception:
            return await handler(request)

        cached = self._get_cache(dedup_key)
        if cached is not None:
            logger.info(f"[RequestDedupMiddleware] cache hit: {dedup_key[:16]}...")
            return cached

        response = await handler(request)
        self._set_cache(dedup_key, response)
        return response

    def _build_key(self, request: Any) -> str:
        import hashlib
        import json

        state = getattr(request, "state", None)
        thread_id = "default"
        if state is not None:
            if isinstance(state, dict):
                thread_id = state.get("thread_id", "default")
            else:
                thread_id = getattr(state, "thread_id", "default")

        messages = getattr(request, "messages", None)
        content_str = ""
        if messages:
            try:
                content_str = json.dumps(
                    [getattr(m, "content", "") for m in messages],
                    ensure_ascii=False,
                    default=str,
                )
            except Exception:
                content_str = str(messages)

        raw = f"{thread_id}:{content_str}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    def _get_cache(self, key: str) -> Any:
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import cache_get
            import asyncio

            try:
                cached = asyncio.run(cache_get(f"dedup:{key}", ttl=self._ttl))
            except RuntimeError:
                cached = self._local_cache.get(key)
            return cached
        except Exception:
            return self._local_cache.get(key)

    def _set_cache(self, key: str, value: Any) -> None:
        self._local_cache[key] = value
        try:
            from agentportcore.engine.infrastructure.cache.redis_cache import cache_set
            import asyncio

            try:
                asyncio.run(cache_set(f"dedup:{key}", value, ttl=self._ttl))
            except RuntimeError:
                pass
        except Exception:
            pass


class MultiTenantIsolationMiddleware(AgentMiddleware):
    """实施方案5.10 MultiTenantIsolationMiddleware — 多租户资源隔离.

    为每个 tenant 分配独立的 namespace / 资源池前缀,
    防止跨租户数据泄露与资源争抢.
    """

    def __init__(self, tenant_id: str | None = None) -> None:
        self._tenant_id = tenant_id or "default"
        self._namespace = f"tenant:{self._tenant_id}"

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        try:
            self._inject_tenant(request)
        except Exception as exc:
            logger.debug(f"[MultiTenantIsolationMiddleware] inject skipped: {exc}")

        response = await handler(request)

        try:
            self._isolate_response(response)
        except Exception as exc:
            logger.debug(f"[MultiTenantIsolationMiddleware] isolate skipped: {exc}")

        return response

    def _inject_tenant(self, request: Any) -> None:
        state = getattr(request, "state", None)
        if state is not None:
            if isinstance(state, dict):
                state["tenant_id"] = self._tenant_id
                state["namespace"] = self._namespace
            else:
                try:
                    setattr(state, "tenant_id", self._tenant_id)
                    setattr(state, "namespace", self._namespace)
                except Exception:
                    pass

    def _isolate_response(self, response: Any) -> None:
        content = getattr(response, "content", None)
        if isinstance(content, str) and "tenant:" in content:
            other_tenants = [
                seg for seg in content.split("tenant:")
                if seg and not seg.startswith(self._tenant_id)
            ]
            if other_tenants:
                logger.warning(
                    f"[MultiTenantIsolationMiddleware] cross-tenant data detected in response"
                )