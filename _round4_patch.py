"""Round 4 补丁脚本 — 推进上轮剩余 5 项待办"""
import ast, os, json, re, sys

BASE = "engine/src/agentportcore/engine"

def _p(fp):
    return os.path.join(BASE, fp)

# ═══════════════════════════════════════════
# #1  Replanner S4 真实 LLM 重写子图
# ═══════════════════════════════════════════
rp = _p("domain/dynamic/services/replanner.py")
with open(rp) as f:
    c = f.read()

# 1a. Add _call_llm_for_rewrite method
llm_method_src = """
    async def _call_llm_for_rewrite(
        self,
        failed_node: DagNode,
        dag_session: DagSession,
    ) -> str | None:
        '''调用真实 LLM 根据失败节点 generate 新 DagPlan describe.

        通过 agent_registry.get("planner_agent") 获取 LLM planner,
        如果 agent_registry 不可用则返回 None, S4 自动 fallback 到 dag_plan_builder.
        '''
        try:
            from agentportcore.engine.infrastructure.container import agent_registry
            planner = agent_registry.get("planner_agent") or agent_registry.get("replan_agent")
            if planner is None:
                return None
        except Exception:
            return None

        prompt_lines = [
            "You are a DAG replanner. The following node FAILED in execution:",
            f"  node_id: {failed_node.node_id}",
            f"  description: {failed_node.description}",
            f"  agent_slug: {failed_node.agent_slug}",
            f"  reason: {dag_session.last_error or 'unknown'}",
            "",
            "Generate a JSON describe for a replacement subgraph with this shape:",
            '{"query": str, "primary_agent": str, "sub_agents": [str]}',
            "Return ONLY the JSON.",
        ]
        prompt = "\\n".join(prompt_lines)
        try:
            result = await planner.generate(prompt)
            if result:
                return result.strip()
        except Exception as exc:
            self._logger.warning("Replanner S4 LLM call failed: %s", exc)
        return None

"""

marker = "    @staticmethod\n    def _collect_descendants"
if marker in c and "_call_llm_for_rewrite" not in c:
    c = c.replace(marker, llm_method_src + marker)
    with open(rp, 'w') as f:
        f.write(c)
    ast.parse(c)
    print("  ✅ 1a _call_llm_for_rewrite method")
else:
    print(f"  ⚠️ 1a marker_found={marker in c}, already_present={'_call_llm_for_rewrite' in c}")

# 1b. Integrate LLM into execute_rewrite_subgraph
with open(rp) as f:
    c = f.read()

old_block = """        new_subgraph_nodes: list[DagNode] = []
        intent_summary = f"Rewrite after failure: {failed_node.description or failed_node_id}"
        if self._builder is not None:
            try:
                from agentportcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput

                primary_agent = failed_node.agent_slug
                existing_slugs = {n.agent_slug for n in kept_nodes}
                fallback_pool = ["researcher_agent", "analyst_agent", "writer_agent"]
                sub_agents = [s for s in fallback_pool if s not in existing_slugs]

                rebuilt = self._builder.build(
                    BuildPlanInput(
                        query=intent_summary,
                        primary_agent=primary_agent,
                        sub_agents=sub_agents[:2],
                        complexity_level=dag_session.dag_plan.complexity_level,
                        custom_nodes=[],
                    )
                )"""

new_block = """        new_subgraph_nodes: list[DagNode] = []
        intent_summary = f"Rewrite after failure: {failed_node.description or failed_node_id}"

        llm_describe = await self._call_llm_for_rewrite(failed_node, dag_session)
        llm_input: dict | None = None
        if llm_describe:
            try:
                parsed = json.loads(llm_describe)
                llm_input = {
                    "query": parsed.get("query", intent_summary),
                    "primary_agent": parsed.get("primary_agent", failed_node.agent_slug),
                    "sub_agents": parsed.get("sub_agents", []),
                }
                self._logger.info("Replanner S4: LLM describe parsed OK")
            except (json.JSONDecodeError, AttributeError):
                self._logger.warning("Replanner S4: LLM describe not valid JSON, using raw as query")
                llm_input = {"query": llm_describe, "primary_agent": failed_node.agent_slug, "sub_agents": []}

        if self._builder is not None:
            try:
                from agentportcore.engine.domain.dynamic.services.dag_plan_builder import BuildPlanInput

                li = llm_input or {}
                primary_agent = li.get("primary_agent") or failed_node.agent_slug
                existing_slugs = {n.agent_slug for n in kept_nodes}
                fallback_pool = ["researcher_agent", "analyst_agent", "writer_agent"]
                llm_sub = li.get("sub_agents", []) or []
                sub_agents = [s for s in llm_sub + fallback_pool if s not in existing_slugs][:2]

                rebuilt = self._builder.build(
                    BuildPlanInput(
                        query=li.get("query") or intent_summary,
                        primary_agent=primary_agent,
                        sub_agents=sub_agents,
                        complexity_level=dag_session.dag_plan.complexity_level,
                        custom_nodes=[],
                    )
                )"""

