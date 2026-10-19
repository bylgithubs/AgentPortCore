from __future__ import annotations

import uuid

from agentmesh.engines.langgraph_pg.infrastructure.postgres.models import AgentManifest
from agentmesh.shared.database.pool import get_async_session_factory
from sqlalchemy import select


class PostgresAgentRegistry:
    def __init__(self):
        self.factory = get_async_session_factory()

    async def register(self, manifest: dict) -> dict:
        async with self.factory() as session:
            obj = AgentManifest(
                id=str(uuid.uuid4()),
                agent_slug=manifest.get("agent_slug", ""),
                name=manifest.get("name", manifest.get("agent_slug", "")),
                description=manifest.get("description", ""),
                capabilities=manifest.get("capabilities", []),
                system_prompt=manifest.get("system_prompt", ""),
                tools=manifest.get("tools", []),
                memory_scope=manifest.get("memory_scope", "none"),
                risk_level=manifest.get("risk_level", "low"),
                version=manifest.get("version", "1.0.0"),
            )
            session.add(obj)
            await session.commit()
            return {
                "id": obj.id,
                "agent_slug": obj.agent_slug,
                "name": obj.name,
            }

    async def get(self, agent_slug: str) -> dict | None:
        async with self.factory() as session:
            result = await session.execute(select(AgentManifest).where(AgentManifest.agent_slug == agent_slug))
            obj = result.scalar_one_or_none()
            if not obj:
                return None
            return {
                "id": obj.id,
                "agent_slug": obj.agent_slug,
                "name": obj.name,
                "description": obj.description,
                "capabilities": obj.capabilities,
                "system_prompt": obj.system_prompt,
                "tools": obj.tools,
                "memory_scope": obj.memory_scope,
                "risk_level": obj.risk_level,
                "version": obj.version,
            }

    async def list(self, limit: int = 100) -> list[dict]:
        async with self.factory() as session:
            result = await session.execute(select(AgentManifest).limit(limit))
            return [
                {
                    "id": r.id,
                    "agent_slug": r.agent_slug,
                    "name": r.name,
                    "description": r.description,
                    "version": r.version,
                    "is_active": r.is_active,
                }
                for r in result.scalars().all()
            ]


    async def upsert(self, manifest: dict) -> dict:
        slug = manifest.get("agent_slug", "")
        existing = await self.get(slug)
        if existing:
            async with self.factory() as session:
                result = await session.execute(
                    select(AgentManifest).where(AgentManifest.agent_slug == slug)
                )
                obj = result.scalar_one()
                obj.name = manifest.get("name", obj.name)
                obj.description = manifest.get("description", obj.description)
                obj.capabilities = manifest.get("capabilities", obj.capabilities)
                obj.system_prompt = manifest.get("system_prompt", obj.system_prompt)
                obj.tools = manifest.get("tools", obj.tools)
                obj.memory_scope = manifest.get("memory_scope", obj.memory_scope)
                obj.risk_level = manifest.get("risk_level", obj.risk_level)
                obj.version = manifest.get("version", obj.version)
                await session.commit()
            return {"id": existing["id"], "agent_slug": slug, "name": obj.name}
        return await self.register(manifest)
