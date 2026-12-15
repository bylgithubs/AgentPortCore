from __future__ import annotations

import uuid
from typing import Any

from agentportcore.engine.agents.prompt_registry import DEFAULT_PROMPT
from agentportcore.engine.infrastructure.postgres.database import db_manager
from agentportcore.engine.infrastructure.postgres.models import (
    KnowledgePromptTemplate as TemplateModel,
)
from loguru import logger
from sqlalchemy import select

_DEFAULT_TEMPLATES: dict[str, dict[str, Any]] = {
    "rag_qa": {
        "name": "RAG 问答助手",
        "scene": "chat",
        "template_text": DEFAULT_PROMPT,
        "context_prefix": "\n\n【检索到的知识】\n",
        "context_suffix": "\n\n---\n\n请基于以上知识回答：",
        "question_prefix": "",
        "variable_schema": {},
        "variables": {},
    },
    "rag_summary": {
        "name": "RAG 总结归纳",
        "scene": "summary",
        "template_text": (
            "你是一个专业的内容总结助手。请基于以下检索到的知识片段，"
            "对用户指定的主题进行结构化总结。"
        ),
        "context_prefix": "\n\n【待总结的知识片段】\n",
        "context_suffix": "\n\n---\n\n请对以上内容进行结构化总结：",
        "question_prefix": "",
        "variable_schema": {},
        "variables": {},
    },
    "rag_analyze": {
        "name": "RAG 深度分析",
        "scene": "analysis",
        "template_text": (
            "你是一个数据分析助手。请基于以下知识片段，"
            "对用户提出的问题进行深度分析，包括事实提取、逻辑推理、关联发现。"
        ),
        "context_prefix": "\n\n【分析依据 - 知识片段】\n",
        "context_suffix": "\n\n---\n\n请基于以上知识进行深度分析：",
        "question_prefix": "",
        "variable_schema": {},
        "variables": {},
    },
}


async def ensure_default_templates(*, uid: str = "system") -> int:
    count = 0
    async with db_manager.session(uid=uid) as db:
        for key, spec in _DEFAULT_TEMPLATES.items():
            existing = (
                await db.execute(
                    select(TemplateModel).where(
                        TemplateModel.scene == spec["scene"],
                        TemplateModel.is_system.is_(True),
                        TemplateModel.uid == uid,
                    )
                )
            ).scalar_one_or_none()
            if existing:
                if existing.is_system:
                    changed = False
                    for _f in (
                        "name", "template_text", "context_prefix",
                        "context_suffix", "question_prefix",
                    ):
                        _new = spec.get(_f)
                        if _new is not None and getattr(existing, _f) != _new:
                            setattr(existing, _f, _new)
                            changed = True
                    if changed:
                        existing.version = existing.version + 1
                        count += 1
                continue

            template_id = f"sys_{key}"
            model = TemplateModel(
                id=template_id,
                uid=uid,
                name=spec["name"],
                description=f"System default template for scene: {spec['scene']}",
                scene=spec["scene"],
                template_text=spec["template_text"],
                context_prefix=spec["context_prefix"],
                context_suffix=spec["context_suffix"],
                question_prefix=spec["question_prefix"],
                variable_schema=spec["variable_schema"],
                variables=spec["variables"],
                is_default=True,
                is_system=True,
                version=1,
            )
            db.add(model)
            count += 1

    if count > 0:
        logger.info(f"synced {count} default prompt templates (seeded or updated)")
    return count


