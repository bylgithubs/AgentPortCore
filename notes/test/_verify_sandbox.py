#!/usr/bin/env python3
import json, time, sys
import httpx

ENGINE = "http://localhost:5050"
MSG = ("请在沙箱中执行 Python 代码计算 1 到 100 的和，把结果写入 /tmp/sum.txt，"
       "再读出来告诉我最终结果。必须使用沙箱执行工具运行代码并读写文件，不要心算。")

def login():
    with httpx.Client(timeout=30.0, trust_env=False) as c:
        r = c.post(f"{ENGINE}/v1/auth/login",
                   json={"identifier": "user123", "password": "user123", "client": "product-a"})
        r.raise_for_status()
        b = r.json()
        return {"token": b["access_token"], "uid": b["user"]["uid"],
                "tenant_id": b["user"].get("tenant_id")}

def parse_sse(text):
    events, cur, buf = [], "message", []
    for line in text.splitlines():
        if line == "":
            if buf:
                raw = "\n".join(buf)
                try: data = json.loads(raw)
                except Exception: data = raw
                events.append((cur, data))
            cur, buf = "message", []
            continue
        if line.startswith("event:"):
            cur = line[6:].strip() or "message"
        elif line.startswith("data:"):
            buf.append(line[5:].lstrip())
    if buf:
        raw = "\n".join(buf)
        try: data = json.loads(raw)
        except Exception: data = raw
        events.append((cur, data))
    return events

def main():
    auth = login()
    headers = {"Authorization": f"Bearer {auth['token']}"}
    thread = f"thread-sbx-{int(time.time())}"
    payload = {"message": MSG, "uid": auth["uid"], "thread_id": thread,
               "plan_type": "full_orchestration"}
    with httpx.Client(timeout=httpx.Timeout(30.0, read=240.0), trust_env=False) as c:
        r = c.post(f"{ENGINE}/v1/runs", json=payload, headers=headers)
        if r.status_code >= 400:
            print("CREATE ERROR", r.status_code, r.text[:500]); sys.exit(1)
        run = r.json()
        run_id = run["run_id"]
        print("run_id:", run_id, "thread:", thread)
        with c.stream("GET", f"{ENGINE}/v1/runs/{run_id}/events", headers=headers) as resp:
            text = resp.read().decode("utf-8", "replace")
    events = parse_sse(text)
    tool_uses, approvals, answer = [], [], ""
    for ev, data in events:
        if not isinstance(data, dict): continue
        p = data.get("payload") if isinstance(data.get("payload"), dict) else data
        if ev in ("tool_start", "tool_end") or (isinstance(p, dict) and p.get("tool_name")):
            tn = p.get("tool_name") or data.get("tool_name")
            if tn: tool_uses.append(tn)
        if ev in ("approval_required", "approval_resumed", "wf.approval"):
            approvals.append((ev, str(p)[:200]))
        if isinstance(p, dict):
            for k in ("content","result","output","text"):
                if isinstance(p.get(k), str) and len(p[k]) > len(answer):
                    answer = p[k]
    print("=== tool_uses ===")
    print(json.dumps(tool_uses, ensure_ascii=False))
    print("=== approvals ===")
    print(json.dumps(approvals, ensure_ascii=False)[:800])
    print("=== answer (tail) ===")
    print(answer[-1200:])
    out = {"run_id": run_id, "thread": thread, "tool_uses": tool_uses,
           "approvals": approvals, "answer": answer}
    with open("/tmp/apc_sandbox_verify.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("saved /tmp/apc_sandbox_verify.json")

if __name__ == "__main__":
    main()