from __future__ import annotations

from contextlib import asynccontextmanager


class StepTracer:
    """Run 级别 step 追踪管理器。"""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.steps: list[dict] = []
        self._current_step: dict | None = None

    @asynccontextmanager
    async def trace_step(self, step_type: str, tool_name: str | None = None):
        step = {
            "step_type": step_type,
            "tool_name": tool_name,
            "started_at": None,
            "ended_at": None,
            "error": None,
        }
        import time

        step["started_at"] = time.time()
        self._current_step = step
        self.steps.append(step)
        try:
            yield step
        except Exception as e:
            step["error"] = str(e)
            raise
        finally:
            step["ended_at"] = time.time()
            self._current_step = None
