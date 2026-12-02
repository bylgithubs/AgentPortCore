import sys, traceback
sys.path.insert(0, "engine/src")
try:
    from agentportcore.engine.agents.domain_tools import get_sandbox_tools
    tools = get_sandbox_tools(uid="probe")
    print("count:", len(tools))
    print("names:", [getattr(t, "name", repr(t)) for t in tools])
except Exception:
    traceback.print_exc()