async def create_template(
    *,
    uid: str,
    name: str,
    scene: str = "chat",
    template_text: str,
    description: str | None = None,
    context_prefix: str | None = None,
    context_suffix: str | None = None,
    question_prefix: str | None = None,
    variable_schema: dict[str, Any] | None = None,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    template_id = f"pt_{uuid.uuid4().hex[:12]}"

    async with db_manager.session(uid=uid) as db:
        model = TemplateModel(
            id=template_id,
            uid=uid,
            name=name,
            description=description,
            scene=scene,
            template_text=template_text,
            context_prefix=context_prefix,
            context_suffix=context_suffix,
            question_prefix=question_prefix,
            variable_schema=variable_schema or {},
            variables=variables or {},
            version=1,
        )
        db.add(model)

    return await get_template(template_id, uid=uid)


async def get_template(template_id: str, *, uid: str) -> dict[str, Any] | None:
    async with db_manager.read_session(uid=uid) as db:
        row = (
            await db.execute(
                select(TemplateModel).where(
                    TemplateModel.id == template_id, TemplateModel.uid == uid
                )
            )
        ).scalar_one_or_none()
    return _row_to_dict(row) if row else None


async def list_templates(
    *,
    uid: str,
    scene: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    async with db_manager.read_session(uid=uid) as db:
        stmt = (
            select(TemplateModel)
            .where(TemplateModel.uid == uid)
            .order_by(TemplateModel.is_system.desc(), TemplateModel.updated_at.desc())
            .limit(limit)
        )
        if scene:
            stmt = stmt.where(TemplateModel.scene == scene)
        rows = (await db.execute(stmt)).scalars().all()
    return [_row_to_dict(r) for r in rows]


async def update_template(
    template_id: str,
    *,
    uid: str,
    name: str | None = None,
    description: str | None = None,
    template_text: str | None = None,
    scene: str | None = None,
    context_prefix: str | None = None,
    context_suffix: str | None = None,
    question_prefix: str | None = None,
    variables: dict[str, Any] | None = None,
    is_default: bool | None = None,
) -> dict[str, Any] | None:
    async with db_manager.session(uid=uid) as db:
        row = (
            await db.execute(
                select(TemplateModel).where(
                    TemplateModel.id == template_id, TemplateModel.uid == uid
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None

        if row.is_system and template_text is None:
            pass
        elif row.is_system:
            template_id = f"pt_{uuid.uuid4().hex[:12]}"
            new_row = TemplateModel(
                id=template_id,
                uid=uid,
                name=name or row.name + " (customized)",
                description=description or row.description,
                scene=scene or row.scene,
                template_text=template_text or row.template_text,
                context_prefix=context_prefix if context_prefix is not None else row.context_prefix,
                context_suffix=context_suffix if context_suffix is not None else row.context_suffix,
                question_prefix=question_prefix if question_prefix is not None else row.question_prefix,
                variable_schema=row.variable_schema,
                variables=variables or row.variables,
                version=row.version + 1,
                is_default=is_default if is_default is not None else row.is_default,
            )
            db.add(new_row)
            return await get_template(template_id, uid=uid)

        if name is not None:
            row.name = name
        if description is not None:
            row.description = description
        if template_text is not None:
            row.template_text = template_text
            row.version = row.version + 1
        if scene is not None:
            row.scene = scene
        if context_prefix is not None:
            row.context_prefix = context_prefix
        if context_suffix is not None:
            row.context_suffix = context_suffix
        if question_prefix is not None:
            row.question_prefix = question_prefix
        if variables is not None:
            row.variables = variables
        if is_default is not None:
            row.is_default = is_default

    return await get_template(template_id, uid=uid)


async def delete_template(template_id: str, *, uid: str) -> bool:
    from sqlalchemy import delete

    async with db_manager.session(uid=uid) as db:
        row = (
            await db.execute(
                select(TemplateModel).where(
                    TemplateModel.id == template_id,
                    TemplateModel.uid == uid,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return False
        if row.is_system:
            logger.warning(f"cannot delete system template {template_id}")
            return False
        await db.execute(
            delete(TemplateModel).where(TemplateModel.id == template_id)
        )
    return True


async def get_template_for_scene(scene: str, *, uid: str) -> dict[str, Any] | None:
    async with db_manager.read_session(uid=uid) as db:
        stmt = (
            select(TemplateModel)
            .where(TemplateModel.uid == uid, TemplateModel.scene == scene)
            .order_by(TemplateModel.is_default.desc(), TemplateModel.is_system.desc())
            .limit(1)
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
    return _row_to_dict(row) if row else None


def render_template(
    template: dict[str, Any],
    *,
    context_text: str = "",
    question: str = "",
    extra_vars: dict[str, Any] | None = None,
) -> str:
    base = template.get("template_text", "")
    prefix = template.get("context_prefix") or ""
    suffix = template.get("context_suffix") or ""
    q_prefix = template.get("question_prefix") or ""

    if context_text:
        base = base + prefix + context_text + suffix

    if question:
        base = base + "\n\n" + q_prefix + question

    variables = template.get("variables") or {}
    if extra_vars:
        variables = {**variables, **extra_vars}

    try:
        for key, val in variables.items():
            base = base.replace(f"{{{{{key}}}}}", str(val))
    except Exception:
        pass

    return base


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "uid": row.uid,
        "name": row.name,
        "description": row.description,
        "scene": row.scene,
        "template_text": row.template_text,
        "context_prefix": row.context_prefix,
        "context_suffix": row.context_suffix,
        "question_prefix": row.question_prefix,
        "variable_schema": row.variable_schema or {},
        "variables": row.variables or {},
        "is_default": row.is_default,
        "version": row.version,
        "is_system": row.is_system,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }