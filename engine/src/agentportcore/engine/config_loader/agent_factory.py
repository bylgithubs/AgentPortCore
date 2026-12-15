from __future__ import annotations

import asyncio
import logging
import warnings
from typing import Any

from loguru import logger

warnings.filterwarnings("ignore", message=".*RubricMiddleware.*beta.*")

logger = logging.getLogger(__name__)


class AgentFactory:
    """AgentFactory — 实施方案 Step 2 核心入口.

    所有配置从 PG unified_runtime_config 加载 (ConfigDomainLoader_v5).
    create_deep_agent 参数化 (deepagents>=0.7):
      - model=PG.model_router[complexity]
      - system_prompt=PlanLearning推荐 or PG默认模板
      - middleware=PG.middleware_chain[complexity]
      - subagents=conditional_activation(PG.subagent_activation_config)
      - skills=PlanLearning推荐 or PG.skills_config
      - checkpointer=AsyncPostgresSaver (实施方案 3.1 checkpoint)
      - store=PostgresStore (实施方案 3.7 StateStore /memory/* 路由)

    注: create_deep_agent 实际签名无 max_iterations/hooks/stream_mode,
        max_iterations 通过 model tier 间接控制, hooks 已合并到 middleware.

    SubAgent条件激活 (PG subagent_activation_config):
      chatbot        → 始终激活
      legal_reviewer → complexity ≥ L3
      deep_researcher → fuzzy_turns≥2 或 L4
    """

    def __init__(
        self,
        config_loader: Any | None = None,
        plan_learning: Any | None = None,
        llm_factory: Any | None = None,
        pg_pool: Any | None = None,
        checkpointer: Any | None = None,
        store: Any | None = None,
        federation_router: Any | None = None,
    ) -> None:
        self.config_loader = config_loader
        self.plan_learning = plan_learning
        self.llm_factory = llm_factory
        self.pg_pool = pg_pool
        self.checkpointer = checkpointer
        self._store = store
        self.federation_router = federation_router

    async def _ensure_pg_pool(self) -> Any | None:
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

    @property
    def store(self) -> Any | None:
        if self._store is not None:
            return self._store
        if self.pg_pool is None:
            return None
        try:
            from langgraph.store.postgres import PostgresStore

            return PostgresStore(conn=self.pg_pool, index="plan_memory")
        except Exception as exc:
            logger.debug(f"[AgentFactory] PostgresStore init skipped: {exc}")
            return None

    def _build_backend(self) -> Any | None:
        """实施方案 8.3: deepagents CompositeBackend 路由.

        default = FilesystemBackend (virtual_mode 虚拟沙箱, max_file_size_mb=10)
        routes["sandbox"] = LocalShellBackend (timeout=settings 配置)
        routes["state"] = StateBackend (LangGraph state 持久化)
        routes["store"] = StoreBackend (PostgresStore 代理, namespace=lambda rt: ("agentportcore",))
        """
        try:
            from pathlib import Path

            from agentportcore.engine.config.settings import get_settings
            from deepagents.backends import (
                CompositeBackend,
                FilesystemBackend,
                LocalShellBackend,
                StateBackend,
                StoreBackend,
            )

            settings = get_settings()

            ws_dir = settings.sandbox_workspace_dir or str(
                Path.cwd() / "workspaces" / "local_sandbox"
            )

            fs_backend = FilesystemBackend(
                root_dir=ws_dir,
                virtual_mode=True,
                max_file_size_mb=10,
            )

            shell_backend = LocalShellBackend(
                root_dir=ws_dir,
                virtual_mode=True,
                timeout=settings.verifier_max_sandbox_timeout_seconds,
                max_output_bytes=200_000,
            )

            routes: dict[str, Any] = {
                "sandbox": shell_backend,
                "state": StateBackend(),
            }

            if self.store is not None:
                try:
                    routes["store"] = StoreBackend(
                        namespace=lambda rt: ("agentportcore",),
                        store=self.store,
                    )
                except Exception:
                    pass

            return CompositeBackend(default=fs_backend, routes=routes)
        except Exception as exc:
            logger.debug(f"[AgentFactory] CompositeBackend init skipped: {exc}")
            return None

    async def create(
        self,
        complexity: str = "L1",
        user_input: str = "",
        fuzzy_turns: int = 0,
        thread_id: str | None = None,
        tools: list[Any] | None = None,
        uid: str | None = None,
    ) -> Any:
        from deepagents import create_deep_agent

        await self._ensure_pg_pool()

        all_cfg = {}
        if self.config_loader is not None:
            try:
                all_cfg = await self.config_loader.load_all()
            except Exception as exc:
                logger.warning(f"[AgentFactory] config_loader load failed: {exc}")

        model_tier = self._resolve_model_tier(complexity, all_cfg)
        model = self._resolve_model(model_tier)

        system_prompt = await self._resolve_system_prompt(complexity, user_input)

        if tools is None:
            from agentportcore.engine.agents.domain_tools import (
                get_knowledge_tools,
                get_sandbox_tools,
                get_web_search_tools,
            )
            from agentportcore.engine.agents.memory.tools import get_memory_tools

            resolved_uid = uid or "default-user"
            tools = get_memory_tools(uid=resolved_uid)
            tools.extend(get_knowledge_tools(uid=resolved_uid))
            tools.extend(get_web_search_tools())
            try:
                tools.extend(get_sandbox_tools(uid=resolved_uid))
            except Exception as exc:
                logger.debug(f"[AgentFactory] sandbox tools skipped: {exc}")

        if tools:
            tool_names = {getattr(t, "name", "") for t in tools}
            guidance_lines = []
            if "kb_search" in tool_names:
                guidance_lines.append(
                    "【知识库检索指引】\n"
                    "当用户询问事实性信息、公司/产品/人物资料、文档内容等问题时，"
                    "必须优先使用 kb_search 工具检索知识库，不要使用文件系统工具(ls/read_file/glob/grep)去查找这些信息。"
                    "若未指定 kb_id/kb_ids，kb_search 会自动检索你可见的全部知识库并按相关性排序；"
                    "若用户手动选择了知识库，所选库优先级最高，其余库按相关性倒序追加。"
                    "检索到内容后，基于检索结果回答用户问题；回答末尾必须标注来源知识库名称，格式：「来源：知识库A、知识库B」。"
                    "若知识库无匹配内容，应立即尝试 web_search 联网搜索；若 web_search 也无结果，再使用 sandbox 工具或基于已有知识回答。"
                )
            if "web_search" in tool_names:
                guidance_lines.append(
                    "【联网搜索指引】\n"
                    "当用户询问需要实时/外部信息的问题（如天气、新闻、股价、汇率、招聘岗位、行业趋势、API文档、常识性事实等）时，"
                    "必须优先使用 web_search 工具联网搜索，不要使用文件系统工具(ls/read_file/glob/grep/execute)去查找这些信息。"
                    "当前日期/时间/星期已由系统注入（见末尾 [当前时间]），「现在几点/今天几号/今天星期几」直接据此回答，严禁用 web_search 或 sandbox 去获取时间。"
                    "你自己明确知道的常识可直接回答，无需调工具。"
                )
            if guidance_lines:
                system_prompt = f"{system_prompt}\n\n" + "\n\n".join(guidance_lines)

        if "[当前时间] 现在是" not in system_prompt:
            from agentportcore.engine.agents.base import _current_datetime_note

            system_prompt = system_prompt + _current_datetime_note()

        middleware_chain = await self._build_middleware(complexity, all_cfg)

        subagents = await self._resolve_subagents(complexity, all_cfg, fuzzy_turns)

        skills = await self._resolve_skills(user_input, complexity, all_cfg)

        # P0-b: skill 调用收敛到统一授权端口 — 按当前用户过滤可调用的 skill
        if skills and uid:
            try:
                from agentportcore.engine.infrastructure.authz.skill_authz import (
                    filter_authorized_skills,
                )

                _tenant = (
                    all_cfg.get("tenant_id")
                    or (all_cfg.get("multi_tenant") or {}).get("default_tenant_id")
                    or "global"
                )
                skills = await filter_authorized_skills(skills, uid, _tenant)
            except Exception as exc:
                logger.warning(f"[AgentFactory] skill authz filter skipped: {exc}")

        logger.info(
            f"[AgentFactory] create_deep_agent: complexity={complexity}, "
            f"model={model_tier}, middleware={len(middleware_chain)}, "
            f"subagents={len(subagents) if subagents else 0}, "
            f"skills={len(skills) if skills else 0}, "
            f"tools={len(tools) if tools else 0}"
        )

        graph = create_deep_agent(
        model=model,
        tools=tools or None,
        system_prompt=system_prompt,
        middleware=middleware_chain if middleware_chain else (),
        subagents=subagents or None,
        skills=skills or None,
        checkpointer=self.checkpointer if self.checkpointer is not None else False,
        store=self.store,
        backend=self._build_backend(),
        name=f"deep_agent_{complexity}",
        debug=False,
    )

        if self.plan_learning is not None:
            _register_hook_middleware(graph, self.plan_learning)

        return graph

    def _resolve_model_tier(self, complexity: str, cfg: dict) -> str:
        router = cfg.get("token", {}).get("model_router", {})
        if isinstance(router, dict):
            tier = router.get(complexity)
            if tier:
                return str(tier)
        try:
            from agentportcore.engine.config.settings import get_settings

            settings = get_settings()
            default_model = (settings.llm_providers or {}).get(settings.default_llm_provider, {}).model
        except Exception:
            default_model = None
        defaults = {
            "L1": default_model or "deepseek-v4.1-flash",
            "L2": default_model or "deepseek-v4.1-flash",
            "L3": default_model or "deepseek-v4.1-flash",
            "L4": default_model or "deepseek-v4.1-flash",
        }
        return defaults.get(complexity, defaults["L2"])

    def _resolve_model(self, model_tier: str) -> Any:
        if self.llm_factory is not None:
            try:
                return self.llm_factory.create_llm(model=model_tier)
            except Exception as exc:
                logger.warning(f"[AgentFactory] llm_factory.create_llm failed: {exc}")

        try:
            from agentportcore.engine.application.deps import llm_factory
            return llm_factory.create_llm(model=model_tier)
        except Exception as exc:
            logger.warning(f"[AgentFactory] fallback llm_factory failed: {exc}")
            return None

    async def _resolve_system_prompt(self, complexity: str, user_input: str) -> str:
        if self.plan_learning is not None and user_input:
            try:
                template = await self.plan_learning.recommend_agent_template(
                    task_type=complexity
                )
                if template and template.get("system_prompt"):
                    return template["system_prompt"]
            except Exception:
                pass

        defaults = {
            "L1": "你是一个简洁高效的助手，直接回答用户问题。",
            "L2": "你是一个有能力分解简单任务的助手，可以逐步解决问题。",
            "L3": "你是一个擅长处理复杂多步骤任务的助手，懂得并行和协作。",
            "L4": "你是DeepAgent — 擅长复杂任务深度研究和自主规划的超级Agent。你可以分解复杂问题、自我反思优化、综合生成高质量输出。",
        }
        return defaults.get(complexity, defaults["L2"])

    async def _build_middleware(self, complexity: str, cfg: dict) -> list[Any]:
        mw_keys = cfg.get("middleware", {}).get(f"chain_{complexity}", [])
        if not mw_keys:
            defaults = {
                "L1": ["Summarization"],
                "L2": ["Summarization", "PlanLearning"],
                "L3": ["Summarization", "PlanLearning", "PlanValid", "Rubric"],
                "L4": ["Summarization", "PlanLearning", "PlanValid", "Rubric", "PII", "CostGuard"],
            }
            mw_keys = defaults.get(complexity, defaults["L2"])

        mws: list[Any] = []
        for key in mw_keys:
            mw = await self._instantiate_middleware(key, cfg)
            if mw is not None:
                mws.append(mw)
        return mws

    async def _instantiate_middleware(self, key: str, cfg: dict) -> Any:
        if key == "Summarization":
            try:
                from deepagents.middleware import SummarizationMiddleware
                return SummarizationMiddleware(model="mini", every_n_matches=2)
            except Exception as exc:
                logger.debug(f"[AgentFactory] SummarizationMiddleware skipped: {exc}")
                return None

        if key == "PlanValid":
            try:
                from agentportcore.engine.config_loader.middlewares import PlanValidMiddleware
                return PlanValidMiddleware()
            except Exception as exc:
                logger.debug(f"[AgentFactory] PlanValidMiddleware skipped: {exc}")
                return None

        if key == "Rubric":
            try:
                from deepagents.middleware import RubricMiddleware
                return RubricMiddleware()
            except Exception as exc:
                logger.debug(f"[AgentFactory] RubricMiddleware skipped: {exc}")
                return None

        if key == "PII":
            try:
                from agentportcore.engine.config_loader.middlewares import PIISanitizerMiddleware
                return PIISanitizerMiddleware()
            except Exception as exc:
                logger.debug(f"[AgentFactory] PIISanitizerMiddleware skipped: {exc}")
                return None

        if key == "CostGuard":
            try:
                from agentportcore.engine.config_loader.middlewares import CostGuardMiddleware
                token_cfg = cfg.get("token", {})
                budget = token_cfg.get("cost_budget", {})
                soft_limit = budget.get("soft_limit_usd", 50) if isinstance(budget, dict) else 50
                hard_limit = budget.get("hard_limit_usd", 200) if isinstance(budget, dict) else 200
                return CostGuardMiddleware(soft_limit_usd=soft_limit, hard_limit_usd=hard_limit)
            except Exception as exc:
                logger.debug(f"[AgentFactory] CostGuardMiddleware skipped: {exc}")
                return None

        if key == "TimeTravel":
            try:
                from agentportcore.engine.config_loader.middlewares import TimeTravelMiddleware
                return TimeTravelMiddleware(checkpointer=self.checkpointer)
            except Exception as exc:
                logger.debug(f"[AgentFactory] TimeTravelMiddleware skipped: {exc}")
                return None

        if key == "PlanLearning" and self.plan_learning is not None:
            return self.plan_learning

        if key == "RequestDedup":
            try:
                from agentportcore.engine.config_loader.middlewares import RequestDedupMiddleware
                mw_cfg = cfg.get("middleware", {}).get("request_dedup", {})
                ttl = mw_cfg.get("ttl_seconds", 3600) if isinstance(mw_cfg, dict) else 3600
                return RequestDedupMiddleware(ttl_seconds=int(ttl))
            except Exception as exc:
                logger.debug(f"[AgentFactory] RequestDedupMiddleware skipped: {exc}")
                return None

        if key == "MultiTenantIsolation":
            try:
                from agentportcore.engine.config_loader.middlewares import MultiTenantIsolationMiddleware
                tenant_id = cfg.get("tenant_id") or cfg.get("multi_tenant", {}).get("default_tenant_id", "default")
                return MultiTenantIsolationMiddleware(tenant_id=str(tenant_id))
            except Exception as exc:
                logger.debug(f"[AgentFactory] MultiTenantIsolationMiddleware skipped: {exc}")
                return None

        logger.debug(f"[AgentFactory] unknown middleware: {key}")
        return None

    async def _resolve_subagents(
        self, complexity: str, cfg: dict, fuzzy_turns: int = 0
    ) -> list[dict[str, Any]] | None:
        activation_cfg = cfg.get("collab", {}).get("subagent_activation", {})

        subagents: list[dict[str, Any]] = []

        chatbot_cfg = activation_cfg.get("chatbot", "always")
        if chatbot_cfg == "always" or complexity in ("L2", "L3", "L4"):
            subagents.append({"name": "chatbot", "description": "通用问答子Agent"})

        lr_cfg = activation_cfg.get("legal_reviewer", "complexity_ge_l3")
        if lr_cfg == "always" or (lr_cfg in ("complexity_ge_l3", "") and complexity in ("L3", "L4")):
            subagents.append({"name": "legal_reviewer", "description": "合规审查子Agent"})

        dr_cfg = activation_cfg.get("deep_researcher", "fuzzy_ge_2_or_l4")
        if (
            dr_cfg == "always"
            or (dr_cfg in ("fuzzy_ge_2_or_l4", "") and (fuzzy_turns >= 2 or complexity == "L4"))
        ):
            subagents.append({"name": "deep_researcher", "description": "深度研究子Agent"})

        if self.federation_router is not None:
            try:
                remote_agents = await self.federation_router.list_online() if hasattr(
                    self.federation_router, "list_online"
                ) else []
                for ra in remote_agents:
                    slug = ra.get("slug")
                    if not slug:
                        continue
                    cond = ra.get("activation_condition", "always")
                    should_activate = self._eval_federation_condition(cond, complexity, fuzzy_turns)
                    if should_activate:
                        subagents.append({
                            "name": f"federation_{slug}",
                            "description": ra.get("description", f"远程 Federation Agent: {slug}"),
                            "remote": True,
                            "slug": slug,
                        })
            except Exception as exc:
                logger.debug(f"[AgentFactory] federation subagent resolve skipped: {exc}")

        return subagents if subagents else None

    @staticmethod
    def _eval_federation_condition(cond: str, complexity: str, fuzzy_turns: int) -> bool:
        cond_clean = (cond or "").strip().lower()
        if not cond_clean or cond_clean == "always":
            return True
        if cond_clean == "never" or cond_clean == "off":
            return False
        if cond_clean.startswith("complexity>="):
            try:
                level = cond_clean.split(">=")[1].strip().upper()
                order = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}
                return order.get(complexity, 0) >= order.get(level, 99)
            except Exception:
                return True
        if cond_clean.startswith("fuzzy_turns>="):
            try:
                threshold = int(cond_clean.split(">=")[1].strip())
                return fuzzy_turns >= threshold
            except Exception:
                return True
        return True

    async def _resolve_skills(
        self, user_input: str, complexity: str, cfg: dict
    ) -> list[str] | None:
        if self.plan_learning is not None:
            try:
                skills = await self.plan_learning.recommend_skills(task_type=complexity)
                if skills:
                    return skills
            except Exception:
                pass

        if self.pg_pool is not None:
            try:
                async with self.pg_pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT skill_slug FROM skills_config_v20 WHERE preload = TRUE"
                    )
                preload = [r["skill_slug"] for r in rows]
                if preload:
                    return preload
            except Exception:
                pass

        return None


def _register_hook_middleware(graph: Any, plan_learning: Any) -> None:
    """PlanLearning 通过 middleware 机制注入 step/complete 回调."""
    try:
        hooks = getattr(plan_learning, "_hooks", None) or {}
        if not hooks:
            return
        events = getattr(graph, "events", None)
        if events is not None:
            if "onStepFinish" in hooks:
                events.on("agent.on_step_end", hooks["onStepFinish"])
            if "onComplete" in hooks:
                events.on("agent.on_complete", hooks["onComplete"])
    except Exception as exc:
        logger.debug(f"[AgentFactory] hook registration skipped: {exc}")