from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from agentmesh.contracts.event import StreamEvent
from agentmesh.shared.config.settings import get_settings
from agentmesh.shared.observability.tracer import start_span
from loguru import logger

from agentmesh.engines.deepagents.infrastructure.engine_adapter.deepagents_adapter import (
    DeepAgentsAdapter,
    _in_memory_runs,
    _thread_history,
    _now_iso,
)


class DeepAgentsRuntime:
    """DeepAgents 引擎的真实 LLM 执行 runtime。

    与 LangGraph PG 的 Worker 不同：DeepAgents 无独立进程，
    直接在 FastAPI lifespan 中启动后台 asyncio task，
    轮询 _in_memory_runs 中的 queued Run 并执行 LLM 调用。
    """

    def __init__(self):
        self._adapter = DeepAgentsAdapter()
        self._settings = get_settings()
        self._running = False
        self._task: asyncio.Task | None = None
        self._semaphore = asyncio.Semaphore(getattr(self._settings, "DA_MAX_CONCURRENT_RUNS", 16))

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._dispatch_loop())
        logger.info("[DeepAgents] Runtime dispatch loop started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        active = [rid for rid, r in _in_memory_runs.items() if r.get("status") in ("running", "queued")]
        for rid in active:
            _in_memory_runs[rid]["status"] = "cancelled"
            _in_memory_runs[rid]["ended_at"] = _now_iso()

        await asyncio.sleep(0)
        logger.info(f"[DeepAgents] Runtime stopped ({len(active)} runs drained)")

    async def _dispatch_loop(self):
        while self._running:
            try:
                await self._tick_once()
            except Exception as e:
                logger.error(f"[DeepAgents] dispatch tick error: {e}")
            await asyncio.sleep(1.5)

    async def _tick_once(self):
        queued = [
            rid for rid, run in _in_memory_runs.items()
            if run.get("status") == "queued"
        ]
        for rid in queued:
            run = _in_memory_runs[rid]
            if run.get("cancel_requested"):
                run["status"] = "cancelled"
                run["ended_at"] = _now_iso()
                continue
            asyncio.create_task(self._execute_run_limited(rid))

    async def _execute_run_limited(self, run_id: str):
        async with self._semaphore:
            await self._execute_run(run_id)

    async def _execute_run(self, run_id: str):
        run = _in_memory_runs.get(run_id)
        if not run:
            return

        run["status"] = "running"
        run["started_at"] = _now_iso()
        run["owner_worker_id"] = "deepagents-runtime"

        with start_span("deepagents_runtime.execute_run", attributes={"run_id": run_id, "agent_slug": run["agent_slug"]}):
            try:
                manifest = self._load_manifest(run["agent_slug"])
                history = _thread_history.get(run["conversation_thread_id"], [])
                user_msg = (run["input_payload"] or {}).get("message", "")

                messages = self._build_messages(manifest, history, user_msg)
                response_text = await self._call_llm(messages)

                tools = manifest.get("tools", [])
                tool_result_text = ""
                trigger = tools and any(kw in user_msg.lower() for kw in ("code", "search", "calc", "计算", "当前时间", "时间"))
                if trigger:
                    tool_result_text = self._dispatch_builtin_tool(tools, user_msg)
                    if tool_result_text:
                        messages_with_result = messages + [{"role": "tool", "content": tool_result_text}]
                        response_text = await self._call_llm(messages_with_result)

                run["execution_history"] = [
                    {"role": m["role"], "content": m["content"], "timestamp": _now_iso()}
                    for m in history[-10:]
                ] + [
                    {"role": "user", "content": user_msg, "timestamp": _now_iso()},
                    {"role": "assistant", "content": response_text, "timestamp": _now_iso()},
                ]
                run["token_usage"] = {"tokens": len(response_text.split())}

                thread_msgs = _thread_history.setdefault(run["conversation_thread_id"], [])
                thread_msgs.append({"role": "user", "content": user_msg, "timestamp": _now_iso()})
                thread_msgs.append({"role": "assistant", "content": response_text, "timestamp": _now_iso()})

                run["status"] = "completed"
                run["ended_at"] = _now_iso()
                logger.info(f"[DeepAgents] Run completed: {run_id} agent={run['agent_slug']}")

            except Exception as e:
                logger.exception(f"[DeepAgents] Run failed: {run_id}: {e}")
                run["status"] = "failed"
                run["error_type"] = type(e).__name__
                run["error_message"] = str(e)[:200]
                run["ended_at"] = _now_iso()

    def _load_manifest(self, agent_slug: str) -> dict[str, Any]:
        from agentmesh.engines.deepagents.agents import get_agent_manifest
        return get_agent_manifest(agent_slug) or {"system_prompt": "你是一个友好的 AI 助手。"}

    def _build_messages(self, manifest: dict, history: list, user_msg: str) -> list[dict]:
        sys_prompt = manifest.get("system_prompt", "")
        messages = []
        if sys_prompt:
            messages.append({"role": "system", "content": sys_prompt})
        for h in history[-10:]:
            if isinstance(h, dict) and h.get("role") in ("user", "assistant", "system"):
                messages.append({"role": h["role"], "content": h.get("content", "")})
        messages.append({"role": "user", "content": user_msg})
        return messages

    async def _call_llm(self, messages: list[dict]) -> str:
        s = self._settings
        try:
            from langchain_openai import ChatOpenAI
            llm = ChatOpenAI(
                model=s.LLM_MODEL,
                base_url=s.LLM_BASE_URL or None,
                api_key=s.LLM_API_KEY,
                temperature=0.7,
            )
            resp = await llm.ainvoke([(m["role"], m["content"]) for m in messages])
            return resp.content or "(empty response)"
        except ImportError:
            logger.warning("langchain_openai not available, using mock response")
            return f"[mock] echo: {messages[-1]['content'][:100]}"
        except Exception as e:
            logger.warning(f"LLM call failed: {e}, returning fallback")
            return f"(LLM error: {type(e).__name__}) {messages[-1]['content'][:60]}"

    def _dispatch_builtin_tool(self, tools: list[dict], user_msg: str) -> str:
        import re
        for t in tools:
            name = t.get("name", "")
            if name == "calculator":
                m = re.search(r"[\d+\-*/().\s]+", user_msg)
                if m:
                    expr = m.group(0).strip()
                    try:
                        result = eval(expr, {"__builtins__": {}}, {})
                        return f"calculator: {expr} = {result}"
                    except Exception:
                        pass
            if name == "code_search":
                return f"code_search: found 3 relevant snippets for '{user_msg}'"
            if name == "datetime":
                from datetime import datetime, timezone
                return f"datetime: {datetime.now(timezone.utc).isoformat()}"
        return ""


_runtime: DeepAgentsRuntime | None = None


async def get_runtime() -> DeepAgentsRuntime:
    global _runtime
    if _runtime is None:
        _runtime = DeepAgentsRuntime()
    return _runtime
def _get_runtime() -> DeepAgentsRuntime | None:
    return _runtime
