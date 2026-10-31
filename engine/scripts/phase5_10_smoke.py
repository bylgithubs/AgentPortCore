"""
Phase 5-10 真实环境 Smoke 检查脚本

检查清单:
  1. Python 核心依赖 (langgraph / langchain / deepagents) 是否可导入
  2. PostgreSQL + pgvector 连接是否可用 (可选, PlanMemory 用)
  3. LLM API key 环境变量是否已配置
  4. Phase 5-10 核心服务骨架实例化是否成功
  5. LangGraph StateGraph 能否正常 compile + 跑一个空图

不做真实 LLM 调用, 只做骨架冒烟.
"""
from __future__ import annotations

import asyncio
import os
import sys
import traceback
from dataclasses import dataclass


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""


def check_langgraph() -> CheckResult:
    try:
        import langgraph
        import langgraph.graph
        import langgraph.graph.state
        return CheckResult("langgraph + StateGraph import", True, f"v{getattr(langgraph, '__version__', '?')}")
    except Exception as e:
        return CheckResult("langgraph import", False, str(e))


def check_langchain() -> CheckResult:
    try:
        import langchain_core
        return CheckResult("langchain_core import", True, f"v{getattr(langchain_core, '__version__', '?')}")
    except Exception as e:
        return CheckResult("langchain_core import", False, str(e))


def check_deepagents() -> CheckResult:
    try:
        import deepagents
        return CheckResult("deepagents import", True, f"v{getattr(deepagents, '__version__', '?')}")
    except Exception as e:
        return CheckResult("deepagents import", False, str(e))


def check_pgvector_optional() -> CheckResult:
    url = os.environ.get("DATABASE_URL") or os.environ.get("PGVECTOR_URL")
    if not url:
        return CheckResult("pgvector 连接 (可选)", True, "跳过: 未配置 DATABASE_URL, 使用 SQLite in-memory")
    try:
        import asyncpg
        async def _ping():
            conn = await asyncpg.connect(url)
            await conn.execute("SELECT 1")
            await conn.close()
        asyncio.run(_ping())
        return CheckResult("pgvector 连接", True, "OK")
    except Exception as e:
        return CheckResult("pgvector 连接", False, str(e))


def check_llm_env() -> CheckResult:
    candidates = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DASHSCOPE_API_KEY", "ARK_API_KEY"]
    found = [k for k in candidates if os.environ.get(k)]
    if found:
        return CheckResult("LLM API Key", True, f"已配置: {found}")
    return CheckResult("LLM API Key (可选)", True, "跳过: 生产调用前配置 OPENAI_API_KEY")


def check_phase5_10_services() -> list[CheckResult]:
    results = []
    services = [
        ("Phase 5 PlanMemory", "agentportcore.engine.domain.dynamic.services.plan_memory", "PlanMemory"),
        ("Phase 6 NativeLLMPlanner", "agentportcore.engine.domain.dynamic.services.llm_native_planner", "NativeLLMPlanner"),
        ("Phase 6 PlannerAgent", "agentportcore.engine.domain.dynamic.services.planner_agent", "PlannerAgent"),
        ("Phase 7 LLMConditionalEvaluator", "agentportcore.engine.domain.dynamic.services.llm_conditional_evaluator", "LLMConditionalEvaluator"),
        ("Phase 8 DynamicNodeManager", "agentportcore.engine.domain.dynamic.services.dynamic_node_manager", "DynamicNodeManager"),
        ("Phase 8 Replanner", "agentportcore.engine.domain.dynamic.services.replanner", "Replanner"),
        ("Phase 9 MetaCognitionService", "agentportcore.engine.domain.dynamic.services.meta_cognition", "MetaCognitionService"),
        ("Phase 10 FederationGateway", "agentportcore.engine.infrastructure.federation.gateway", "FederationGateway"),
    ]
    for label, mod_path, cls_name in services:
        try:
            import importlib
            mod = importlib.import_module(mod_path)
            cls = getattr(mod, cls_name)
            instance = cls()
            results.append(CheckResult(label, True, f"{cls_name}() OK"))
        except Exception as e:
            results.append(CheckResult(label, False, f"{cls_name}(): {e}"))
    return results


def check_langgraph_smoke() -> CheckResult:
    try:
        from langgraph.graph import StateGraph, START, END

        def node_a(s):
            return {**s, "a_done": True}

        def node_b(s):
            return {**s, "b_done": True}

        g = StateGraph(dict)
        g.add_node("a", node_a)
        g.add_node("b", node_b)
        g.add_edge(START, "a")
        g.add_edge("a", "b")
        g.add_edge("b", END)

        app = g.compile()
        result = app.invoke({})
        assert result.get("a_done"), "node_a 未执行"
        assert result.get("b_done"), "node_b 未执行"
        return CheckResult("LangGraph StateGraph compile + invoke", True, "OK")
    except Exception as e:
        return CheckResult("LangGraph StateGraph smoke", False, f"{e}\n{traceback.format_exc()}")


def main() -> None:
    print("=" * 60)
    print("Phase 5-10 真实环境 Smoke 检查")
    print("=" * 60)

    all_checks: list[CheckResult] = []
    all_checks.append(check_langgraph())
    all_checks.append(check_langchain())
    all_checks.append(check_deepagents())
    all_checks.append(check_pgvector_optional())
    all_checks.append(check_llm_env())
    all_checks.extend(check_phase5_10_services())
    all_checks.append(check_langgraph_smoke())

    passed = sum(1 for c in all_checks if c.passed)
    total = len(all_checks)

    for c in all_checks:
        icon = "✅" if c.passed else "❌"
        print(f"  {icon} {c.name}")
        if c.detail:
            print(f"     {c.detail}")

    print(f"\n  通过率: {passed}/{total}")

    failed = [c for c in all_checks if not c.passed]
    if failed:
        print(f"\n  需要修复 ({len(failed)} 项):")
        for c in failed:
            print(f"    - {c.name}: {c.detail}")
        sys.exit(1)
    else:
        print("\n  🎉 所有检查通过! Phase 5-10 真实环境就绪.")
        sys.exit(0)


if __name__ == "__main__":
    main()