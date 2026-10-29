from __future__ import annotations

import asyncio
import contextlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from agentportcore.engine import __version__
from agentportcore.engine.infrastructure.asyncio_utils import safe_create_task

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.a2a_task_repository import A2ATaskRepositoryPort
    from agentportcore.engine.domain.ports.event_bus import EventBusPort
    from agentportcore.engine.domain.ports.logger import LoggerPort
    from agentportcore.engine.domain.ports.run_service import RunServicePort


class A2ATaskStatus(StrEnum):
    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input-required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


A2A_TERMINAL_STATUSES = frozenset(
    {
        A2ATaskStatus.COMPLETED,
        A2ATaskStatus.FAILED,
        A2ATaskStatus.CANCELED,
    }
)


@dataclass
class A2AAgentSkill:
    id: str
    name: str
    description: str
    input_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    output_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    tags: list[str] = field(default_factory=list)


@dataclass
class A2AAgentCard:
    name: str
    description: str
    endpoint: str
    version: str = __version__
    protocol_version: str = "2025-03-26"
    authentication: dict[str, Any] = field(default_factory=dict)
    skills: list[A2AAgentSkill] = field(default_factory=list)
    default_input_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    default_output_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    vendor: dict[str, Any] = field(default_factory=lambda: {"name": "AgentPortCore"})
    supported_plan_levels: list[str] = field(default_factory=lambda: ["direct"])
    can_orchestrate: bool = False
    exposes_as_tool: bool = False
    is_subagent_capable: bool = True
    max_subagent_depth: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "endpoint": self.endpoint,
            "version": self.version,
            "protocolVersion": self.protocol_version,
            "authentication": self.authentication,
            "skills": [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description,
                    "inputModes": s.input_modes,
                    "outputModes": s.output_modes,
                    "tags": s.tags,
                }
                for s in self.skills
            ],
            "defaultInputModes": self.default_input_modes,
            "defaultOutputModes": self.default_output_modes,
            "vendor": self.vendor,
            "supportedPlanLevels": self.supported_plan_levels,
            "canOrchestrate": self.can_orchestrate,
            "exposesAsTool": self.exposes_as_tool,
            "isSubagentCapable": self.is_subagent_capable,
            "maxSubagentDepth": self.max_subagent_depth,
        }


@dataclass
class A2ATask:
    id: str
    status: A2ATaskStatus = A2ATaskStatus.SUBMITTED
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status.value,
            "input": self.input,
            "output": self.output,
            "metadata": self.metadata,
            "history": self.history,
        }


