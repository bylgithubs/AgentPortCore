#!/usr/bin/env python3
"""AgentPortCore 提问用例测试驱动（模拟 product-a 前端调用链路）。

用法:
  python harness.py --message "你好" --tag smoke
  python harness.py --message "..." --kb-ids kb_xxx --thread t1 --tag rag
  python harness.py --message "..." --agent-slug orchestrator --tag l4
  python harness.py --attach /path/to/file.pdf --message "总结这个附件" --tag attach
  python harness.py --login-only          # 仅打印登录信息/可用实例/KB
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

ENGINE = os.environ.get("APC_ENGINE", "http://localhost:5050")
TOKEN_CACHE = Path("/tmp/apc_token.json")
DEFAULT_USER = os.environ.get("APC_USER", "user123")
DEFAULT_PWD = os.environ.get("APC_PWD", "user123")
CLIENT = os.environ.get("APC_CLIENT", "product-a")


def _client(**kw) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30.0, read=180.0), trust_env=False, **kw)


def login(identifier: str = DEFAULT_USER, password: str = DEFAULT_PWD) -> dict:
    if TOKEN_CACHE.exists():
        try:
            data = json.loads(TOKEN_CACHE.read_text())
            if data.get("identifier") == identifier and data.get("expires_at", 0) > time.time() + 120:
                return data
        except Exception:
            pass
    with _client() as c:
        r = c.post(f"{ENGINE}/v1/auth/login", json={"identifier": identifier, "password": password, "client": CLIENT})
        r.raise_for_status()
        body = r.json()
    token = body["access_token"]
    user = body["user"]
    out = {"identifier": identifier, "token": token, "uid": user["uid"], "role": user.get("role"),
           "tenant_id": user.get("tenant_id"), "expires_at": time.time() + body.get("expires_in", 3600)}
    TOKEN_CACHE.write_text(json.dumps(out))
    return out


def auth_headers(auth: dict) -> dict:
    return {"Authorization": f"Bearer {auth['token']}"}


def create_run(auth: dict, message: str, thread_id: str | None = None,
               agent_slug: str | None = None, instance_id: str | None = None,
               content_blocks: list | None = None, metadata: dict | None = None,
               project_id: int | None = None) -> dict:
    payload: dict = {"message": message, "uid": auth["uid"]}
    if thread_id:
        payload["thread_id"] = thread_id
    if instance_id:
        payload["instance_id"] = instance_id
    elif agent_slug:
        payload["agent_slug"] = agent_slug
    if project_id is not None:
        payload["project_id"] = project_id
    if content_blocks:
        payload["content_blocks"] = content_blocks
    if metadata:
        payload["metadata"] = metadata
    with _client() as c:
        r = c.post(f"{ENGINE}/v1/runs", json=payload, headers=auth_headers(auth))
        if r.status_code >= 400:
            return {"_error": r.status_code, "_body": r.text}
        return r.json()


def parse_sse(text: str):
    events = []
    cur_event = "message"
    data_lines: list[str] = []
    for line in text.splitlines():
        if line == "":
            if data_lines:
                raw = "\n".join(data_lines)
                try:
                    data = json.loads(raw)
                except Exception:
                    data = raw
                events.append((cur_event, data))
            cur_event = "message"
            data_lines = []
            continue
        if line.startswith("event:"):
            cur_event = line[len("event:"):].strip() or "message"
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
    if data_lines:
        raw = "\n".join(data_lines)
        try:
            data = json.loads(raw)
        except Exception:
            data = raw
        events.append((cur_event, data))
    return events


def _payload(data) -> dict:
    if isinstance(data, dict):
        return data.get("payload") if isinstance(data.get("payload"), dict) else data
    return {}


def _extract_text(data) -> str:
    if not data:
        return ""
    if isinstance(data, str):
        return data
    p = _payload(data)
    if isinstance(p, str):
        return p
    if isinstance(p, dict):
        for k in ("content", "result", "output", "text"):
            if isinstance(p.get(k), str):
                return p[k]
        if isinstance(p.get("messages"), list):
            for m in reversed(p["messages"]):
                if isinstance(m, dict) and m.get("role") == "assistant" and isinstance(m.get("content"), str):
                    return m["content"]
    return ""


def stream_events(run_id: str, auth: dict, timeout: float = 180.0) -> list[tuple[str, dict]]:
    url = f"{ENGINE}/v1/runs/{run_id}/events"
    collected: list[tuple[str, dict]] = []
    deadline = time.time() + timeout
    terminal = {"run_completed", "run_failed", "run_cancelled", "run_interrupted"}
    seen_terminal = False
    with _client() as c:
        try:
            with c.stream("GET", url, headers=auth_headers(auth)) as resp:
                if resp.status_code >= 400:
                    collected.append(("_stream_error", {"status": resp.status_code, "body": resp.text}))
                    return collected
                buf = ""
                for chunk in resp.iter_text():
                    buf += chunk
                    while "\n\n" in buf:
                        frame, buf = buf.split("\n\n", 1)
                        for ev, data in parse_sse(frame + "\n\n"):
                            collected.append((ev, data))
                            if ev in terminal:
                                seen_terminal = True
                    if seen_terminal or time.time() > deadline:
                        break
        except Exception as e:
            collected.append(("_stream_exception", {"error": str(e)[:200]}))
    # 轮询兜底: 若 SSE 未捕获到终止事件, 轮询 run 状态
    if not seen_terminal:
        with _client() as c:
            while time.time() < deadline:
                try:
                    r = c.get(f"{ENGINE}/v1/runs/{run_id}", headers=auth_headers(auth))
                    if r.status_code == 200:
                        st = r.json().get("status")
                        if st in ("completed", "failed", "cancelled", "interrupted"):
                            collected.append((f"run_{st}", {"payload": {"status": st}}))
                            break
                except Exception:
                    pass
                time.sleep(2)
    return collected


def summarize(events: list[tuple[str, dict]], run_id: str, auth: dict) -> dict:
    summary = {"run_id": run_id, "events": len(events)}
    dag = {}
    tools = []
    approvals = []
    warnings = []
    errors = []
    assistant_chunks = []
    plan_meta = {}
    seen_events: dict[str, int] = {}
    for ev, data in events:
        seen_events[ev] = seen_events.get(ev, 0) + 1
        p = _payload(data)
        if ev == "dag_plan_built":
            for k in ("primary_agent", "plan_type", "complexity_level",
                      "complexity_source", "complexity_confidence", "plan_source", "tier"):
                if k in p:
                    plan_meta[k] = p[k]
            if p.get("nodes"):
                plan_meta["node_count"] = len(p["nodes"])
        elif ev == "dag_plan":
            dag["primary_agent"] = p.get("primary_agent") or dag.get("primary_agent")
            nodes = p.get("nodes") or []
            if nodes:
                dag["node_count"] = len(nodes)
                dag["wave_count"] = len({n.get("wave") for n in nodes if isinstance(n, dict)})
                dag["nodes"] = [{"id": n.get("id"), "agent": n.get("agent_slug") or n.get("agent"), "wave": n.get("wave")} for n in nodes if isinstance(n, dict)]
        elif ev == "dag_node_completed":
            dag.setdefault("completed", []).append(p.get("node_id"))
        elif ev == "dag_node_failed":
            dag.setdefault("failed", []).append({"node": p.get("node_id"), "error": str(p.get("error"))[:120]})
        elif ev in ("dag_completed", "dag_plan_complete"):
            dag["success"] = p.get("success")
        elif ev == "dag_replan":
            dag.setdefault("replans", []).append(p.get("reason"))
        elif ev == "tool_start":
            tools.append({"tool": p.get("tool_name") or p.get("name") or p.get("tool"), "step": p.get("step_id")})
        elif ev == "tool_end":
            name = p.get("tool_name") or p.get("name") or p.get("tool")
            matched = None
            for t in reversed(tools):
                if t.get("tool") == name and "status" not in t:
                    matched = t
                    break
            if matched:
                matched["status"] = p.get("status") or "ok"
                matched["error"] = str(p.get("error") or "")[:120] or None
            elif name:
                tools.append({"tool": name, "status": p.get("status") or "ok",
                              "error": str(p.get("error") or "")[:120] or None})
        elif ev == "approval_required":
            approvals.append({"request_id": p.get("request_id"), "tool": p.get("tool"), "risk": p.get("risk")})
        elif ev == "approval_resumed":
            if approvals:
                approvals[-1]["status"] = "approved"
        elif ev == "system_warning":
            warnings.append(str(p)[:200])
        elif ev in ("run_failed",):
            errors.append(str(p.get("error") or p.get("message") or data)[:300])
        elif ev == "assistant_message":
            txt = _extract_text(data)
            if txt:
                assistant_chunks.append(txt)
        elif ev in ("chat_model_stream", "loading"):
            txt = _extract_text(data)
            if txt:
                assistant_chunks.append(txt)
    summary["seen_events"] = seen_events
    summary["plan_meta"] = plan_meta
    summary["dag"] = dag
    summary["tools"] = tools
    summary["approvals"] = approvals
    summary["warnings"] = warnings
    summary["errors"] = errors
    txt = "".join(assistant_chunks).strip()
    summary["assistant_snippet"] = txt[:600]
    summary["assistant_len"] = len(txt)
    # final run status
    try:
        with _client() as c:
            r = c.get(f"{ENGINE}/v1/runs/{run_id}", headers=auth_headers(auth))
            if r.status_code == 200:
                d = r.json()
                summary["final_status"] = d.get("status")
                summary["error_message"] = d.get("error_message")
                summary["run_type"] = d.get("run_type")
                if not summary["errors"] and d.get("error_message"):
                    summary["errors"].append(str(d["error_message"])[:300])
    except Exception as e:
        summary["final_status"] = f"poll_error:{e}"
    return summary


def upload_multimodal(auth: dict, path: str) -> dict:
    with _client() as c:
        with open(path, "rb") as f:
            files = {"file": (Path(path).name, f)}
            data = {"uid": auth["uid"]}
            r = c.post(f"{ENGINE}/v1/multimodal/upload", headers=auth_headers(auth),
                       files=files, data=data)
        r.raise_for_status()
        return r.json()


def list_instances(auth: dict) -> list:
    with _client() as c:
        r = c.post(f"{ENGINE}/v1/agent-configs/list-visible", headers=auth_headers(auth),
                   json={"tenant_id": "global", "user_id": auth["uid"], "group_ids": ["default-group"]})
        if r.status_code != 200:
            return []
        return r.json()


def list_kbs(auth: dict) -> list:
    with _client() as c:
        r = c.get(f"{ENGINE}/v1/knowledge/kbs", headers=auth_headers(auth), params={"uid": auth["uid"]})
        if r.status_code != 200:
            return []
        data = r.json()
        if isinstance(data, list):
            return data
        return data.get("items") or data.get("bases") or data.get("kbs") or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--message", "-m", default=None)
    ap.add_argument("--thread", default=None)
    ap.add_argument("--agent-slug", default=None)
    ap.add_argument("--instance-id", default=None)
    ap.add_argument("--kb-ids", default=None, help="comma separated kb ids")
    ap.add_argument("--attach", default=None, help="path to attachment file")
    ap.add_argument("--tag", default="case")
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--login-only", action="store_true")
    ap.add_argument("--identifier", default=DEFAULT_USER)
    ap.add_argument("--password", default=DEFAULT_PWD)
    ap.add_argument("--json", action="store_true", help="output raw json summary")
    args = ap.parse_args()

    auth = login(args.identifier, args.password)
    print(f"[auth] uid={auth['uid']} role={auth['role']} tenant={auth['tenant_id']}", file=sys.stderr)

    if args.login_only:
        insts = list_instances(auth)
        print(f"[instances] {len(insts)} visible:", file=sys.stderr)
        for i in insts:
            if not i.get("is_subagent"):
                print(f"  - id={i.get('instance_id')} slug={i.get('manifest_slug')} "
                      f"name={i.get('manifest_name')} default={i.get('is_default')} "
                      f"levels={i.get('supported_plan_levels')}", file=sys.stderr)
        kbs = list_kbs(auth)
        print(f"[kbs] {len(kbs)}:", file=sys.stderr)
        for k in kbs:
            print(f"  - id={k.get('id')} name={k.get('name')} status={k.get('status')}", file=sys.stderr)
        return

    if not args.message:
        ap.error("--message required (or --login-only)")

    thread = args.thread or f"thread-test-{int(time.time())}"
    content_blocks = None
    if args.attach:
        up = upload_multimodal(auth, args.attach)
        print(f"[upload] {up}", file=sys.stderr)
        key = up.get("key") or up.get("object_key")
        url = up.get("url") or up.get("storage_url") or up.get("download_url") or key
        mime = up.get("mime_type") or up.get("content_type") or "application/octet-stream"
        content_blocks = [{"type": "document", "url": url, "mime_type": mime,
                           "metadata": {"filename": Path(args.attach).name}}]

    metadata = None
    if args.kb_ids:
        metadata = {"kb_ids": [k.strip() for k in args.kb_ids.split(",") if k.strip()]}

    created = create_run(auth, args.message, thread_id=thread, agent_slug=args.agent_slug,
                         instance_id=args.instance_id, content_blocks=content_blocks, metadata=metadata)
    if "_error" in created:
        print(f"[create_run FAILED] {created['_error']}: {created['_body'][:500]}", file=sys.stderr)
        print(json.dumps({"tag": args.tag, "ok": False, "create_error": created}, ensure_ascii=False))
        return
    run_id = created.get("run_id") or created.get("id")
    print(f"[run] id={run_id} thread={thread} created={created.get('created')}", file=sys.stderr)

    events = stream_events(run_id, auth, timeout=args.timeout)
    summary = summarize(events, run_id, auth)
    summary["tag"] = args.tag
    summary["thread_id"] = thread
    summary["ok"] = summary.get("final_status") == "completed" and not summary["errors"]
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()