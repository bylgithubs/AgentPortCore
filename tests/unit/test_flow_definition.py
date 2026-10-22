"""Test FlowDefinition（v1.1.0 新增 Agent-Flow 确定性流程）"""

import pytest
from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)


@pytest.fixture
def simple_flow() -> FlowDefinition:
    return FlowDefinition(
        flow_id="simple_chat",
        name="Simple Chat Flow",
        description="用户消息 → ChatbotAgent → 回复",
        nodes=[
            FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start"),
            FlowNode(node_id="chat", node_type=FlowNodeType.AGENT, label="Chat", agent_slug="ChatbotAgent"),
            FlowNode(node_id="end", node_type=FlowNodeType.END, label="End"),
        ],
        edges=[
            FlowEdge(from_node="start", to_node="chat"),
            FlowEdge(from_node="chat", to_node="end"),
        ],
    )


@pytest.fixture
def branching_flow() -> FlowDefinition:
    return FlowDefinition(
        flow_id="approval",
        name="Approval Flow",
        description="授信审批：验证 → (通过→发放 / 拒绝→通知)",
        nodes=[
            FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start"),
            FlowNode(
                node_id="verify", node_type=FlowNodeType.CODE, label="Verify", code_callable=lambda x: {"ok": True}
            ),
            FlowNode(node_id="approve", node_type=FlowNodeType.AGENT, label="Approve", agent_slug="ApprovalAgent"),
            FlowNode(node_id="reject", node_type=FlowNodeType.AGENT, label="Reject", agent_slug="RejectionAgent"),
            FlowNode(node_id="end", node_type=FlowNodeType.END, label="End"),
        ],
        edges=[
            FlowEdge(from_node="start", to_node="verify"),
            FlowEdge(from_node="verify", to_node="approve"),
            FlowEdge(from_node="verify", to_node="reject"),
            FlowEdge(from_node="approve", to_node="end"),
            FlowEdge(from_node="reject", to_node="end"),
        ],
    )


@pytest.fixture
def parallel_flow() -> FlowDefinition:
    return FlowDefinition(
        flow_id="research",
        name="Research Flow",
        description="研究：分别搜索代码/文档/API → 汇总",
        nodes=[
            FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start"),
            FlowNode(
                node_id="parallel_search",
                node_type=FlowNodeType.PARALLEL,
                label="Parallel Search",
                parallel_node_ids=["code_search", "doc_search", "api_search"],
            ),
            FlowNode(
                node_id="code_search", node_type=FlowNodeType.AGENT, label="Code Search", agent_slug="CodeSearchAgent"
            ),
            FlowNode(
                node_id="doc_search", node_type=FlowNodeType.AGENT, label="Doc Search", agent_slug="DocSearchAgent"
            ),
            FlowNode(
                node_id="api_search", node_type=FlowNodeType.AGENT, label="API Search", agent_slug="ApiSearchAgent"
            ),
            FlowNode(node_id="summary", node_type=FlowNodeType.AGENT, label="Summary", agent_slug="SummaryAgent"),
            FlowNode(node_id="end", node_type=FlowNodeType.END, label="End"),
        ],
        edges=[
            FlowEdge(from_node="start", to_node="parallel_search"),
            FlowEdge(from_node="parallel_search", to_node="summary"),
            FlowEdge(from_node="summary", to_node="end"),
        ],
    )


class TestFlowDefinitionValidation:
    def test_valid_simple_flow(self, simple_flow: FlowDefinition) -> None:
        errors = simple_flow.validate()
        assert errors == []

    def test_valid_branching_flow(self, branching_flow: FlowDefinition) -> None:
        errors = branching_flow.validate()
        assert errors == []

    def test_valid_parallel_flow(self, parallel_flow: FlowDefinition) -> None:
        errors = parallel_flow.validate()
        assert errors == []

    def test_missing_start_node(self) -> None:
        flow = FlowDefinition(
            flow_id="bad",
            name="Bad",
            description="",
            nodes=[FlowNode(node_id="other", node_type=FlowNodeType.END, label="End")],
            edges=[],
            start_node_id="start",
        )
        errors = flow.validate()
        assert any("start_node_id" in e for e in errors)

    def test_missing_end_node(self) -> None:
        flow = FlowDefinition(
            flow_id="bad",
            name="Bad",
            description="",
            nodes=[FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start")],
            edges=[],
            end_node_id="end",
        )
        errors = flow.validate()
        assert any("end_node_id" in e for e in errors)

    def test_agent_node_without_agent_slug(self) -> None:
        flow = FlowDefinition(
            flow_id="bad",
            name="Bad",
            description="",
            nodes=[
                FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start"),
                FlowNode(node_id="bad_agent", node_type=FlowNodeType.AGENT, label="Bad"),
                FlowNode(node_id="end", node_type=FlowNodeType.END, label="End"),
            ],
            edges=[
                FlowEdge(from_node="start", to_node="bad_agent"),
                FlowEdge(from_node="bad_agent", to_node="end"),
            ],
        )
        errors = flow.validate()
        assert any("agent_slug" in e for e in errors)

    def test_code_node_without_handler(self) -> None:
        flow = FlowDefinition(
            flow_id="bad",
            name="Bad",
            description="",
            nodes=[
                FlowNode(node_id="start", node_type=FlowNodeType.START, label="Start"),
                FlowNode(node_id="bad_code", node_type=FlowNodeType.CODE, label="Bad"),
                FlowNode(node_id="end", node_type=FlowNodeType.END, label="End"),
            ],
            edges=[
                FlowEdge(from_node="start", to_node="bad_code"),
                FlowEdge(from_node="bad_code", to_node="end"),
            ],
        )
        errors = flow.validate()
        assert any("code_handler" in e for e in errors)


class TestTopologicalOrder:
    def test_simple_flow_order(self, simple_flow: FlowDefinition) -> None:
        order = simple_flow.topological_order()
        assert order.index("start") < order.index("chat") < order.index("end")

    def test_branching_flow_no_cycle(self, branching_flow: FlowDefinition) -> None:
        order = branching_flow.topological_order()
        assert "start" in order and "end" in order
        assert order.index("verify") < order.index("approve")
        assert order.index("verify") < order.index("reject")

    def test_cycle_detection(self) -> None:
        flow = FlowDefinition(
            flow_id="cycle",
            name="Cycle",
            description="",
            nodes=[
                FlowNode(node_id="a", node_type=FlowNodeType.START, label="A"),
                FlowNode(node_id="b", node_type=FlowNodeType.AGENT, label="B", agent_slug="X"),
                FlowNode(node_id="c", node_type=FlowNodeType.END, label="C"),
            ],
            edges=[
                FlowEdge(from_node="a", to_node="b"),
                FlowEdge(from_node="b", to_node="c"),
                FlowEdge(from_node="c", to_node="a"),
            ],
        )
        with pytest.raises(ValueError, match="cycle"):
            flow.topological_order()


class TestFlowNodeMap:
    def test_node_count(self, simple_flow: FlowDefinition) -> None:
        assert simple_flow.node_count == 3
        assert simple_flow.edge_count == 2

    def test_node_map_access(self, branching_flow: FlowDefinition) -> None:
        assert branching_flow.node_map["start"].node_type == FlowNodeType.START
        assert branching_flow.node_map["verify"].node_type == FlowNodeType.CODE

    def test_successors_predecessors(self, branching_flow: FlowDefinition) -> None:
        verify_successors = branching_flow.successors("verify")
        assert len(verify_successors) == 2
        end_predecessors = branching_flow.predecessors("end")
        assert len(end_predecessors) == 2
