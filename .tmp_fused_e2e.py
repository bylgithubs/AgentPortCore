import requests, json, time, sys

BASE = "http://localhost:5050"

def run_case(name, message, plan_override=None, timeout_s=240):
    tid = f"fused-{name}-{int(time.time())}"
    payload = {"thread_id": tid, "uid": "user123", "message": message}
    if plan_override:
        if plan_override.get("plan_type"):
            payload["plan_type"] = plan_override["plan_type"]
        if plan_override.get("plan_data") is not None:
            payload["plan_data"] = plan_override["plan_data"]
    r = requests.post(f"{BASE}/v1/runs", json=payload, timeout=120).json()
    rid = r.get("run_id")
    if not rid:
        return {"name": name, "error": str(r)}
    status = "running"
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            d = requests.get(f"{BASE}/v1/runs/{rid}", timeout=10).json()
            status = d.get("status")
        except Exception:
            status = "?"
        if status in ("completed", "failed", "cancelled"):
            break
        time.sleep(3)
    evs = []
    try:
        rep = requests.get(f"{BASE}/v1/runs/{rid}/events/replay",
                           params={"limit": 5000}, timeout=40).json()
        evs = rep.get("events") or []
    except Exception:
        pass
    def et(e): return e.get("event_type") or e.get("type")
    dpb = [e for e in evs if et(e) == "dag_plan_built"]
    plan_source = complexity = total_nodes = total_waves = primary = None
    if dpb:
        p = dpb[-1].get("payload") or {}
        plan_source = p.get("plan_source"); complexity = p.get("complexity_level")
        total_nodes = p.get("total_nodes"); total_waves = p.get("total_waves")
        primary = p.get("primary_agent")
    am = [e for e in evs if et(e) == "assistant_message"]
    out_len = 0
    if am:
        c = (am[-1].get("payload") or {}).get("content") or ""
        out_len = len(str(c))
    failed = any(et(e) == "run_failed" for e in evs)
    types = sorted(set(et(e) for e in evs))
    return {"name": name, "rid": rid, "status": status, "failed": failed,
            "plan_source": plan_source, "complexity": complexity,
            "nodes": total_nodes, "waves": total_waves, "primary": primary,
            "out_len": out_len, "types": types}

def main():
    cases = json.loads(sys.argv[1]) if len(sys.argv) > 1 else []
    results = []
    for c in cases:
        print(f"\n=== RUN {c['name']}: {c['message'][:40]} ===", flush=True)
        res = run_case(c["name"], c["message"], c.get("override"))
        print(json.dumps(res, ensure_ascii=False), flush=True)
        results.append(res)
    print("\n===== SUMMARY =====")
    for r in results:
        print(f"- {r['name']}: status={r.get('status')} plan_source={r.get('plan_source')} "
              f"complexity={r.get('complexity')} nodes={r.get('nodes')} out_len={r.get('out_len')} "
              f"failed={r.get('failed')}")

if __name__ == "__main__":
    main()