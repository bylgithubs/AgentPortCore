"""Test ToolboxRegistry（v1.1.0 新增 MCP Toolbox 版本化）"""

import pytest
from agentportcore.engine.domain.entities.toolbox import (
    AuthType,
    McpTool,
    RateLimit,
    Toolbox,
    ToolboxRegistry,
)


@pytest.fixture
def registry() -> ToolboxRegistry:
    return ToolboxRegistry()


@pytest.fixture
def toolbox_v1() -> Toolbox:
    return Toolbox(
        toolbox_id="data-analysis",
        version="1.0.0",
        description="数据分析工具集",
        tools=[
            McpTool(tool_id="run_sql", description="执行 SQL 查询", input_schema={"type": "object"}),
            McpTool(tool_id="plot_chart", description="生成图表", input_schema={"type": "object"}),
        ],
        auth_type=AuthType.API_KEY,
        rate_limit=RateLimit(requests_per_minute=120),
    )


@pytest.fixture
def toolbox_v2() -> Toolbox:
    return Toolbox(
        toolbox_id="data-analysis",
        version="2.0.0",
        description="数据分析工具集（v2）",
        tools=[
            McpTool(tool_id="run_sql", description="执行 SQL", input_schema={"type": "object"}),
            McpTool(tool_id="plot_chart", description="生成图表", input_schema={"type": "object"}),
            McpTool(tool_id="export_pdf", description="导出 PDF", input_schema={"type": "object"}),
        ],
        auth_type=AuthType.OAUTH2,
        rate_limit=RateLimit(requests_per_minute=300),
    )


class TestToolboxRegistryBasic:
    def test_register_and_get(self, registry: ToolboxRegistry, toolbox_v1: Toolbox) -> None:
        registry.register(toolbox_v1)
        result = registry.get("data-analysis", version="1.0.0")
        assert result is not None
        assert result.version == "1.0.0"
        assert result.tool_count == 2

    def test_get_nonexistent(self, registry: ToolboxRegistry) -> None:
        assert registry.get("nothing") is None

    def test_list_all_empty(self, registry: ToolboxRegistry) -> None:
        assert registry.list_all() == []

    def test_list_all_sorted(self, registry: ToolboxRegistry, toolbox_v1: Toolbox, toolbox_v2: Toolbox) -> None:
        registry.register(toolbox_v2)
        registry.register(toolbox_v1)
        all_tb = registry.list_all()
        assert len(all_tb) == 2
        assert all_tb[0].version == "1.0.0"
        assert all_tb[1].version == "2.0.0"


class TestVersioning:
    def test_get_latest_version(self, registry: ToolboxRegistry, toolbox_v1: Toolbox, toolbox_v2: Toolbox) -> None:
        registry.register(toolbox_v1)
        registry.register(toolbox_v2)
        latest = registry.get("data-analysis")
        assert latest is not None
        assert latest.version == "2.0.0"
        assert latest.tool_count == 3

    def test_get_specific_version(self, registry: ToolboxRegistry, toolbox_v1: Toolbox, toolbox_v2: Toolbox) -> None:
        registry.register(toolbox_v1)
        registry.register(toolbox_v2)
        v1 = registry.get("data-analysis", version="1.0.0")
        assert v1 is not None
        assert v1.tool_count == 2

    def test_list_versions(self, registry: ToolboxRegistry, toolbox_v1: Toolbox, toolbox_v2: Toolbox) -> None:
        registry.register(toolbox_v1)
        registry.register(toolbox_v2)
        versions = registry.list_versions("data-analysis")
        assert versions == ["2.0.0", "1.0.0"]

    def test_overwrite_same_version(self, registry: ToolboxRegistry, toolbox_v1: Toolbox) -> None:
        registry.register(toolbox_v1)
        modified = Toolbox(
            toolbox_id="data-analysis",
            version="1.0.0",
            description="覆盖后的描述",
            tools=[McpTool(tool_id="only_one", description="单工具")],
        )
        registry.register(modified)
        result = registry.get("data-analysis", version="1.0.0")
        assert result is not None
        assert result.description == "覆盖后的描述"
        assert result.tool_count == 1

    def test_remove_specific_version(self, registry: ToolboxRegistry, toolbox_v1: Toolbox, toolbox_v2: Toolbox) -> None:
        registry.register(toolbox_v1)
        registry.register(toolbox_v2)
        assert registry.remove("data-analysis", version="1.0.0") is True
        assert registry.list_versions("data-analysis") == ["2.0.0"]

    def test_remove_all_versions(self, registry: ToolboxRegistry, toolbox_v1: Toolbox) -> None:
        registry.register(toolbox_v1)
        assert registry.remove("data-analysis") is True
        assert registry.toolbox_count == 0
        assert registry.get("data-analysis") is None


class TestToolboxProperties:
    def test_is_remote_false(self, toolbox_v1: Toolbox) -> None:
        assert toolbox_v1.is_remote is False

    def test_is_remote_true(self) -> None:
        tb = Toolbox(
            toolbox_id="remote-tools",
            version="1.0.0",
            description="远程 MCP Server",
            mcp_endpoint="http://remote.example.com/mcp",
        )
        assert tb.is_remote is True

    def test_auth_types(self) -> None:
        tb = Toolbox(toolbox_id="t", version="1.0.0", description="d")
        assert tb.auth_type == AuthType.NONE
        assert tb.rate_limit.requests_per_minute == 60

    def test_tool_count(self, toolbox_v1: Toolbox) -> None:
        assert toolbox_v1.tool_count == 2


class TestGlobalSingleton:
    def test_singleton_isolation(self) -> None:
        from agentportcore.engine.domain.entities.toolbox import toolbox_registry

        singleton = toolbox_registry
        fresh = ToolboxRegistry()

        singleton.register(Toolbox(toolbox_id="singleton_only", version="1.0.0", description="only in singleton"))

        assert singleton.get("singleton_only") is not None
        assert fresh.get("singleton_only") is None

    def test_toolbox_count(self, registry: ToolboxRegistry) -> None:
        assert registry.toolbox_count == 0
        registry.register(Toolbox(toolbox_id="a", version="1.0.0"))
        registry.register(Toolbox(toolbox_id="b", version="1.0.0"))
        registry.register(Toolbox(toolbox_id="b", version="2.0.0"))
        assert registry.toolbox_count == 2
        assert registry.total_versions == 3
