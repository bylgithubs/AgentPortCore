from agentmesh.shared.engine_registry import register_default_engines, get_engine_registry


def test_register_default_engines():
    register_default_engines()
    reg = get_engine_registry()
    slugs = reg.list_slugs()
    assert "langgraph_pg" in slugs
    assert "deepagents" in slugs


def test_engine_registry_get():
    from agentmesh.engines.langgraph_pg.infrastructure.engine_adapter import LangGraphPgEngineAdapter
    from agentmesh.engines.deepagents.infrastructure.engine_adapter import DeepAgentsAdapter

    register_default_engines()
    reg = get_engine_registry()
    pg = reg.get("langgraph_pg")
    da = reg.get("deepagents")
    assert isinstance(pg, LangGraphPgEngineAdapter)
    assert isinstance(da, DeepAgentsAdapter)