from __future__ import annotations

import uuid
from typing import Any

from agentportcore.engine.domain.entities.flow import (
    FlowDefinition,
    FlowEdge,
    FlowNode,
    FlowNodeType,
)
from loguru import logger


def flow_to_dict(flow: FlowDefinition) -> dict[str, Any]:
    return {
        "flow_id": flow.flow_id,
        "name": flow.name,
        "description": flow.description,
        "version": flow.version,
        "status": "draft",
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
                "scope": n.scope,
                "is_guardian": n.is_guardian,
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
            scope=n.get("scope", "kernel"),
            is_guardian=n.get("is_guardian", False),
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
        flow.setdefault("status", "draft")
        self._flows.setdefault(fid, {})[version] = flow

    async def get(self, flow_id: str, version: str | None = None) -> dict[str, Any] | None:
        versions = self._flows.get(flow_id)
        if not versions:
            return None
        if version is not None:
            return versions.get(version)
        published = [v for v in versions.values() if v.get("status") == "published"]
        if published:
            return self._get_latest({v["version"]: v for v in published})
        return self._get_latest(versions)

    def _get_latest(self, versions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        keys = sorted(versions.keys(), reverse=True)
        return versions[keys[0]]

    async def publish(self, flow_id: str, version: str | None = None) -> bool:
        versions = self._flows.get(flow_id)
        if not versions:
            return False
        if version is not None:
            if version in versions:
                versions[version]["status"] = "published"
                return True
            return False
        latest = self._get_latest(versions)
        latest["status"] = "published"
        return True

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


class PostgresFlowRepository:
    """Phase 2 (Workflow-Led): FlowDefinition PG 持久化仓库."""

    async def save(self, flow: dict) -> None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import FlowDefinitionModel

        flow_id = flow["flow_id"]
        version = flow.get("version", "1.0.0")
        status = flow.get("status", "draft")
        try:
            async with db_manager.session() as db:
                from sqlalchemy import select

                result = await db.execute(
                    select(FlowDefinitionModel).where(
                        FlowDefinitionModel.flow_id == flow_id,
                        FlowDefinitionModel.version == version,
                    )
                )
                existing = result.scalar_one_or_none()
                if existing is not None:
                    existing.name = flow.get("name", "")
                    existing.description = flow.get("description", "")
                    existing.status = status
                    existing.start_node_id = flow.get("start_node_id", "start")
                    existing.end_node_id = flow.get("end_node_id", "end")
                    existing.metadata_ = flow.get("metadata", {})
                    existing.nodes = flow.get("nodes", [])
                    existing.edges = flow.get("edges", [])
                else:
                    record = FlowDefinitionModel(
                        id=str(uuid.uuid4()),
                        flow_id=flow_id,
                        name=flow.get("name", ""),
                        description=flow.get("description", ""),
                        version=version,
                        status=status,
                        start_node_id=flow.get("start_node_id", "start"),
                        end_node_id=flow.get("end_node_id", "end"),
                        metadata_=flow.get("metadata", {}),
                        nodes=flow.get("nodes", []),
                        edges=flow.get("edges", []),
                    )
                    db.add(record)
                await db.commit()
        except Exception as exc:
            logger.debug(f"[PostgresFlowRepository.save] failed, fallback to memory: {exc}")
            await flow_repository.save(flow)

    async def get(self, flow_id: str, version: str | None = None) -> dict[str, Any] | None:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import FlowDefinitionModel

        try:
            async with db_manager.session() as db:
                from sqlalchemy import select

                stmt = select(FlowDefinitionModel).where(FlowDefinitionModel.flow_id == flow_id)
                if version is not None:
                    stmt = stmt.where(FlowDefinitionModel.version == version)
                else:
                    stmt = stmt.where(FlowDefinitionModel.status == "published")
                    stmt = stmt.order_by(FlowDefinitionModel.created_at.desc()).limit(1)
                result = await db.execute(stmt)
                record = result.scalar_one_or_none()
                if record is None:
                    return None
                return {
                    "flow_id": record.flow_id,
                    "name": record.name,
                    "description": record.description,
                    "version": record.version,
                    "status": record.status,
                    "start_node_id": record.start_node_id,
                    "end_node_id": record.end_node_id,
                    "metadata": record.metadata_,
                    "nodes": record.nodes,
                    "edges": record.edges,
                }
        except Exception as exc:
            logger.debug(f"[PostgresFlowRepository.get] failed, fallback to memory: {exc}")
            return await flow_repository.get(flow_id, version)

    async def publish(self, flow_id: str, version: str | None = None) -> bool:
        """将指定版本的 flow 状态从 draft 改为 published."""
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import FlowDefinitionModel

        try:
            async with db_manager.session() as db:
                from sqlalchemy import select

                stmt = select(FlowDefinitionModel).where(FlowDefinitionModel.flow_id == flow_id)
                if version is not None:
                    stmt = stmt.where(FlowDefinitionModel.version == version)
                else:
                    stmt = stmt.order_by(FlowDefinitionModel.created_at.desc()).limit(1)
                result = await db.execute(stmt)
                record = result.scalar_one_or_none()
                if record is None:
                    return False
                record.status = "published"
                await db.commit()
                return True
        except Exception as exc:
            logger.debug(f"[PostgresFlowRepository.publish] failed: {exc}")
            return False

    async def delete(self, flow_id: str, version: str | None = None) -> bool:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import FlowDefinitionModel

        try:
            async with db_manager.session() as db:
                from sqlalchemy import delete, select

                if version is not None:
                    stmt = delete(FlowDefinitionModel).where(
                        FlowDefinitionModel.flow_id == flow_id,
                        FlowDefinitionModel.version == version,
                    )
                else:
                    stmt = delete(FlowDefinitionModel).where(FlowDefinitionModel.flow_id == flow_id)
                result = await db.execute(stmt)
                await db.commit()
                return result.rowcount > 0
        except Exception as exc:
            logger.debug(f"[PostgresFlowRepository.delete] failed, fallback to memory: {exc}")
            return await flow_repository.delete(flow_id, version)

    async def list_all(self) -> list[dict[str, Any]]:
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.models import FlowDefinitionModel

        try:
            async with db_manager.session() as db:
                from sqlalchemy import select

                result = await db.execute(
                    select(FlowDefinitionModel).order_by(FlowDefinitionModel.created_at.desc())
                )
                records = result.scalars().all()
                return [
                    {
                        "flow_id": r.flow_id,
                        "name": r.name,
                        "description": r.description,
                        "version": r.version,
                        "status": r.status,
                        "start_node_id": r.start_node_id,
                        "end_node_id": r.end_node_id,
                        "metadata": r.metadata_,
                        "nodes": r.nodes,
                        "edges": r.edges,
                    }
                    for r in records
                ]
        except Exception as exc:
            logger.debug(f"[PostgresFlowRepository.list_all] failed, fallback to memory: {exc}")
            return await flow_repository.list_all()


def get_flow_repository():
    """运行时选择 PG 或内存仓库."""
    try:
        from agentportcore.engine.infrastructure.postgres.database import DatabaseManager

        if DatabaseManager.is_available():
            return PostgresFlowRepository()
    except Exception:
        pass
    return flow_repository
