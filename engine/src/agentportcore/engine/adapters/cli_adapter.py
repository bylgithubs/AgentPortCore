"""CLI Adapter — 命令行入口，双核心六边形架构 (DCHA) Layer 3 适配器层入口。

分层约定（数字越小越基础，Layer 0 = 地基）：Layer 3 适配器层（本层） → Layer 2 应用门面层 → Layer 1 领域核心层
"""

使用方式:
  python -m agentportcore.engine.adapters.cli run "你好" --user alice
  python -m agentportcore.engine.adapters.cli quota q_agent_1 status
  python -m agentportcore.engine.adapters.cli decompose "全栈系统设计"

硬边界: 只依赖 application.EngineOrchestrator.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from agentportcore.engine.application.engine_orchestrator import (
    EngineOrchestrator,
    RunRequest,
)


def _json(v) -> str:
    return json.dumps(v, ensure_ascii=False, indent=2, default=str)


async def _async_run(args) -> int:
    orch = EngineOrchestrator()

    if args.command == "run":
        plan = await orch.run(
            RunRequest(
                user_input=args.user_input,
                subject=args.user,
                available_agents=[{"slug": a} for a in (args.agents or [])],
            )
        )
        print(_json(plan))
        return 0

    if args.command == "quota":
        if args.sub == "status":
            status = await orch.stable.quota.get_status(args.agent_slug)
            print(_json(status))
            return 0

    if args.command == "decompose":
        subs = await orch.dynamic.semantic.decompose(args.user_input)
        print(_json(subs))
        return 0

    if args.command == "perms":
        ok = orch.stable.permission.check(args.subject, args.action, args.resource)
        print(f"{'ALLOW' if ok else 'DENY'}  {args.subject} / {args.action} / {args.resource}")
        return 0

    print(f"Unknown subcommand: {args.command} {args.sub}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agentportcore-cli",
        description="AgentPortCore Engine CLI — 双核心六边形架构 (DCHA) Layer 3 入口",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="编排执行一次完整 run")
    p_run.add_argument("user_input")
    p_run.add_argument("--user", default="cli_user")
    p_run.add_argument("--agents", nargs="*", default=[])

    p_q = sub.add_parser("quota", help="配额查询")
    p_q_sub = p_q.add_subparsers(dest="sub", required=True)
    p_q_s = p_q_sub.add_parser("status")
    p_q_s.add_argument("agent_slug")

    p_d = sub.add_parser("decompose", help="复杂度驱动子任务分解")
    p_d.add_argument("user_input")

    p_p = sub.add_parser("perms", help="权限检查")
    p_p.add_argument("subject")
    p_p.add_argument("action")
    p_p.add_argument("resource")

    args = parser.parse_args(argv)
    return asyncio.run(_async_run(args))


if __name__ == "__main__":
    sys.exit(main())