if old_block in c:
    c = c.replace(old_block, new_block)
    with open(rp, 'w') as f:
        f.write(c)
    ast.parse(c)
    print("  ✅ 1b S4 LLM-first integration")
else:
    print("  ⚠️ 1b block not found")

# 1c. import json
with open(rp) as f:
    c = f.read()
if "import json" not in c:
    c = re.sub(r'^(import \w+)', r'import json\n\1', c, count=1, flags=re.MULTILINE)
    with open(rp, 'w') as f:
        f.write(c)
    ast.parse(c)
    print("  ✅ 1c import json")
else:
    print("  ℹ️ 1c import json already present")

# ═══════════════════════════════════════════
# #2  Grafana dashboard JSON template
# ═══════════════════════════════════════════
os.makedirs("docker/grafana/dashboards", exist_ok=True)
dashboard = {
    "annotations": {"list": [{"builtIn": 1, "datasource": "-- Grafana --", "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"}]},
    "description": "AgentPortCore Engine Execution Metrics",
    "editable": True,
    "fiscalYearStartMonth": 0,
    "graphTooltip": 0,
    "links": [],
    "panels": [
        {"title": "DAG Wave Duration (ms)", "type": "timeseries", "gridPos": {"h": 8, "w": 12, "x": 0, "y": 0},
         "targets": [
             {"expr": "histogram_quantile(0.95, rate(agentportcore_dag_wave_duration_ms_bucket[5m]))", "legendFormat": "p95"},
             {"expr": "histogram_quantile(0.50, rate(agentportcore_dag_wave_duration_ms_bucket[5m]))", "legendFormat": "p50"},
             {"expr": "histogram_quantile(0.99, rate(agentportcore_dag_wave_duration_ms_bucket[5m]))", "legendFormat": "p99"}]},
        {"title": "Node Execution Status", "type": "stat", "gridPos": {"h": 8, "w": 6, "x": 12, "y": 0},
         "targets": [
             {"expr": "sum(rate(agentportcore_node_completed_total[5m]))", "legendFormat": "completed/s"},
             {"expr": "sum(rate(agentportcore_node_failed_total[5m]))", "legendFormat": "failed/s"},
             {"expr": "sum(rate(agentportcore_node_blocked_total[5m]))", "legendFormat": "blocked/s"}]},
        {"title": "Federated Requests per Engine", "type": "timeseries", "gridPos": {"h": 8, "w": 6, "x": 18, "y": 0},
         "targets": [{"expr": "sum(rate(agentportcore_federated_requests_total[5m])) by (engine_id)", "legendFormat": "{{engine_id}}"}]},
        {"title": "Active DAG Sessions", "type": "stat", "gridPos": {"h": 8, "w": 12, "x": 0, "y": 8},
         "targets": [{"expr": "agentportcore_dag_sessions_active", "legendFormat": "active sessions"}]},
        {"title": "Replanner Triggers by Strategy", "type": "timeseries", "gridPos": {"h": 8, "w": 12, "x": 12, "y": 8},
         "targets": [{"expr": "sum(rate(agentportcore_replanner_triggers_total[5m])) by (strategy)", "legendFormat": "{{strategy}}"}]},
    ],
    "schemaVersion": 38,
    "tags": ["agentportcore", "engine", "execution"],
    "templating": {"list": []},
    "time": {"from": "now-1h", "to": "now"},
    "title": "AgentPortCore — Execution Overview",
    "uid": "agentportcore-exec",
    "version": 1,
}
dash_path = "docker/grafana/dashboards/agentportcore.json"
with open(dash_path, 'w') as f:
    json.dump(dashboard, f, indent=2)
print(f"  ✅ #2 Grafana dashboard → {dash_path} ({len(dashboard['panels'])} panels)")

# ═══════════════════════════════════════════
# #3  FederationRouter max_hop_count anti-recursion
# ═══════════════════════════════════════════
adv = _p("server/routers/advanced.py")
with open(adv) as f:
    c = f.read()

