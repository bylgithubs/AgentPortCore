from __future__ import annotations

from typing import Any

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)


def flow_to_dict(flow: FlowDefinition) -> dict[str, Any]:
    return {
        "flow_id": flow.flow_id,
        "name": flow.name,
        "description": flow.description,
        "version": flow.version,
        "start_node_id": flow.start_node_id,
        "end_node_id": flow.end_node_id,
        "metadata": flow.metadata,
        "nodes": [
            {
                "node_id": n.node_id,
                "node_type": n.node_type.value,
                "label": n.label,
                "agent_slug": n.agent_slug,
                "parallel_node_ids": n.parallel_node_ids,
                "max_iterations": n.max_iterations,
                "metadata": n.metadata,
            }
            for n in flow.nodes
        ],
        "edges": [
            {
                "from_node": e.from_node,
                "to_node": e.to_node,
                "condition": e.condition,
                "fallback": e.fallback,
            }
            for e in flow.edges
        ],
    }


def dict_to_flow(data: dict[str, Any]) -> FlowDefinition:
    nodes = [
        FlowNode(
            node_id=n["node_id"],
            node_type=FlowNodeType(n["node_type"]),
            label=n.get("label", ""),
            agent_slug=n.get("agent_slug"),
            parallel_node_ids=n.get("parallel_node_ids", []),
            max_iterations=n.get("max_iterations"),
            metadata=n.get("metadata", {}),
        )
        for n in data.get("nodes", [])
    ]
    edges = [
        FlowEdge(
            from_node=e["from_node"],
            to_node=e["to_node"],
            condition=e.get("condition"),
            fallback=e.get("fallback"),
        )
        for e in data.get("edges", [])
    ]
    return FlowDefinition(
        flow_id=data["flow_id"],
        name=data.get("name", data["flow_id"]),
        description=data.get("description", ""),
        nodes=nodes,
        edges=edges,
        start_node_id=data.get("start_node_id", "start"),
        end_node_id=data.get("end_node_id", "end"),
        version=data.get("version", "1.0.0"),
        metadata=data.get("metadata", {}),
    )


class InMemoryFlowRepository:
    def __init__(self) -> None:
        self._flows: dict[str, dict[str, dict[str, Any]]] = {}

    async def save(self, flow: dict) -> None:
        fid = flow["flow_id"]
        version = flow.get("version", "1.0.0")
        self._flows.setdefault(fid, {})[version] = flow

    async def get(self, flow_id: str, version: str | None = None) -> dict[str, Any] | None:
        versions = self._flows.get(flow_id)
        if not versions:
            return None
        if version is not None:
            return versions.get(version)
        return self._get_latest(versions)

    def _get_latest(self, versions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        keys = sorted(versions.keys(), reverse=True)
        return versions[keys[0]]

    async def delete(self, flow_id: str, version: str | None = None) -> bool:
        versions = self._flows.get(flow_id)
        if not versions:
            return False
        if version is None:
            del self._flows[flow_id]
            return True
        if version in versions:
            del versions[version]
            if not versions:
                del self._flows[flow_id]
            return True
        return False

    async def list_all(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for _fid, versions in self._flows.items():
            for ver in sorted(versions.keys(), reverse=True):
                result.append(versions[ver])
        return result


flow_repository = InMemoryFlowRepository()
