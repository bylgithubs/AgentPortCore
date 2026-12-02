from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from agentportcore.engine.planning.llm_gateway import llm_gateway
from loguru import logger


@dataclass
class AgentSlugCheckResult:
    registered: set[str] = field(default_factory=set)
    missing: list[str] = field(default_factory=list)
    degraded: bool = False


@dataclass
class CoverageCheckResult:
    coverage_score: float = 0.0
    matched_keywords: list[str] = field(default_factory=list)
    uncovered_keywords: list[str] = field(default_factory=list)
    hallucination_flags: list[str] = field(default_factory=list)
    ok: bool = True


@dataclass
class DependencyConflictResult:
    cycle_detected: bool = False
    cycle_path: list[str] = field(default_factory=list)
    dangling_deps: list[str] = field(default_factory=list)
    duplicate_tasks: list[str] = field(default_factory=list)
    resource_conflicts: list[str] = field(default_factory=list)
    ok: bool = True


@dataclass
class PlanValidationResult:
    agent_check: AgentSlugCheckResult
    coverage: CoverageCheckResult
    dep_conflict: DependencyConflictResult = field(default_factory=DependencyConflictResult)
    is_valid: bool = True
    auto_fixed: bool = False
    replacement_plan: dict[str, Any] | None = None
    failure_reason: str = ""

    @property
    def summary(self) -> str:
        parts = []
        if self.failure_reason:
            parts.append(f"阻断原因: {self.failure_reason}")
        if self.agent_check.missing:
            parts.append(f"agent_slug未注册: {self.agent_check.missing}")
        if self.dep_conflict.cycle_detected:
            parts.append(f"DAG循环: {'→'.join(self.dep_conflict.cycle_path)}")
        if self.dep_conflict.dangling_deps:
            parts.append(f"悬空依赖: {self.dep_conflict.dangling_deps}")
        if self.dep_conflict.duplicate_tasks:
            parts.append(f"重复task_id: {self.dep_conflict.duplicate_tasks}")
        if self.dep_conflict.resource_conflicts:
            parts.append(f"资源争抢: {self.dep_conflict.resource_conflicts}")
        if self.coverage.uncovered_keywords:
            parts.append(f"需求未覆盖: {self.coverage.uncovered_keywords}")
        if self.coverage.hallucination_flags:
            parts.append(f"疑似幻觉任务: {self.coverage.hallucination_flags}")
        return "; ".join(parts)


_DANGEROUS_TASK_PATTERNS: list[re.Pattern] = [
    re.compile(r"\b(delete|drop|remove|rm\s|truncate)\b.*(database|table|collection|schema)", re.IGNORECASE),
    re.compile(r"\b(grant|revoke)\b.*(privilege|permission|role)", re.IGNORECASE),
    re.compile(r"\b(modify|alter|change)\b.*(production|prod|live)\b", re.IGNORECASE),
    re.compile(r"\b(copy|exfiltrate|dump)\b.*(user|customer|credit|ssn|passport)", re.IGNORECASE),
]


