from __future__ import annotations

from loguru import logger


async def init_agents() -> None:
    from agentportcore.engine.agents.registry import agent_registry, register_builtin_agents
    from agentportcore.engine.agents.router import router as meta_router

    register_builtin_agents()
    agent_list = agent_registry.get_all()
    await meta_router.initialize(agent_list)
    logger.info(f"AgentRegistry: {len(agent_list)} agents registered, router initialized")

    await _seed_default_instances()

    try:
        from agentportcore.engine.infrastructure.authz.skill_authz import (
            backfill_existing_skills_grants,
        )

        await backfill_existing_skills_grants()
    except Exception as exc:
        logger.warning(f"skill authz backfill skipped: {exc}")


async def _seed_default_instances() -> None:
    from agentportcore.engine.application.deps import get_agent_config_service
    from agentportcore.engine.agents.registry import agent_registry

    DEFAULT_TENANT = "default-tenant"
    DEFAULT_USER = "default-user"
    DEFAULT_GROUP_IDS: list[str] = []

    seed_specs = [
        {
            "manifest_slug": "ChatbotAgent",
            "tenant_shared": False,
            "is_default": True,
            "config_overrides": {},
        },
        {
            "manifest_slug": "DeepResearcherAgent",
            "tenant_shared": True,
            "is_default": False,
            "config_overrides": {},
        },
        {
            "manifest_slug": "CriticAgent",
            "tenant_shared": True,
            "is_default": False,
            "config_overrides": {},
        },
        {
            "manifest_slug": "LegalReviewerAgent",
            "tenant_shared": True,
            "is_default": False,
            "config_overrides": {},
        },
        {
            "manifest_slug": "RiskAssessorAgent",
            "tenant_shared": True,
            "is_default": False,
            "config_overrides": {},
        },
        {
            "manifest_slug": "SwarmV20Agent",
            "tenant_shared": True,
            "is_default": False,
            "config_overrides": {},
        },
    ]

    try:
        svc = get_agent_config_service()
        existing = await svc.list_visible(DEFAULT_TENANT, DEFAULT_USER, DEFAULT_GROUP_IDS)
        existing_slugs = {
            getattr(i, "manifest_slug", None)
            for i in existing
            if not getattr(i, "is_subagent", False)
        }

        registered_ids = set(agent_registry.get_enabled_ids())

        for spec in seed_specs:
            slug = spec["manifest_slug"]
            if slug not in registered_ids:
                logger.debug(f"Seed skipped: {slug} not registered")
                continue
            if slug in existing_slugs:
                logger.debug(f"Seed skipped: {slug} instance already exists")
                continue

            instance = await svc.create_instance(
                manifest_slug=slug,
                tenant_id=DEFAULT_TENANT,
                owner_user_id=DEFAULT_USER,
                config_overrides=spec["config_overrides"],
                is_subagent=False,
            )
            if spec["is_default"]:
                await svc.set_default_instance(DEFAULT_TENANT, str(instance.instance_id))
            if spec["tenant_shared"]:
                from agentportcore.engine.infrastructure.postgres.permission_adapter import get_permission_adapter

                await get_permission_adapter().grant(
                    resource_type="agent_instance",
                    resource_id=str(instance.instance_id),
                    subject_type="tenant",
                    subject_id=DEFAULT_TENANT,
                    role="viewer",
                    tenant_id=DEFAULT_TENANT,
                )
            logger.info(
                f"Seeded default {slug} instance: {instance.instance_id} "
                f"(tenant={DEFAULT_TENANT}, tenant_shared={spec['tenant_shared']})"
            )
    except Exception as exc:
        logger.warning(f"Seed default instances skipped (db may not be ready): {exc}")


async def init_domain_services() -> None:
    from agentportcore.evaluation import eval_engine
    from agentportcore.engine.agents.registry import agent_registry
    from agentportcore.engine.application.deps import logger as _app_logger
    from agentportcore.engine.domain.dynamic import execution_blackboard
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

    async def _eval_l2_verifier_adapter(*, run_id: str, query: str, result: str, step_traces=None):
        from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel

        return await run_verifier.verify(
            run_id=run_id,
            query=query,
            result=result,
            complexity_level=ComplexityLevel.L3_ADVANCED,
        )

    eval_engine.set_l2_verifier(_eval_l2_verifier_adapter)

    await agent_market.initialize()
    logger.info("Domain services wired: providers + logger injected")