if "max_hop_count" not in c:
    inject_hop = '''
    # ── Anti-recursion: max_hop_count = 3 ──
    hop_count = 0
    _hop_header = "x-federation-hop"
    if isinstance(req, dict):
        hop_count = int(((req.get("headers") or {}).get(_hop_header, 0)) or 0)
    if hop_count >= 3:
        return {"status": "error", "reason": "max_hop_count exceeded (3)", "hop_count": hop_count}

'''
    marker = 'Falls back to local AgentExecutor.\n    """\n'
    if marker in c:
        c = c.replace(marker, marker + inject_hop)
        with open(adv, 'w') as f:
            f.write(c)
        ast.parse(c)
        print("  ✅ #3a max_hop_count=3 anti-recursion check")
    else:
        print("  ⚠️ #3a marker not found")

    # httpx forward header bump
    with open(adv) as f:
        c2 = f.read()
    if "X-Federation-Hop" not in c2 and "httpx.AsyncClient" in c2:
        c2 = c2.replace(
            '"Content-Type": "application/json",',
            '"Content-Type": "application/json",\n                    "X-Federation-Hop": str(hop_count + 1),'
        )
        with open(adv, 'w') as f:
            f.write(c2)
        ast.parse(c2)
        print("  ✅ #3b httpx forward bumps X-Federation-Hop")

# ═══════════════════════════════════════════
# #4  SemanticPort.match_agents type hint consistency
# ═══════════════════════════════════════════
pg_sig = re.search(r'async def match_agents\([^)]+\) -> (\S+)', open(_p("domain/dynamic/ports/port_groups.py")).read())
pgi_sig = re.search(r'async def match_agents\([^)]+\) -> (\S+)', open(_p("domain/dynamic/services/port_group_impl.py")).read())
proto_ret = pg_sig.group(1) if pg_sig else "?"
impl_ret = pgi_sig.group(1) if pgi_sig else "?"
ok = proto_ret == impl_ret == "list[dict[str, Any]]"
print(f"  {'✅' if ok else '⚠️'} #4 match_agents type hint: Protocol={proto_ret}, Impl={impl_ret}")

# ═══════════════════════════════════════════
# #5  DagExecutorV2 wave 级 metrics 隔离
# ═══════════════════════════════════════════
v2 = _p("domain/dynamic/services/dag_exec_v2.py")
with open(v2) as f:
    c = f.read()

if "_WAVE_METRICS" not in c:
    c = c.replace(
        '    _METRICS_LOCK = threading.Lock()',
        '''    _METRICS_LOCK = threading.Lock()
    _WAVE_METRICS: dict[str, dict[str, Any]] = {}
    _WAVE_METRICS_LOCK = threading.Lock()'''
    )
    with open(v2, 'w') as f:
        f.write(c)
    ast.parse(c)
    print("  ✅ #5a _WAVE_METRICS class var + lock")

with open(v2) as f:
    c = f.read()
if "def record_wave_metric" not in c:
    wave_helpers = '''
    @classmethod
    def record_wave_metric(cls, wave_id: str, key: str, value) -> None:
        """Wave 级 metrics 写入, 自动初始化 wave dict."""
        with cls._WAVE_METRICS_LOCK:
            if wave_id not in cls._WAVE_METRICS:
                cls._WAVE_METRICS[wave_id] = {}
            cls._WAVE_METRICS[wave_id][key] = value

    @classmethod
    def get_wave_metrics(cls, wave_id: str) -> dict:
        with cls._WAVE_METRICS_LOCK:
            return dict(cls._WAVE_METRICS.get(wave_id, {}))

    @classmethod
    def clear_wave_metrics(cls, wave_id: str) -> None:
        with cls._WAVE_METRICS_LOCK:
            cls._WAVE_METRICS.pop(wave_id, None)

'''
    marker = "    def _evaluate_conditional"
    if marker in c:
        c = c.replace(marker, wave_helpers + marker)
        with open(v2, 'w') as f:
            f.write(c)
        ast.parse(c)
        print("  ✅ #5b record_wave_metric / get_wave_metrics / clear_wave_metrics")
    else:
        print("  ⚠️ #5b marker not found")

print("\n═══ Verifying ast for all patched files ═══")
all_ok = True
for fp in [rp, adv, v2]:
    try:
        ast.parse(open(fp).read())
        print(f"  ✅ {os.path.basename(fp)}")
    except SyntaxError as e:
        print(f"  ❌ {os.path.basename(fp)}: {e}")
        all_ok = False

print(f"\n{'═══ ROUND 4 PATCHES COMPLETE ═══' if all_ok else '═══ SOME FILES HAVE SYNTAX ERRORS ═══'}")
sys.exit(0 if all_ok else 1)