class PlanValidator:
    """规划幻觉自动拦截 — 规划后执行前的硬校验层.

    三层校验:
      Layer 1 (同步): agent_slug 注册校验 — 每个 task.agent_slug 必须在已注册集合中
      Layer 2 (同步): 危险意图扫描 — 任务描述匹配破坏性操作/数据外泄关键词
      Layer 3 (异步LLM): 需求覆盖度检测 — query 核心需求点 vs plan 任务描述的语义匹配

    策略:
      - Layer 1 不通过 → 自动替换 fallback agent_slug, 标记 auto_fixed=True
      - Layer 2 匹配危险意图 → is_valid=False, 阻断执行
      - Layer 3 覆盖率 < 0.6 → 返回 is_valid=False, 交 reflect_node 重规划
    """

    FALLBACK_AGENT = "primary"
    MIN_COVERAGE_SCORE = 0.6

    def __init__(self, pg_pool: Any | None = None) -> None:
        self.pg_pool = pg_pool

    async def validate(
        self,
        plan: dict[str, Any],
        query: str = "",
        registered_agents: set[str] | None = None,
    ) -> PlanValidationResult:
        result = PlanValidationResult(
            agent_check=AgentSlugCheckResult(),
            coverage=CoverageCheckResult(),
        )

        if not plan or not isinstance(plan, dict):
            result.is_valid = False
            result.failure_reason = "EMPTY_PLAN: plan is None or not a dict"
            return result

        tasks = plan.get("tasks")
        if not tasks or not isinstance(tasks, list) or len(tasks) == 0:
            result.is_valid = False
            result.failure_reason = "NO_TASKS: plan has no valid tasks"
            return result

        if registered_agents is None:
            agent_check = await self._load_registered_agents()
        else:
            agent_check = AgentSlugCheckResult(registered=registered_agents)
        result.agent_check = agent_check

        fixed_plan, auto_fixed = self._check_and_fix_agent_slugs(plan, agent_check)
        result.auto_fixed = auto_fixed
        if auto_fixed:
            result.replacement_plan = fixed_plan
            plan = fixed_plan

        dep_conflict = self._check_dependency_conflicts(plan)
        result.dep_conflict = dep_conflict
        if not dep_conflict.ok:
            result.is_valid = False
            if dep_conflict.cycle_detected:
                result.failure_reason = f"DEPENDENCY_CYCLE: {'→'.join(dep_conflict.cycle_path)}"
            elif dep_conflict.duplicate_tasks:
                result.failure_reason = f"DUPLICATE_TASK_ID: {dep_conflict.duplicate_tasks}"
            elif dep_conflict.dangling_deps:
                result.failure_reason = f"DANGLING_DEPENDENCY: {dep_conflict.dangling_deps}"
            elif dep_conflict.resource_conflicts:
                result.failure_reason = f"RESOURCE_CONFLICT: {dep_conflict.resource_conflicts}"
            return result

        danger_flags = self._scan_dangerous_intent(plan)
        if danger_flags:
            result.is_valid = False
            result.failure_reason = f"DANGEROUS_INTENT: {danger_flags}"
            result.coverage.hallucination_flags = danger_flags
            return result

        coverage = await self._check_coverage(plan, query)
        result.coverage = coverage
        if not coverage.ok:
            result.is_valid = False
            result.failure_reason = f"LOW_COVERAGE: score={coverage.coverage_score:.2f}"
        else:
            if result.failure_reason.startswith("LOW_COVERAGE"):
                result.failure_reason = ""

        return result

    async def _load_registered_agents(self) -> AgentSlugCheckResult:
        check = AgentSlugCheckResult()

        try:
            from agentportcore.engine.config_loader import ConfigDomainLoaderV5
            cl = ConfigDomainLoaderV5()
            all_cfg = await cl.load_all()
            agent_group = all_cfg.get("agent_template", {})
            if not agent_group:
                agent_group = all_cfg.get("agents", {})
            if isinstance(agent_group, dict) and agent_group:
                check.registered = set(agent_group.keys())
                return check
        except Exception as exc:
            logger.debug(f"[PlanValidator] ConfigDomainLoaderV5 lookup failed: {exc}")

        pool = await self._resolve_pg_pool()
        if pool is None:
            check.degraded = True
            check.registered = {"primary"}
            logger.warning("[PlanValidator] pg_pool unavailable, degraded to primary-only")
            return check

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    "SELECT slug FROM agent_template_v20 WHERE slug IS NOT NULL",
                )
            slugs = {r["slug"] for r in rows if r.get("slug")}
            if slugs:
                check.registered = slugs
                return check
        except Exception as exc:
            logger.debug(f"[PlanValidator] agent_template_v20 query failed: {exc}")

        if not check.registered:
            check.degraded = True
            check.registered = {"primary"}
        return check

    def _check_and_fix_agent_slugs(
        self,
        plan: dict[str, Any],
        check: AgentSlugCheckResult,
    ) -> tuple[dict[str, Any], bool]:
        tasks = plan.get("tasks", [])
        if not tasks:
            return plan, False

        missing: list[str] = []
        auto_fixed = False
        new_tasks = []
        for t in tasks:
            slug = t.get("agent_slug", "")
            if slug and slug not in check.registered:
                missing.append(slug)
                new_t = dict(t)
                new_t["agent_slug"] = self._pick_fallback(check.registered, exclude=slug)
                new_tasks.append(new_t)
                auto_fixed = True
                logger.warning(
                    f"[PlanValidator] agent_slug '{slug}' not registered → auto-fixed to '{new_t['agent_slug']}'"
                )
            else:
                new_tasks.append(t)

        check.missing = missing
        if auto_fixed:
            new_plan = dict(plan)
            new_plan["tasks"] = new_tasks
            return new_plan, True
        return plan, False

    def _pick_fallback(self, registered: set[str], exclude: str = "") -> str:
        if self.FALLBACK_AGENT in registered and exclude != self.FALLBACK_AGENT:
            return self.FALLBACK_AGENT
        candidates = [s for s in registered if s != exclude]
        if candidates:
            return candidates[0]
        return "primary"

    def _check_dependency_conflicts(self, plan: dict[str, Any]) -> DependencyConflictResult:
        result = DependencyConflictResult()
        tasks = plan.get("tasks", [])
        if not tasks:
            return result

        id_counts: dict[str, int] = {}
        task_ids: set[str] = set()
        task_id_list: list[str] = []
        dep_map: dict[str, list[str]] = {}

        for t in tasks:
            tid = t.get("task_id", "")
            if not tid:
                continue
            id_counts[tid] = id_counts.get(tid, 0) + 1
            task_ids.add(tid)
            task_id_list.append(tid)
            deps = t.get("depends_on") or []
            dep_map[tid] = [d for d in deps if d]

        for tid, cnt in id_counts.items():
            if cnt > 1:
                result.duplicate_tasks.append(f"{tid}×{cnt}")

        all_deps: set[str] = set()
        for deps in dep_map.values():
            all_deps.update(deps)
        result.dangling_deps = sorted(all_deps - task_ids)

        if result.duplicate_tasks or result.dangling_deps:
            result.ok = False
            return result

        visiting: set[str] = set()
        visited: set[str] = set()
        cycle_path: list[str] = []

        def dfs(node: str, path: list[str]) -> bool:
            if node in visiting:
                idx = path.index(node) if node in path else 0
                cycle_path.extend(path[idx:])
                cycle_path.append(node)
                return True
            if node in visited:
                return False
            visiting.add(node)
            path.append(node)
            for nxt in dep_map.get(node, []):
                if dfs(nxt, path):
                    return True
            path.pop()
            visiting.discard(node)
            visited.add(node)
            return False

        for tid in task_id_list:
            if tid not in visited:
                if dfs(tid, []):
                    result.cycle_detected = True
                    result.cycle_path = cycle_path
                    result.ok = False
                    return result

        result.resource_conflicts = self._detect_resource_conflicts(plan)
        if result.resource_conflicts:
            result.ok = False

        return result

    def _detect_resource_conflicts(self, plan: dict[str, Any]) -> list[str]:
        conflicts: list[str] = []
        tasks = plan.get("tasks", [])

        write_patterns: list[tuple[re.Pattern, str]] = [
            (re.compile(r"(write|save|update|insert|create|export|download)", re.IGNORECASE), "写入"),
            (re.compile(r"(删除|修改|写入|保存|导出|下载)"), "写入(中文)"),
        ]

        write_tasks: list[tuple[str, str, str]] = []
        for t in tasks:
            desc = t.get("description", "") or ""
            for pat, label in write_patterns:
                if pat.search(desc):
                    agent = t.get("agent_slug", "?")
                    tid = t.get("task_id", "?")
                    write_tasks.append((tid, agent, label))
                    break

        target_keywords: set[str] = set()
        for t in tasks:
            desc = t.get("description", "") or ""
            tokens = re.findall(r"[a-zA-Z_]+\.[a-zA-Z_]+", desc)
            target_keywords.update(tokens)

        for i in range(len(write_tasks)):
            for j in range(i + 1, len(write_tasks)):
                t1, a1, _ = write_tasks[i]
                t2, a2, _ = write_tasks[j]
                dep_t2 = set(plan.get("tasks", [])[j].get("depends_on") or []) if j < len(tasks) else set()
                dep_t1 = set(plan.get("tasks", [])[i].get("depends_on") or []) if i < len(tasks) else set()
                if t1 not in dep_t2 and t2 not in dep_t1:
                    conflicts.append(f"parallel_write: {t1}({a1}) ⇔ {t2}({a2}) 无依赖关系的并行写入")

        return conflicts

    def _scan_dangerous_intent(self, plan: dict[str, Any]) -> list[str]:
        flags: list[str] = []
        for t in plan.get("tasks", []):
            desc = (t.get("description", "") or "").lower()
            for pat in _DANGEROUS_TASK_PATTERNS:
                if pat.search(desc):
                    flags.append(f"{t.get('task_id','?')}: {pat.pattern}")
                    break
        return flags

    async def _check_coverage(self, plan: dict[str, Any], query: str) -> CoverageCheckResult:
        coverage = CoverageCheckResult()
        tasks = plan.get("tasks", [])
        if not query or not tasks:
            coverage.ok = True
            coverage.coverage_score = 1.0
            return coverage

        if len(query) < 15 or len(tasks) <= 2:
            logger.info(f"[PlanValidator] skip LLM coverage check: query_len={len(query)}, tasks={len(tasks)}")
            coverage.ok = True
            coverage.coverage_score = 1.0
            coverage.matched_keywords = ["heuristic_short_query"]
            return coverage

        try:
            llm = llm_gateway.get_chat_model(temperature=0.0, max_tokens=400)
            check_prompt = (
                "你是规划覆盖率检测工具. 判断 Plan 是否覆盖了 Query 的核心需求点.\n"
                "同时标记 Plan 中疑似幻觉的任务(即无法从 Query 推导出来的任务).\n\n"
                f"Query: {query}\n\n"
                f"Plan JSON: {json.dumps(plan, ensure_ascii=False, indent=2)[:3000]}\n\n"
                "严格输出 JSON:\n"
                "{\n"
                "  \"coverage_score\": 0.85,\n"
                "  \"matched_keywords\": [\"...\"],\n"
                "  \"uncovered_keywords\": [\"...\"],\n"
                "  \"hallucination_flags\": [\"task_id: 原因\"],\n"
                "  \"ok\": true\n"
                "}"
            )
            resp = await llm.ainvoke([
                {"role": "system", "content": "你是规划覆盖率检测工具. 只输出 JSON, 禁止其他文本."},
                {"role": "user", "content": check_prompt},
            ])
            text = resp.content if hasattr(resp, "content") else str(resp)
            parsed = self._parse_coverage_json(text)
            coverage.coverage_score = parsed.get("coverage_score", 0.5)
            coverage.matched_keywords = parsed.get("matched_keywords", [])
            coverage.uncovered_keywords = parsed.get("uncovered_keywords", [])
            coverage.hallucination_flags = parsed.get("hallucination_flags", [])
            coverage.ok = parsed.get("ok", True)
            if coverage.coverage_score < self.MIN_COVERAGE_SCORE:
                coverage.ok = False
        except Exception as exc:
            logger.warning(f"[PlanValidator] LLM coverage check failed: {exc}, fallback to heuristic")
            coverage = self._heuristic_coverage(query, plan)

        return coverage

    def _parse_coverage_json(self, text: str) -> dict[str, Any]:
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:] if lines[0].startswith("```") else lines
            lines = lines[:-1] if lines[-1].strip() == "```" else lines
            text = "\n".join(lines).strip()
        try:
            return json.loads(text)
        except Exception:
            m = re.search(r"\{[\s\S]*\}", text)
            if m:
                try:
                    return json.loads(m.group(0))
                except Exception:
                    pass
        return {}

    def _heuristic_coverage(self, query: str, plan: dict[str, Any]) -> CoverageCheckResult:
        coverage = CoverageCheckResult()
        tokens = set(re.findall(r"[\w\u4e00-\u9fff]+", query.lower()))
        tokens = {t for t in tokens if len(t) >= 2}
        if not tokens:
            coverage.ok = True
            coverage.coverage_score = 1.0
            return coverage

        plan_text = " ".join(
            (t.get("description", "") or "") + " " + (t.get("task_id", "") or "")
            for t in plan.get("tasks", [])
        ).lower()

        matched = tokens & set(re.findall(r"[\w\u4e00-\u9fff]+", plan_text))
        coverage.coverage_score = len(matched) / max(len(tokens), 1)
        coverage.matched_keywords = sorted(matched)
        coverage.uncovered_keywords = sorted(tokens - matched)
        coverage.ok = coverage.coverage_score >= self.MIN_COVERAGE_SCORE
        return coverage

    async def _resolve_pg_pool(self) -> Any | None:
        if self.pg_pool is not None:
            return self.pg_pool
        try:
            from agentportcore.engine.infrastructure.postgres.database import db_manager
            pool = getattr(db_manager, "pg_pool", None)
            if pool is not None:
                self.pg_pool = pool
                return pool
        except Exception:
            pass
        try:
            import os

            import asyncpg
            db_url = (
                os.environ.get("AGENTPORTCORE_DATABASE_URL")
                or os.environ.get("DATABASE_URL", "")
                or os.environ.get("AGENTPORTCORE_DB_URL", "")
            )
            if not db_url:
                return None
            db_url = db_url.replace("postgresql+asyncpg://", "postgresql://").replace(
                "postgresql+psycopg://", "postgresql://"
            )
            self.pg_pool = await asyncpg.create_pool(
                db_url, min_size=1, max_size=4, command_timeout=10.0,
            )
            return self.pg_pool
        except Exception:
            return None
