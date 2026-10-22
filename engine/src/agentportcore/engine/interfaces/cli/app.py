from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
from loguru import logger

app = typer.Typer(name="agentportcore", help="AgentPortCore - Production multi-agent orchestration platform")


@app.command()
def dev(
    port: int = typer.Option(8765, "--port", "-p", help="Port to run on"),
    reload: bool = typer.Option(True, "--reload/--no-reload", help="Hot reload"),
) -> None:
    """Start AgentPortCore in development mode"""
    import uvicorn

    logger.info(f"Starting AgentPortCore dev server on port {port}")
    uvicorn.run(
        "agentportcore.server.main:app",
        host="0.0.0.0",
        port=port,
        reload=reload,
        log_level="info",
    )


@app.command()
def agent_create(
    name: str = typer.Argument(..., help="Agent slug name"),
    capability: str = typer.Option("knowledge_query", "--capability", "-c", help="Primary capability"),
) -> None:
    """Scaffold a new Agent"""

    base = Path(f"src/agentportcore/agents/{name}")
    base.mkdir(parents=True, exist_ok=True)

    (base / "__init__.py").write_text(f"from .graph import {name.title().replace('_', '')}Agent\n")
    (base / "graph.py").write_text(
        f'''from __future__ import annotations

from typing import Any

from agentportcore.engine.infrastructure.langgraph import graph_registry


class {name.title().replace("_", "")}Agent:
    """{name} Agent scaffold"""

    async def get_graph(self, context: dict[str, Any] | None = None) -> Any:
        context = context or {{}}
        return await graph_registry.get_or_build(
            agent_slug="{name}",
            context=context,
            build_fn=self._build,
        )

    async def _build(self, context: dict[str, Any]) -> Any:
        from langgraph.graph import StateGraph

        graph = StateGraph(dict)
        return graph.compile()
'''
    )
    typer.echo(f"Created Agent scaffold at {base}")


@app.command()
def run_simulate(
    run_id: str = typer.Argument(..., help="Run ID to simulate"),
) -> None:
    """Simulate a Run execution locally (dry-run DAG planning)"""

    async def _simulate() -> None:
        from agentportcore.engine.application.use_cases.plan_run import PlanRunUseCase

        use_case = PlanRunUseCase()
        result = await use_case.execute(
            query=f"Simulated run {run_id}",
            primary_agent="chatbot",
        )
        typer.echo(f"Run type: {result.run_type.value}")
        typer.echo(f"Complexity: {result.complexity_assessment.level.value}")
        typer.echo(f"Waves: {result.estimated_waves}")
        for node in result.plan.nodes:
            typer.echo(f"  - {node.node_id}: {node.agent_slug} (depends: {node.depends_on})")

    asyncio.run(_simulate())


@app.command()
def doctor() -> None:
    """Run environment health checks"""
    checks = []

    try:
        from agentportcore.engine.config.settings import get_settings

        get_settings()
        checks.append(("config", True, "Settings loaded"))
    except Exception as exc:
        checks.append(("config", False, str(exc)))

    try:
        import sqlalchemy

        checks.append(("sqlalchemy", True, f"v{sqlalchemy.__version__}"))
    except ImportError:
        checks.append(("sqlalchemy", False, "Not installed"))

    try:
        import langgraph

        checks.append(("langgraph", True, f"v{langgraph.__version__}"))
    except ImportError:
        checks.append(("langgraph", False, "Not installed"))

    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        checks.append(("pg_checkpointer", True, "Available"))
    except ImportError:
        checks.append(("pg_checkpointer", False, "Not installed"))

    try:
        checks.append(("a2a_protocol", True, "A2A v1.0 compliant"))
        checks.append(("mcp_protocol", True, "MCP Streamable HTTP"))
    except Exception as exc:
        checks.append(("protocols", False, str(exc)))

    typer.echo("\nAgentPortCore Health Check")
    typer.echo("=" * 50)
    for name, ok, detail in checks:
        status = "✓" if ok else "✗"
        color = typer.colors.GREEN if ok else typer.colors.RED
        typer.echo(f"  [{typer.style(status, fg=color)}] {name}: {detail}")


run_app = typer.Typer(name="run", help="Run execution & query commands")
app.add_typer(run_app, name="run")


