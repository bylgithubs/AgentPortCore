#!/usr/bin/env python3
import sys, json, time
sys.path.insert(0, "/Users/baoyuliao/develop/workspaces/python-workspaces/20260723/multi-agent/AgentPortCore/notes/test")
import harness

KB = "401e1503ef2542e3b359d38e8b3b9f0e"

CASES = [
    {"tag": "C1", "msg": "你好，介绍一下你自己", "timeout": 120},
    {"tag": "G1", "msg": "帮我写一首关于秋天的短诗", "timeout": 120, "no_thread": True},
    {"tag": "G2", "msg": "1+1 等于几", "timeout": 120},
    {"tag": "A3", "msg": "今天北京天气怎么样，适合出门吗", "timeout": 180},
    {"tag": "D1", "msg": "智能客服知识库中，关于工单处理流程是怎么规定的？", "timeout": 240, "kb": True},
    {"tag": "D2", "msg": "知识库中有没有提到智能客服的 SLA 服务等级协议？具体指标是多少？", "timeout": 240, "kb": True},
    {"tag": "D4", "msg": "知识库中关于火星殖民计划的预算是多少？", "timeout": 180, "kb": True},
    {"tag": "D3", "msg": "我们公司智能客服产品的核心优势是什么？", "timeout": 240},
    {"tag": "F1", "msg": "用沙箱执行：计算 1 到 100 的和，把结果写入 /tmp/sum.txt 再读出来", "timeout": 240},
    {"tag": "F2", "msg": "检索智能客服知识库中退款流程的内容", "timeout": 240, "kb": True},
    {"tag": "C2", "msg": "用 Python 计算斐波那契数列第 20 项，写出完整代码，运行后总结计算结果", "timeout": 300},
]

def compact(tag, s):
    pm = s.get("plan_meta", {})
    dag = s.get("dag", {})
    tools = [t.get("tool") for t in s.get("tools", []) if t.get("tool")]
    return {
        "tag": tag, "ok": s.get("ok"), "status": s.get("final_status"),
        "run_type": s.get("run_type"), "complexity": pm.get("complexity_level"),
        "plan_source": pm.get("plan_source"), "plan_type": pm.get("plan_type"),
        "nodes": dag.get("node_count"), "waves": dag.get("wave_count"),
        "tools": tools, "n_events": s.get("events"),
        "errs": s.get("errors"), "alen": s.get("assistant_len"),
    }

def main():
    auth = harness.login()
    print(f"[auth] uid={auth['uid']} role={auth['role']}", flush=True)
    for c in CASES:
        t0 = time.time()
        thread = None if c.get("no_thread") else f"th-{c['tag']}-{int(t0)}"
        metadata = {"kb_ids": [KB]} if c.get("kb") else None
        created = harness.create_run(auth, c["msg"], thread_id=thread, metadata=metadata)
        if "_error" in created:
            print("RESULT " + json.dumps({"tag": c["tag"], "create_error": created["_error"], "body": created["_body"][:200]}, ensure_ascii=False), flush=True)
            continue
        rid = created.get("run_id") or created.get("id")
        events = harness.stream_events(rid, auth, timeout=c["timeout"])
        s = harness.summarize(events, rid, auth)
        s["ok"] = s.get("final_status") == "completed" and not s.get("errors")
        line = compact(c["tag"], s)
        line["elapsed"] = round(time.time() - t0, 1)
        print("RESULT " + json.dumps(line, ensure_ascii=False), flush=True)
    print("=== DONE ===")

if __name__ == "__main__":
    main()