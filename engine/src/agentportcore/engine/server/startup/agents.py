from __future__ import annotations

from loguru import logger


async def init_agents() -> None:
    from agentportcore.engine.agents.registry import agent_registry, register_builtin_agents
    from agentportcore.engine.agents.router import router as meta_router

    register_builtin_agents()
    agent_list = agent_registry.get_all()
    await meta_router.initialize(agent_list)
    logger.info(f"AgentRegistry: {len(agent_list)} agents registered, router initialized")


async def init_domain_services() -> None:
    from agentportcore.engine.agents.registry import agent_registry
    from agentportcore.engine.application.deps import logger as _app_logger
    from agentportcore.engine.domain.dynamic import execution_blackboard
    from agentportcore.engine.domain.dynamic.services.evaluation_framework import eval_engine
    from agentportcore.engine.domain.stable import agent_market, run_verifier, tenant_resolver
    from agentportcore.engine.domain.stable import set_logger as set_llm_sec_logger
    from agentportcore.engine.domain.stable import set_logger as set_manifest_logger
    from agentportcore.engine.domain.stable import set_logger as set_quota_logger
    from agentportcore.engine.infrastructure.postgres.agent_stats_repository import get_agent_stats_repository
    from agentportcore.engine.infrastructure.postgres.tenant_repository import hash_api_key
    from agentportcore.engine.infrastructure.postgres.tenant_repository import tenant_repository as infra_tenant_repo

    agent_market.set_registry_provider(lambda: agent_registry)
    agent_market.set_stats_repo_provider(get_agent_stats_repository)
    tenant_resolver.set_repository_provider(lambda: infra_tenant_repo)
    tenant_resolver.set_hash_function(hash_api_key)

    agent_market.set_logger(_app_logger)
    run_verifier.set_logger(_app_logger)
    eval_engine.set_logger(_app_logger)
    execution_blackboard.set_logger(_app_logger)
    set_llm_sec_logger(_app_logger)
    set_manifest_logger(_app_logger)
    set_quota_logger(_app_logger)

    await agent_market.initialize()
    logger.info("Domain services wired: providers + logger injected")
