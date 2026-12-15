"""把项目内置的 Agent 能力定义注册为 Langfuse 托管 Skills（UI Skills 栏目）。

背景（有依据）：
  * Langfuse v4.88 UI 的 **Skills** 栏目读 Postgres ``skills/skill_files/skill_blobs``
    三张表，数据只能通过"版本化文件包"注册产生（SDK v5 ``api.skills.create_version``，
    公共 API ``POST /api/public/skills``，``files=[{path, content}]``，skill 名由主文件
    ``SKILL.md`` 的 frontmatter ``name`` 决定）。项目此前从未注册过 skill，导致
    Skills 栏目恒为空（``skills.all`` tRPC 返回 ``totalItems: 0``）。
  * 本脚本把 engine seed 定义的 7 个 Agent 能力（``agent_prompts_v20`` 的
    ``system_prompt`` + ``tool_acl_v20`` 的 block/allow 工具列表，见
    ``engine/alembic/versions/a7b8c9d0e1f2_v30_swarm_seed_data.py``）映射为 Langfuse
    skill 资源，让 Skills 栏目具备真实、可追溯的数据。

幂等可重入（与 ``eval/scripts/`` 其它脚本一致）：默认跳过已存在同名 skill；
``--force`` 则为已存在 skill 追加一个新版本。

用法：
  python eval/scripts/sync_skills_to_langfuse.py            # 全量（缺省幂等跳过已存在）
  python eval/scripts/sync_skills_to_langfuse.py --dry-run  # 只统计不上传
  python eval/scripts/sync_skills_to_langfuse.py --force    # 强制为全部 skill 创建新版本
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()

from agentportcore.evaluation import langfuse_client


# 来源：engine/alembic/versions/a7b8c9d0e1f2_v30_swarm_seed_data.py
#   agent_prompts_v20(agent_slug, system_prompt) + tool_acl_v20(agent_slug, block_tools, allow_tools)
AGENT_SKILLS: list[dict[str, Any]] = [
    {
        "name": "chatbot",
        "description": "AgentPortCore 智能助手 — 按工具选择表执行对话与工具调用",
        "tags": ["agent", "chat", "frontend"],
        "system_prompt": "你是 AgentPortCore 智能助手。严格按工具选择表执行，禁止用错工具。",
        "block_tools": [],
        "allow_tools": [],
    },
    {
        "name": "legal_reviewer",
        "description": "法律合规审查 Agent — 对输出进行法律合规性审查，标记潜在风险",
        "tags": ["agent", "review", "compliance"],
        "system_prompt": "你是法律合规审查 Agent。对输出进行法律合规性审查，标记潜在风险。",
        "block_tools": ["exec_shell", "write_file"],
        "allow_tools": [],
    },
    {
        "name": "risk_assessor",
        "description": "风险评估 Agent — 识别并量化任务风险，给出缓解建议",
        "tags": ["agent", "review", "risk"],
        "system_prompt": "你是风险评估 Agent。识别并量化任务风险，给出缓解建议。",
        "block_tools": ["exec_shell"],
        "allow_tools": [],
    },
    {
        "name": "critic",
        "description": "批判审查 Agent — 对其他 Agent 输出进行质量批判，指出不足",
        "tags": ["agent", "review", "quality"],
        "system_prompt": "你是批判审查 Agent。对其他 Agent 的输出进行质量批判，指出不足。",
        "block_tools": ["exec_shell", "write_file", "delete_file"],
        "allow_tools": [],
    },
    {
        "name": "deep_researcher",
        "description": "深度研究 Agent — 对复杂问题进行多轮深度调研，给出结构化结论",
        "tags": ["agent", "research"],
        "system_prompt": "你是深度研究 Agent。对复杂问题进行多轮深度调研，给出结构化结论。",
        "block_tools": [],
        "allow_tools": [],
    },
    {
        "name": "subagent",
        "description": "子 Agent — 执行父 Agent 分派的具体子任务，返回简洁结果",
        "tags": ["agent", "subagent"],
        "system_prompt": "你是子 Agent。执行父 Agent 分派的具体子任务，返回简洁结果。",
        "block_tools": ["exec_shell"],
        "allow_tools": [],
    },
    {
        "name": "deep_agent",
        "description": "深度规划 Agent — 对高复杂度任务进行自主规划与工具调用",
        "tags": ["agent", "planning"],
        "system_prompt": "你是深度规划 Agent。对高复杂度任务进行自主规划与工具调用。",
        "block_tools": [],
        "allow_tools": [],
    },
]


def _skill_slug(name: str) -> str:
    """Langfuse skill 名仅允许小写字母/数字/单连字符（正则 ^[a-z0-9]+(?:-[a-z0-9]+)*$），下划线转连字符。"""
    return name.replace("_", "-")


def _build_skill_md(agent: dict[str, Any]) -> str:
    tags_yaml = "\n".join(f"  - {t}" for t in agent["tags"])
    body = (
        f"# {agent['name']}\n\n"
        f"{agent['description']}。\n\n"
        f"## 系统提示词（system_prompt）\n\n"
        f"> {agent['system_prompt']}\n\n"
        f"详见同包 `prompt.md`；工具权限详见 `tool_acl.md`。\n"
    )
    return (
        f"---\nname: {_skill_slug(agent['name'])}\n"
        f"description: {agent['description']}\ntags:\n{tags_yaml}\n---\n\n{body}"
    )


def _build_prompt_md(agent: dict[str, Any]) -> str:
    return f"# {agent['name']} — system_prompt\n\n{agent['system_prompt']}\n"


def _build_tool_acl_md(agent: dict[str, Any]) -> str:
    block = ", ".join(agent["block_tools"]) if agent["block_tools"] else "（无）"
    allow = ", ".join(agent["allow_tools"]) if agent["allow_tools"] else "（全部允许）"
    return (
        f"# {agent['name']} — 工具权限（tool_acl）\n\n"
        f"- block_tools: {block}\n"
        f"- allow_tools: {allow}\n"
    )


def _build_files(agent: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"path": "SKILL.md", "content": _build_skill_md(agent)},
        {"path": "prompt.md", "content": _build_prompt_md(agent)},
        {"path": "tool_acl.md", "content": _build_tool_acl_md(agent)},
    ]


def sync(*, dry_run: bool = False, force: bool = False) -> tuple[int, int]:
    existing = set(langfuse_client.list_skill_names())
    created = 0
    skipped = 0
    for agent in AGENT_SKILLS:
        slug = _skill_slug(agent["name"])
        if slug in existing and not force:
            print(f"[skip] {agent['name']} ({slug}): 已存在（使用 --force 可创建新版本）")
            skipped += 1
            continue
        if dry_run:
            print(f"[dry-run] {agent['name']} ({slug}): 将注册 skill（3 文件）")
            continue
        ok = langfuse_client.create_skill_version(
            _build_files(agent),
            commit_message=f"sync {agent['name']} from agent_prompts_v20 seed",
        )
        if ok:
            print(f"[done] {agent['name']} ({slug}): 已注册 skill")
            created += 1
            existing.add(slug)
        else:
            print(f"[fail] {agent['name']} ({slug}): 注册失败（Langfuse 未配置/不可达）")
    return created, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步项目 Agent 能力到 Langfuse Skills 栏目")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不上传")
    parser.add_argument("--force", action="store_true", help="为已存在 skill 也创建新版本")
    args = parser.parse_args(argv)

    if not langfuse_client.langfuse_configured():
        print("[error] Langfuse 未配置：缺少 LANGFUSE_PUBLIC_KEY/SECRET_KEY/BASE_URL 环境变量", file=sys.stderr)
        return 2

    created, skipped = sync(dry_run=args.dry_run, force=args.force)
    mode = "dry-run" if args.dry_run else ("force" if args.force else "default")
    print(f"\n=== 汇总：创建/更新 {created} 个，跳过 {skipped} 个（已存在），mode={mode} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())