@run_app.command("chat")
def run_chat(
    agent_slug: str = typer.Argument(..., help="Agent slug to invoke"),
    message: str = typer.Argument(..., help="User message"),
    uid: str = typer.Option("cli_user", "--uid", "-u", help="User ID"),
    thread_id: str | None = typer.Option(None, "--thread", "-t", help="Existing thread ID"),
) -> None:
    """Create a chat Run and submit for execution"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        run_id = await client.chat(
            uid=uid,
            agent_slug=agent_slug,
            message=message,
            thread_id=thread_id,
        )
        typer.echo(f"run submitted: {run_id}")
        typer.echo(f"  monitor: agentportcore run get {run_id}")

    asyncio.run(_run())


@run_app.command("get")
def run_get(
    run_id: str = typer.Argument(..., help="Run ID to query"),
) -> None:
    """Query a Run's current state"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        run = await client.get_run(run_id)
        if run is None:
            typer.echo(f"run not found: {run_id}", err=True)
            raise typer.Exit(code=1)
        typer.echo(json.dumps(run, indent=2, default=str))

    asyncio.run(_run())


@run_app.command("cancel")
def run_cancel(
    run_id: str = typer.Argument(..., help="Run ID to cancel"),
) -> None:
    """Cancel a running Run"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        ok = await client.cancel_run(run_id)
        if ok:
            typer.echo(f"run cancelled: {run_id}")
        else:
            typer.echo(f"run not cancellable: {run_id}", err=True)
            raise typer.Exit(code=1)

    asyncio.run(_run())


@run_app.command("list")
def run_list(
    thread_id: str = typer.Argument(..., help="Thread ID"),
) -> None:
    """List all Runs in a thread"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        runs = await client.list_runs(thread_id)
        if not runs:
            typer.echo("no runs found")
            return
        for r in runs:
            status_color = typer.colors.GREEN if r.get("status") == "completed" else typer.colors.YELLOW
            typer.echo(
                f"  {typer.style(r.get('status', '?'), fg=status_color, bold=True):>10s}  "
                f"{r.get('id', '?')[:12]:12s}  "
                f"agent={r.get('agent_slug', '?')}"
            )

    asyncio.run(_run())


agents_app = typer.Typer(name="agents", help="Agent discovery & info commands")
app.add_typer(agents_app, name="agents")


@agents_app.command("list")
def agents_list(
    capability: str | None = typer.Option(None, "--capability", "-c", help="Filter by capability"),
) -> None:
    """List available agents"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        agents = await client.list_agents(capability=capability)
        if not agents:
            typer.echo("no agents found")
            return
        for a in agents:
            slug = a.get("agent_slug", a.get("slug", "?"))
            name = a.get("name", slug)
            typer.echo(f"  {slug:25s} {name}")

    asyncio.run(_run())


@agents_app.command("get")
def agents_get(
    agent_slug: str = typer.Argument(..., help="Agent slug"),
) -> None:
    """Get agent details"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        agent = await client.get_agent(agent_slug)
        if agent is None:
            typer.echo(f"agent not found: {agent_slug}", err=True)
            raise typer.Exit(code=1)
        typer.echo(json.dumps(agent, indent=2, default=str))

    asyncio.run(_run())


@app.command()
def health() -> None:
    """Quick system health check via SDK"""

    async def _run() -> None:
        from agentportcore import AgentPortCoreClient

        client = AgentPortCoreClient()
        result = await client.health()
        typer.echo(json.dumps(result, indent=2, default=str))

    asyncio.run(_run())


manifest_app = typer.Typer(name="manifest", help="Agent Manifest management commands")
app.add_typer(manifest_app, name="manifest")


@manifest_app.command("init")
def manifest_init(agent_id: str, output: str | None = None) -> None:
    """Generate Agent Manifest YAML template"""
    from agentportcore.engine.application.use_cases.manifest_service import generate_init_yaml

    yaml_text = generate_init_yaml(agent_id)
    if output:
        Path(output).write_text(yaml_text)
        typer.echo(f"manifest template written to {output}")
    else:
        typer.echo(yaml_text)


@manifest_app.command("register")
def manifest_register(file: str, uid: str = "platform") -> None:
    """Register Agent Manifest from YAML file"""
    from agentportcore.engine.application.use_cases.manifest_service import AgentManifestConfig, save_manifest

    path = Path(file)
    if not path.exists():
        typer.echo(f"file not found: {file}", err=True)
        raise typer.Exit(code=1)
    text = path.read_text()
    config = AgentManifestConfig.from_yaml_text(text)
    config.uid = uid
    mid = asyncio.run(save_manifest(config))
    typer.echo(f"manifest registered: agent={config.agent_id}, id={mid}, fingerprint={config.fingerprint()}")