class A2AService:
    def __init__(self) -> None:
        self._agent_cards: dict[str, A2AAgentCard] = {}
        self._tasks: dict[str, A2ATask] = {}
        self._task_handlers: dict[str, Any] = {}
        self._subscribers: dict[str, list[asyncio.Queue[A2ATask]]] = {}
        self._background_tasks: set[asyncio.Task] = set()

        self._run_service: RunServicePort | None = None
        self._event_bus: EventBusPort | None = None
        self._task_repo: A2ATaskRepositoryPort | None = None
        self._logger: LoggerPort | None = None

    def configure(
        self,
        *,
        run_service: RunServicePort | None = None,
        event_bus: EventBusPort | None = None,
        task_repository: A2ATaskRepositoryPort | None = None,
        logger: LoggerPort | None = None,
    ) -> None:
        if run_service is not None:
            self._run_service = run_service
        if event_bus is not None:
            self._event_bus = event_bus
        if task_repository is not None:
            self._task_repo = task_repository
        if logger is not None:
            self._logger = logger

    def register_agent_card(self, card: A2AAgentCard) -> None:
        self._agent_cards[card.name] = card
        self._logger.info(f"A2A agent card registered: {card.name} ({len(card.skills)} skills)")

    def get_agent_card(self, name: str) -> A2AAgentCard | None:
        return self._agent_cards.get(name)

    def list_agent_cards(self) -> list[dict[str, Any]]:
        return [card.to_json() for card in self._agent_cards.values()]

    def register_task_handler(self, agent_name: str, handler: Any) -> None:
        self._task_handlers[agent_name] = handler

    async def _persist_task(
        self,
        task: A2ATask,
        *,
        agent_name: str | None = None,
        run_id: str | None = None,
    ) -> None:
        try:
            await self._task_repo.save(
                task.id,
                task.status.value,
                agent_name=agent_name,
                input_data=task.input,
                output_data=task.output,
                metadata=task.metadata,
                history=task.history,
                run_id=run_id,
            )
        except Exception as exc:
            self._logger.error(f"A2A task persist failed: task={task.id}, error={exc}")

    async def _load_task(self, task_id: str) -> A2ATask | None:
        cached = self._tasks.get(task_id)
        if cached is not None:
            return cached
        try:
            record = await self._task_repo.get(task_id)
            if record is None:
                return None
            task = A2ATask(
                id=record["id"],
                status=A2ATaskStatus(record["status"]),
                input=record.get("input", {}),
                output=record.get("output"),
                metadata=record.get("metadata", {}),
                history=list(record.get("history", [])),
            )
            self._tasks[task_id] = task
            return task
        except Exception as exc:
            self._logger.error(f"A2A task load failed: task={task_id}, error={exc}")
            return None

    async def _recover_unfinished_tasks(self) -> None:
        try:
            terminal_values = list(A2A_TERMINAL_STATUSES)
            unfinished = await self._task_repo.find_unfinished(terminal_values)

            for record in unfinished:
                task = A2ATask(
                    id=record["id"],
                    status=A2ATaskStatus(record["status"]),
                    input=record.get("input", {}),
                    output=record.get("output"),
                    metadata=record.get("metadata", {}),
                    history=list(record.get("history", [])),
                )
                self._tasks[record["id"]] = task
                agent_name = record.get("agent_name") or "ChatbotAgent"
                bg = safe_create_task(
                    self._execute_task_via_eventbus(
                        record["id"], agent_name, record.get("input", {}), record.get("run_id")
                    )
                )
                self._background_tasks.add(bg)
                bg.add_done_callback(self._background_tasks.discard)
                self._logger.info(f"A2A task recovered: {record['id']} (status={record['status']}, agent={agent_name})")

            if unfinished:
                self._logger.warning(f"A2A: recovered {len(unfinished)} unfinished tasks from database")
        except Exception as exc:
            self._logger.error(f"A2A task recovery failed: {exc}")

    async def initialize(self) -> None:
        await self._recover_unfinished_tasks()

    async def handle_jsonrpc(self, request: dict[str, Any]) -> dict[str, Any]:
        method = request.get("method", "")
        req_id = request.get("id")
        params = request.get("params", {})

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "serverInfo": {"name": "AgentPortCore-A2A", "version": __version__, "productVersion": __version__},
                    "capabilities": {
                        "streaming": True,
                        "pushNotifications": True,
                        "stateTransitionHistory": True,
                    },
                },
            }

        if method == "tasks/send":
            return await self._handle_task_send(params, req_id)

        if method == "tasks/get":
            return await self._handle_task_get(params, req_id)

        if method == "tasks/cancel":
            return await self._handle_task_cancel(params, req_id)

        if method == "tasks/artifacts":
            return await self._handle_task_artifacts(params, req_id)

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def _handle_task_send(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        task_id = params.get("id") or str(uuid.uuid4())
        agent_name = params.get("agent", "ChatbotAgent")
        input_data = params.get("input", {})

        existing = await self._load_task(task_id)
        if existing is not None:
            return {"jsonrpc": "2.0", "id": req_id, "result": existing.to_json()}

        task = A2ATask(id=task_id, input=input_data)
        task.status = A2ATaskStatus.WORKING
        task.history.append({"state": task.status.value, "timestamp": _now_iso()})
        self._tasks[task_id] = task

        await self._persist_task(task, agent_name=agent_name)

        bg = safe_create_task(self._execute_task_via_eventbus(task_id, agent_name, input_data, None), name=f'a2a_execute_{task_id}')
        self._background_tasks.add(bg)
        bg.add_done_callback(self._background_tasks.discard)

        return {"jsonrpc": "2.0", "id": req_id, "result": task.to_json()}

    async def _handle_task_get(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        task_id = params.get("id", "")
        task = await self._load_task(task_id)
        if task is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32004, "message": f"Task not found: {task_id}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": task.to_json()}

    async def _handle_task_cancel(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        task_id = params.get("id", "")
        task = await self._load_task(task_id)
        if task:
            task.status = A2ATaskStatus.CANCELED
            task.history.append({"state": task.status.value, "timestamp": _now_iso()})
            await self._persist_task(task)
            await self._notify_subscribers(task_id, task)

            with contextlib.suppress(Exception):
                await self._event_bus.publish(task_id, "a2a_task_canceled", {"task_id": task_id})
        return {"jsonrpc": "2.0", "id": req_id, "result": {"canceled": True}}

    async def _handle_task_artifacts(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        task_id = params.get("id", "")
        task = await self._load_task(task_id)
        artifacts = []
        if task and task.output:
            artifacts.append({"task_id": task_id, "content": task.output})
        return {"jsonrpc": "2.0", "id": req_id, "result": {"artifacts": artifacts}}

    async def _execute_task_via_eventbus(
        self,
        task_id: str,
        agent_name: str,
        input_data: dict[str, Any],
        existing_run_id: str | None = None,
    ) -> None:
        task = self._tasks.get(task_id) or await self._load_task(task_id)
        if task is None:
            return

        run_id: str | None = existing_run_id

        try:
            if run_id is None:
                result = await self._run_service.create_chat_run(
                    uid=input_data.get("uid", "a2a-user"),
                    agent_slug=agent_name,
                    message=input_data.get("message", ""),
                    thread_id=input_data.get("thread_id"),
                )
                run_id = result.run_id
                task.metadata["run_id"] = run_id
                await self._persist_task(task, agent_name=agent_name, run_id=run_id)

            try:
                terminal_events = {"run_completed", "run_failed", "run_cancelled"}
                async for event in self._event_bus.subscribe(run_id):
                    if event.get("event_type") in terminal_events:
                        break
            except Exception:
                await self._fallback_wait_run(run_id)

            run_result = await self._run_service.get_run(run_id)

            if run_result and run_result.get("status") == "completed":
                task.status = A2ATaskStatus.COMPLETED
                task.output = {"run_id": run_id, "status": run_result.get("status")}
            elif run_result:
                task.status = A2ATaskStatus.FAILED
                task.output = {
                    "run_id": run_id,
                    "status": run_result.get("status"),
                    "error": run_result.get("error_message"),
                }
            else:
                task.status = A2ATaskStatus.COMPLETED
                task.output = {"run_id": run_id}

        except asyncio.CancelledError:
            task.status = A2ATaskStatus.CANCELED
            task.history.append({"state": task.status.value, "timestamp": _now_iso()})
            await self._persist_task(task, run_id=run_id)
            await self._notify_subscribers(task_id, task)
            raise
        except Exception as exc:
            self._logger.error(f"A2A task execution failed: task={task_id}, error={exc}")
            task.status = A2ATaskStatus.FAILED
            task.output = {"error": str(exc)[:500]}
        finally:
            task.history.append({"state": task.status.value, "timestamp": _now_iso()})
            await self._persist_task(task, run_id=run_id)
            await self._notify_subscribers(task_id, task)

    async def _fallback_wait_run(self, run_id: str) -> None:
        max_attempts = 14
        for attempt in range(max_attempts):
            backoff = min(2**attempt, 10)
            await asyncio.sleep(backoff)
            run_result = await self._run_service.get_run(run_id)
            if run_result and run_result.get("status") in ("completed", "failed", "cancelled"):
                return

    async def _notify_subscribers(self, task_id: str, task: A2ATask) -> None:
        subs = self._subscribers.get(task_id, [])
        for q in subs:
            with contextlib.suppress(Exception):
                q.put_nowait(task)

    async def subscribe_task(self, task_id: str) -> asyncio.Queue[A2ATask]:
        q: asyncio.Queue[A2ATask] = asyncio.Queue()
        self._subscribers.setdefault(task_id, []).append(q)
        return q

    async def unsubscribe_task(self, task_id: str, queue: asyncio.Queue[A2ATask]) -> None:
        subs = self._subscribers.get(task_id)
        if subs:
            subs = [s for s in subs if s is not queue]
            if subs:
                self._subscribers[task_id] = subs
            else:
                self._subscribers.pop(task_id, None)

    def build_internal_agent_cards(self, base_endpoint: str) -> None:
        from agentportcore.engine.agents.registry import agent_registry

        for info in agent_registry.get_all():
            agent_id = info.get("id", "")
            agent_name = info.get("name", agent_id)
            capabilities = info.get("capabilities", []) or []

            card = A2AAgentCard(
                name=agent_name,
                description=info.get("description", ""),
                endpoint=f"{base_endpoint}/a2a/agent/{agent_id}",
                supported_plan_levels=list(info.get("supported_plan_levels", ["direct"])),
                can_orchestrate=info.get("can_orchestrate", False),
                exposes_as_tool=info.get("exposes_as_tool", False),
                is_subagent_capable=info.get("is_subagent_capable", True),
                max_subagent_depth=int(info.get("max_subagent_depth", 0) or 0),
                skills=[
                    A2AAgentSkill(
                        id=agent_id,
                        name=agent_name,
                        description=info.get("description", ""),
                        tags=list(capabilities),
                    )
                ],
            )
            self.register_agent_card(card)
            self.register_task_handler(agent_id, None)

        self._logger.info(f"A2A: {len(self._agent_cards)} internal agent cards built")


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


a2a_service = A2AService()
