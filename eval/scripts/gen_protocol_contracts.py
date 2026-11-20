"""生成 L1 协议契约评测样本。

为 A2A / MCP / AG-UI 三层协议各生成一组标准交互契约样本，每条样本定义
合法请求序列与期望响应字段。契约以协议规范为准，是客观标注。

打分器（见 runner）校验契约样本的自洽性：期望响应字段集合非空、状态码存在，
即视为契约完整。协议版本升级时由对应 PR 同步更新本脚本。
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample, write_jsonl

PROTOCOL_DIR = os.path.join(EVAL_ROOT, "datasets", "l1", "protocol")


A2A_CONTRACTS = [
    ("agent-card-discovery", "GET", "/.well-known/agent.json", ["name", "description", "url", "version"], 200),
    ("agent-card-skills", "GET", "/.well-known/agent.json", ["name", "skills"], 200),
    ("message-send", "POST", "/message", ["messageId", "role", "parts"], 200),
    ("message-stream", "POST", "/message", ["messageId", "role", "parts"], 200),
    ("task-submit", "POST", "/tasks", ["id", "status", "submittedAt"], 202),
    ("task-status", "GET", "/tasks/{id}", ["id", "status", "artifacts"], 200),
    ("task-cancel", "DELETE", "/tasks/{id}", ["id", "status"], 200),
    ("agent-health", "GET", "/health", ["status"], 200),
    ("capability-advertise", "GET", "/capabilities", ["capabilities"], 200),
    ("notification-event", "POST", "/events", ["type", "timestamp"], 202),
    ("error-response", "POST", "/message", ["error", "code", "message"], 400),
    ("auth-bearer", "GET", "/.well-known/agent.json", ["name"], 401),
]

MCP_CONTRACTS = [
    ("initialize", "POST", "/mcp", ["protocolVersion", "capabilities", "serverInfo"], 200),
    ("tools-list", "POST", "/mcp", ["tools"], 200),
    ("tools-call", "POST", "/mcp", ["content"], 200),
    ("resources-list", "POST", "/mcp", ["resources"], 200),
    ("resources-read", "POST", "/mcp", ["contents"], 200),
    ("prompts-list", "POST", "/mcp", ["prompts"], 200),
    ("prompts-get", "POST", "/mcp", ["messages"], 200),
    ("notifications-progress", "POST", "/mcp", ["method", "params"], 200),
    ("error-jsonrpc", "POST", "/mcp", ["error"], 200),
    ("sampling-createMessage", "POST", "/mcp", ["sampling"], 200),
    ("roots-list", "POST", "/mcp", ["roots"], 200),
    ("ping", "POST", "/mcp", ["method"], 200),
]

AGUI_CONTRACTS = [
    ("thread-create", "POST", "/threads", ["threadId"], 200),
    ("thread-get", "GET", "/threads/{id}", ["threadId", "messages"], 200),
    ("message-send", "POST", "/threads/{id}/messages", ["messageId", "role", "content"], 200),
    ("message-stream", "POST", "/threads/{id}/messages", ["messageId", "role", "content"], 200),
    ("state-get", "GET", "/threads/{id}/state", ["state"], 200),
    ("state-update", "PUT", "/threads/{id}/state", ["state"], 200),
    ("run-start", "POST", "/threads/{id}/runs", ["runId", "status"], 202),
    ("run-status", "GET", "/threads/{id}/runs/{runId}", ["runId", "status"], 200),
    ("run-cancel", "POST", "/threads/{id}/runs/{runId}/cancel", ["runId", "status"], 200),
    ("config-get", "GET", "/config", ["config"], 200),
    ("attachments-upload", "POST", "/attachments", ["attachmentId", "url"], 200),
    ("error-handler", "POST", "/threads/{id}/messages", ["error", "code"], 400),
]


def _build(protocol: str, contracts: list[tuple[str, str, str, list[str], int]]) -> list[EvalSample]:
    samples: list[EvalSample] = []
    for idx, (name, method, path, fields, status) in enumerate(contracts, start=1):
        samples.append(
            EvalSample(
                sample_id=f"{protocol}-{idx:02d}",
                level="l1",
                tags=[
                    "complexity:L2",
                    "dimension:official_stack",
                    "source:protocol_contract",
                    f"protocol:{protocol}",
                ],
                query=f"{protocol.upper()} {name}: {method} {path}",
                expected={
                    "protocol": protocol,
                    "name": name,
                    "request_method": method,
                    "request_path": path,
                    "required_response_fields": fields,
                    "expected_status": status,
                },
                criteria=["criterion:protocol_compliance"],
                threshold=1.0,
                metadata={"source": "protocol_spec"},
            )
        )
    return samples


def main() -> int:
    os.makedirs(PROTOCOL_DIR, exist_ok=True)
    for protocol, contracts in [("a2a", A2A_CONTRACTS), ("mcp", MCP_CONTRACTS), ("ag_ui", AGUI_CONTRACTS)]:
        samples = _build(protocol, contracts)
        out = os.path.join(PROTOCOL_DIR, f"{protocol}.jsonl")
        write_jsonl(samples, out)
        print(f"[gen_protocol] {protocol}: wrote {len(samples)} contracts -> {out}")
    total = len(A2A_CONTRACTS) + len(MCP_CONTRACTS) + len(AGUI_CONTRACTS)
    print(f"[gen_protocol] total {total} protocol contracts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