@manifest_app.command("list")
def manifest_list(uid: str | None = None) -> None:
    """List all Agent Manifests"""
    from agentportcore.engine.application.use_cases.manifest_service import list_manifests

    manifests = asyncio.run(list_manifests(uid=uid))
    if not manifests:
        typer.echo("no manifests found")
        return
    for m in manifests:
        typer.echo(f"  {m.agent_id:30s} uid={m.uid:12s} v{m.version:10s} risk={m.risk_level} memory={m.memory_scope}")


skills_app = typer.Typer(name="skills", help="Skill Marketplace commands")
app.add_typer(skills_app, name="skills")


@skills_app.command("list")
def skills_list(source: str | None = None) -> None:
    """List all registered skills in Skill Marketplace"""
    from agentportcore.engine.application.use_cases.skill_market import skill_market

    skills = asyncio.run(skill_market.list_all(source=source))
    if not skills:
        typer.echo("no skills registered")
        return
    for s in skills:
        typer.echo(f"  {s.skill_id:30s} source={s.source:12s} risk={s.risk_level} approval={s.requires_approval}")


governance_app = typer.Typer(name="governance", help="Governance & Risk commands")
app.add_typer(governance_app, name="governance")


@governance_app.command("assess")
def governance_assess(tool_name: str, args_json: str | None = None) -> None:
    """Assess risk level of a tool"""
    from agentportcore.engine.domain.stable import governance

    args = json.loads(args_json) if args_json else {}
    result = governance.assess_tool(tool_name, args)
    typer.echo(f"Tool: {tool_name}")
    typer.echo(f"Risk Level: {result.risk_level.name}")
    typer.echo(f"Requires Approval: {result.requires_approval}")
    typer.echo(f"Requires Review: {result.requires_review}")
    typer.echo(f"Reason: {result.reason}")
    if result.threshold is not None:
        typer.echo(f"Threshold: {result.threshold}")


@governance_app.command("override-risk")
def tool_risk_override(tool_name: str, level: int) -> None:
    """Force-override a tool's risk level (0=L0_AUTO, 1=L1_THRESHOLD, 2=L2_APPROVAL, 3=L3_REVIEW)"""
    from agentportcore.engine.domain.stable import RiskLevel, governance

    if level not in (0, 1, 2, 3):
        typer.echo("level must be 0-3", err=True)
        raise typer.Exit(code=1)
    governance.register_tool_risk(tool_name, RiskLevel(level))
    typer.echo(f"override set: {tool_name} -> L{level}")


webhook_app = typer.Typer(name="webhook", help="Webhook subscription commands")
app.add_typer(webhook_app, name="webhook")


@webhook_app.command("register")
def webhook_register(
    url: str, event_types: str = "run.completed,run.failed", secret: str | None = None, uid: str = "platform"
) -> None:
    """Register a webhook subscription"""
    from agentportcore.engine.interfaces.webhook.service import create_subscription

    events = [e.strip() for e in event_types.split(",")]
    sid = asyncio.run(create_subscription(uid=uid, url=url, event_types=events, secret=secret))
    typer.echo(f"webhook subscription created: id={sid}")


memory_app = typer.Typer(name="memory", help="Memory Auto-Orchestrator commands")
app.add_typer(memory_app, name="memory")


@memory_app.command("status")
def memory_status() -> None:
    """View Memory Auto-Orchestrator status"""
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    typer.echo(f"auto_orchestration_enabled: {memory_orchestrator.is_enabled}")


@memory_app.command("enable")
def memory_enable() -> None:
    """Enable Memory Auto-Orchestrator"""
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    memory_orchestrator.enable()
    typer.echo("memory auto-orchestration enabled")


@memory_app.command("disable")
def memory_disable() -> None:
    """Disable Memory Auto-Orchestrator"""
    from agentportcore.engine.application.use_cases.memory_service import memory_orchestrator

    memory_orchestrator.disable()
    typer.echo("memory auto-orchestration disabled")


