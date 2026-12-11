from __future__ import annotations

from pathlib import Path

from loguru import logger

from agentportcore.engine.agents import skills as _skills_pkg
from agentportcore.engine.agents.skills.base import (
    SkillRegistration,
    discover_skills_in_directory,
    skill_registry,
)

SKILLS_DIR = Path(_skills_pkg.__file__).resolve().parent


def init_skills() -> None:
    """启动时从 Git 权威源扫描 skill.yaml 并注册到全局 SkillRegistry。

    本地 ``engine/.../agents/skills/**/skill.yaml`` 是唯一事实源；运行时与
    ``eval/scripts/sync.py`` 共用同一解析器 (``load_manifest_from_yaml``)，
    避免口径漂移。目录为空时无操作，不抛异常。
    """
    regs: list[SkillRegistration] = discover_skills_in_directory(str(SKILLS_DIR))
    for reg in regs:
        skill_registry.register(reg)
    names = [r.manifest.name for r in regs]
    logger.info(f"[skills] 从 Git 目录注册 {len(regs)} 个 skill: {names}")