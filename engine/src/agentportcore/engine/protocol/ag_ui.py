"""AG-UI (Agent-User Interaction) 2026 协议标准

AG-UI 是 Linux Foundation AAIF 旗下的人机交互事件流协议，已发布稳定版。
事件模型：EventSourceMessage 格式 (event + data + 可选 id + 可选 retry)

AgentPortCore 事件类型 → AG-UI 标准事件的映射：

| AgentPortCore 内部事件        | AG-UI 标准事件           | 说明                           |
|--------------------------|-------------------------|--------------------------------|
| run_started              | TaskStatusUpdate        | task.state = "working"         |
| run_completed            | TaskStatusUpdate        | task.state = "completed"       |
| run_failed               | TaskStatusUpdate        | task.state = "failed"          |
| run_cancelled            | TaskStatusUpdate        | task.state = "cancelled"       |
| tool_start               | ToolCallUpdate          | tool.state = "invoking"        |
| tool_end                 | ToolCallUpdate          | tool.state = "done" / "failed" |
| dag_plan                 | PlanUpdate              | 结构化计划                     |
| dag_node_done            | PlanStepUpdate          | planStep.state = "completed"   |
| subagent_started         | SubagentStarted         | 嵌套 Agent 启动                |
| subagent_finished        | SubagentFinished        | 嵌套 Agent 结束                |
| assistant_message        | MessageUpdate           | AI 输出（最终）                |
| loading                  | MessageChunk            | AI 流式输出（chunk）           |
| custom                   | LogEvent                | 日志/调试事件                  |
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class AGUITaskStatus(StrEnum):
    PENDING = "pending"
    WORKING = "working"
    INPUT_REQUIRED = "input-required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class AGUIToolStatus(StrEnum):
    PENDING = "pending"
    INVOKING = "invoking"
    DONE = "done"
    FAILED = "failed"


class AGUIPlanStepStatus(StrEnum):
    PENDING = "pending"
    WORKING = "working"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class AGUIEvent:
    """AG-UI 标准事件"""

    event_type: str
    data: dict[str, Any]
    event_id: str | None = None
    retry: int | None = None

    def to_sse(self) -> str:
        lines = [f"event: {self.event_type}"]
        data_str = json.dumps(self.data, ensure_ascii=False, default=str)
        for line in data_str.split("\n"):
            lines.append(f"data: {line}")
        if self.event_id:
            lines.append(f"id: {self.event_id}")
        if self.retry:
            lines.append(f"retry: {self.retry}")
        return "\n".join(lines) + "\n\n"

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"event_type": self.event_type, "data": self.data}
        if self.event_id:
            result["event_id"] = self.event_id
        if self.retry:
            result["retry"] = self.retry
        return result


_AGUI_EVENT_MAP: dict[str, tuple[str, str | None]] = {
    "run_started": ("task.status-update", "working"),
    "run_completed": ("task.status-update", "completed"),
    "run_failed": ("task.status-update", "failed"),
    "run_cancelled": ("task.status-update", "canceled"),
    "run_input": ("log.message", None),
    "tool_start": ("tool.call-update", "invoking"),
    "tool_end": ("tool.call-update", "done"),
    "dag_plan": ("plan.update", None),
    "dag_node_done": ("plan.step-update", "completed"),
    "dag_node_failed": ("plan.step-update", "failed"),
    "subagent_started": ("subagent.started", None),
    "subagent_finished": ("subagent.finished", None),
    "assistant_message": ("message.update", None),
    "loading": ("message.chunk", None),
    "custom": ("log.message", None),
    "verify_result": ("verify.result", None),
}


def to_agui_event(
    agentportcore_event_type: str,
    payload: dict[str, Any],
    *,
    run_id: str | None = None,
    thread_id: str | None = None,
    trace_id: str | None = None,
) -> AGUIEvent:
    """将 AgentPortCore 内部事件转换为 AG-UI 标准事件"""
    agui_type, default_state = _AGUI_EVENT_MAP.get(agentportcore_event_type, ("log.message", None))

    data: dict[str, Any] = {"source_event": agentportcore_event_type}

    if run_id:
        data["taskId"] = run_id
    if thread_id:
        data["threadId"] = thread_id
    if trace_id:
        data["traceId"] = trace_id

    data.update(payload)

    if agui_type == "task.status-update":
        data["task"] = {
            "state": default_state or "working",
            "id": run_id,
        }
        for k in ("source_event",):
            data.pop(k, None)
        for pk in ("run_type",):
            if pk in payload:
                data["task"][pk] = payload[pk]
                data.pop(pk, None)

    elif agui_type == "tool.call-update":
        data["toolCall"] = {
            "name": payload.get("tool_name", "unknown"),
            "state": "invoking" if agentportcore_event_type == "tool_start" else "done",
            "args": payload.get("args", {}),
            "output": payload.get("output"),
        }
        for k in ("source_event", "tool_name", "args", "output"):
            data.pop(k, None)

    elif agui_type == "plan.update":
        data["plan"] = {
            "plan_type": payload.get("plan_type", ""),
            "steps": [{"stepId": n["node_id"], "agentSlug": n["agent_slug"]} for n in payload.get("nodes", [])],
            "waves": payload.get("waves", []),
            "verify": payload.get("verify", False),
        }
        for k in list(payload.keys()):
            data.pop(k, None)
        data.pop("source_event", None)

    elif agui_type == "plan.step-update":
        data["planStep"] = {
            "stepId": payload.get("node_id", ""),
            "state": "completed" if agentportcore_event_type == "dag_node_done" else "failed",
            "outputPreview": payload.get("output_preview", ""),
        }
        for k in list(payload.keys()):
            data.pop(k, None)
        data.pop("source_event", None)

    elif agui_type in ("message.chunk", "message.update"):
        data["message"] = {
            "content": payload.get("content", ""),
            "role": "assistant",
            "final": agui_type == "message.update",
        }
        data.pop("source_event", None)
        data.pop("content", None)

    elif agui_type == "log.message":
        data["log"] = {"level": "info", "message": json.dumps(payload, ensure_ascii=False)[:500]}
        data.pop("source_event", None)

    return AGUIEvent(event_type=agui_type, data=data)


@dataclass
class AGUIEventBus:
    """AG-UI 标准化事件总线包装器"""

    _seq_counter: dict[str, int] = field(default_factory=dict)

    def get_seq(self, run_id: str) -> int:
        return self._seq_counter.get(run_id, 0)

    def next_seq(self, run_id: str) -> int:
        self._seq_counter[run_id] = self._seq_counter.get(run_id, 0) + 1
        return self._seq_counter[run_id]


agui_event_bus = AGUIEventBus()