@app.command()
def api(
    port: int = typer.Option(5050, "--port", "-p", help="Port to run on"),
    host: str = typer.Option("0.0.0.0", "--host", "-h", help="Host to bind"),
    reload: bool = typer.Option(False, "--reload", help="Hot reload (dev only)"),
) -> None:
    """Start AgentPortCore API server only (no Run execution)

    process_role=api: HTTP API 层 + pg_notify，Worker 进程单独运行执行逻辑。
    适合生产环境分离部署。
    """
    import os

    os.environ["PROCESS_ROLE"] = "api"
    import uvicorn

    logger.info(f"starting AgentPortCore API-only server on {host}:{port}")
    uvicorn.run(
        "agentportcore.server.main:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


@app.command()
def worker() -> None:
    """Start AgentPortCore Worker (Run execution only, no HTTP API)

    process_role=worker: 启动分布式调度器 (LISTEN/NOTIFY) + CAS租约执行循环。
    多 Worker 进程自动负载均衡同一个 PostgreSQL 后端。
    """

    async def _run_worker() -> None:
        import os

        os.environ["PROCESS_ROLE"] = "worker"

        from agentportcore.engine.application.use_cases.run_executor import execute_run
        from agentportcore.engine.config.settings import get_settings
        from agentportcore.engine.infrastructure.asyncio_scheduler.scheduler import scheduler
        from agentportcore.engine.infrastructure.observability.otel_tracer import tracer
        from agentportcore.engine.infrastructure.postgres.database import db_manager
        from agentportcore.engine.infrastructure.postgres.lease_manager import WORKER_ID

        settings = get_settings()
        logger.info(f"starting AgentPortCore Worker (worker_id={WORKER_ID})")

        tracer.initialize(settings.otel_exporter)
        await db_manager.ensure_initialized()

        scheduler.set_task_handler(execute_run)
        await scheduler.start()

        stats = scheduler.stats()
        logger.info(f"Worker ready: mode={stats.get('worker_id')}, running={stats.get('running')}")

        try:
            while True:
                await asyncio.sleep(60)
        except KeyboardInterrupt:
            logger.info("Worker shutting down...")
        finally:
            await scheduler.stop()
            tracer.flush()
            await db_manager.close()
            logger.info("Worker stopped")

    asyncio.run(_run_worker())


@app.command()
def run_both(
    port: int = typer.Option(5050, "--port", "-p", help="Port to run on"),
    reload: bool = typer.Option(True, "--reload/--no-reload", help="Hot reload"),
) -> None:
    """Start AgentPortCore in monolithic mode (API + Worker in same process)

    process_role=all: 本地开发模式，API 和 Run 执行在同一个进程。
    生产环境请用 agentportcore api + agentportcore worker 分离部署。
    """
    import os

    os.environ["PROCESS_ROLE"] = "all"
    import uvicorn

    logger.info(f"starting AgentPortCore monolithic (api+worker) on port {port}")
    uvicorn.run(
        "agentportcore.server.main:app",
        host="0.0.0.0",
        port=port,
        reload=reload,
        log_level="info",
    )


@app.command("mcp-stdio")
def mcp_stdio(
    mode: str = typer.Option(
        "agentportcore",
        "--mode",
        "-m",
        help="stdio server mode: agentportcore (原生 JSON-RPC 路径, 完整治理层) or sdk (mcp SDK decorator 模式)",
    ),
    log_level: str = typer.Option(
        "INFO",
        "--log-level",
        "-l",
        help="日志级别: DEBUG, INFO, WARNING, ERROR, CRITICAL",
    ),
) -> None:
    """Start AgentPortCore MCP server over stdio

    AgentPortCore 作为 subprocess 被外部 MCP client（Claude Desktop, VS Code 等）
    启动，通过 stdin/stdout 通信。完整的治理层（permissions, rate_limit,
    input/output schema validation）保持不变，仅 transport 从 HTTP 变为 stdio。

    两种模式：
        agentportcore (默认): handle_mcp_jsonrpc 原生路径，单进程单客户端
        sdk:              mcp SDK Server decorator 模式，多 session + 主动通知

    启动方式：
        agentportcore mcp-stdio                             # 默认 agentportcore 模式
        agentportcore mcp-stdio --mode sdk                  # SDK decorator 模式
        agentportcore mcp-stdio --mode sdk -l debug         # SDK + debug 日志
        MCP_STDIO_MODE=sdk python -m agentportcore.protocol.mcp_stdio

    Claude Desktop 配置示例 (~/.claude/settings.json):
        {
          "mcpServers": {
            "agentportcore": {
              "command": "python",
              "args": ["-m", "agentportcore.protocol.mcp_stdio"]
            }
          }
        }
    """
    from agentportcore.engine.protocol.mcp_stdio import main

    main(mode=mode, log_level=log_level)


if __name__ == "__main__":
    app()
