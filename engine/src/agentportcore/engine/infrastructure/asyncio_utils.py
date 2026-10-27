from __future__ import annotations

import asyncio
import inspect
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


def safe_create_task[T](
    coro: Awaitable[T],
    *,
    name: str | None = None,
    loop: asyncio.AbstractEventLoop | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> asyncio.Task[T] | None:
    """Create a fire-and-forget task with unified exception handling.

    Replaces bare ``asyncio.create_task(coro)`` in production code to ensure
    exceptions are never silently lost. Without a ``done_callback``, any task
    that raises becomes a "Task exception was never retrieved" warning in
    Python 3.12+.

    Args:
        coro: The coroutine to schedule.
        name: Optional task name (appears in debug output).
        loop: Optional event loop (uses running loop if None).
        log_fn: Optional logger for exception reporting (defaults to loguru logger.error).

    Returns:
        The created Task (also tracked internally by event loop), or None if
        no running event loop is available (sync callers gracefully skip).
    """
    try:
        target_loop = loop or asyncio.get_running_loop()
    except RuntimeError:
        try:
            coro.close()
        except Exception:
            pass
        return None
    task = target_loop.create_task(coro, name=name)

    def _on_done(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            msg = f"fire-and-forget task failed: name={t.get_name()} error={exc}"
            if log_fn is not None:
                log_fn(msg)
            else:
                logger.error(msg, exc_info=(type(exc), exc, exc.__traceback__))

    task.add_done_callback(_on_done)
    return task


def is_async_callable(fn: Callable) -> bool:
    """Safe async-callable check, replacing deprecated asyncio.iscoroutinefunction.

    Handles plain coroutine functions and class instances with ``__call__``
    methods, including ``AsyncCallable`` and async-method descriptors.

    Uses ``inspect.iscoroutinefunction`` which is the canonical check in
    Python 3.12+ and has no deprecation timeline.
    """
    return inspect.iscoroutinefunction(fn) or (callable(fn) and inspect.iscoroutinefunction(fn.__call__))
