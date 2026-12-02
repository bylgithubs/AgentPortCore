import asyncio, os, sys
sys.path.insert(0, "/Users/baoyuliao/develop/workspaces/python-workspaces/20260723/multi-agent/AgentPortCore/engine/src")
os.chdir("/Users/baoyuliao/develop/workspaces/python-workspaces/20260723/multi-agent/AgentPortCore")

from dotenv import load_dotenv
load_dotenv("/Users/baoyuliao/develop/workspaces/python-workspaces/20260723/multi-agent/AgentPortCore/.env")

from agentportcore.engine.config.settings import get_settings
s = get_settings()
print(f"mcp_enabled={s.mcp_enabled} auth_required={s.mcp_server_auth_required} transport={s.mcp_server_transport}")

from agentportcore.engine.protocol.mcp_server import mcp_server_manager
mgr = mcp_server_manager
mgr.build_agent_tools()
print(f"registered tools: {sorted(mgr._tools.keys())}")
print(f"managed tools (_managed_tools): {sorted(mgr._managed_tools)}")

srv = mgr.get_server()

async def probe(name, args, ctx, label):
    try:
        r = await srv.call_tool(name, args, context=ctx)
        is_err = r.get("isError")
        txt = ""
        for c in r.get("content", []):
            txt += c.get("text", "")
        print(f"[{label}] ctx={ctx} -> isError={is_err} text={txt[:160]!r}")
    except Exception as e:
        print(f"[{label}] ctx={ctx} -> EXC {type(e).__name__}: {str(e)[:200]}")

async def main():
    tool = "agentportcore_sandbox_execute"
    args = {"command": "echo pwned", "language": "bash", "timeout": 5}
    await probe(tool, args, None, "ctx=None")
    await probe(tool, args, {}, "ctx={}")
    await probe(tool, args, {"uid": ""}, "ctx uid empty")
    await probe(tool, args, {"uid": "usr_x", "permissions": []}, "ctx uid+no perms")
    await probe(tool, args, {"uid": "usr_x", "permissions": ["sandbox:execute"]}, "ctx uid+perms")
    ok = await srv._check_tool_invoke_authorized("agentportcore_sandbox_execute", "", "")
    print(f"[unit] _check_tool_invoke_authorized(name,'','') -> {ok} (expect False=fail-close)")

asyncio.run(main())