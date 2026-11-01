"""Phase 26: Linux Foundation A2A 1.0 Standard Task API 端点.

Protocol reference: https://github.com/a2a-protocol/a2a-spec
Routers:
  GET    /v1/tasks            List tasks (paginated, filtered)
  POST   /v1/tasks            Create / submit new task
  GET    /v1/tasks/{id}       Get task detail + status
  POST   /v1/tasks/{id}/cancel  Cancel running task
  POST   /v1/tasks/{id}/resubmit  Resubmit failed task

Phase 32: 若 enable_a2a_protocol_v1=False, 所有端点返回 503 Not Enabled.
"""
from __future__ import annotations

import uuid as _uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

router = APIRouter(prefix="/v1", tags=["a2a-tasks"])


def _check_a2a_enabled() -> None:
    """Phase 32: 检查 enable_a2a_protocol_v1 开关."""
    try:
        from agentportcore.engine.config.settings import get_settings
        s = get_settings()
        if not getattr(s, "enable_a2a_protocol_v1", False):
            raise HTTPException(status_code=503, detail="A2A protocol v1 not enabled (enable_a2a_protocol_v1=False)")
    except HTTPException:
        raise
    except Exception:
        pass


# ── Pydantic Schemas (A2A 1.0 标准对齐) ──────────────────

class TaskSubmitRequest(BaseModel):
    """A2A TaskSubmitRequest —— submit 时携带."""
    description: str = Field(..., description="Task description / query")
    agent_slug: str | None = Field(default=None, description="Target agent (optional)")
    max_iterations: int = Field(default=8, ge=1, le=32)
    metadata: dict[str, Any] = Field(default_factory=dict)
    auto_delegate: bool = Field(default=True, description="Phase 26 Federation auto_delegate 策略")


class TaskResponse(BaseModel):
    """A2A Task —— 返回的任务对象."""
    id: str
    description: str
    status: Literal["submitted", "working", "input-required", "completed", "failed", "canceled", "expired"]
    agent_slug: str | None = None
    progress_percent: int = Field(default=0, ge=0, le=100)
    created_at: str
    updated_at: str
    result: dict[str, Any] | None = None
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskListResponse(BaseModel):
    """A2A TaskList —— 分页列表."""
    items: list[TaskResponse] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


# ── 内存状态 (生产环境替换为 asyncpg) ───────────────────

_task_store: dict[str, TaskResponse] = {}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _response_to_dict(r: TaskResponse) -> dict[str, Any]:
    return r.model_dump()


# ── Endpoints ────────────────────────────────────────────

@router.get("/tasks", response_model=TaskListResponse)
async def list_tasks(
    status: str | None = Query(default=None, description="Filter by status"),
    agent_slug: str | None = Query(default=None, description="Filter by agent"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> TaskListResponse:
    """A2A 1.0: ListTasks —— 分页列出当前账户下所有 Task."""
    _check_a2a_enabled()
    items = list(_task_store.values())
    if status:
        items = [t for t in items if t.status == status]
    if agent_slug:
        items = [t for t in items if t.agent_slug == agent_slug]
    total = len(items)
    start = (page - 1) * page_size
    return TaskListResponse(items=items[start:start + page_size], total=total, page=page, page_size=page_size)


@router.post("/tasks", response_model=TaskResponse)
async def create_task(req: TaskSubmitRequest) -> TaskResponse:
    """A2A 1.0: TaskSubmit —— 提交新 Task, Phase 26 Federation auto_delegate 路由."""
    _check_a2a_enabled()

    task_id = f"task_{_uuid.uuid4().hex[:16]}"
    now = _now_iso()
    task = TaskResponse(
        id=task_id,
        description=req.description,
        status="submitted",
        agent_slug=req.agent_slug,
        progress_percent=0,
        created_at=now,
        updated_at=now,
        metadata={"max_iterations": req.max_iterations, "auto_delegate": req.auto_delegate, **req.metadata},
    )
    _task_store[task_id] = task

    # Phase 26: 尝试 FederationPlanDispatcherV2 路由 (若启用)
    try:
        from agentportcore.engine.domain.dynamic.services.federation_plan_dispatcher import FederationPlanDispatcherV2
        dispatcher = FederationPlanDispatcherV2()
        dispatch_result = await dispatcher.dispatch_task(
            task_id=task_id,
            description=req.description,
            agent_slug=req.agent_slug,
            auto_delegate=req.auto_delegate,
        )
        task.status = "working"
        task.agent_slug = dispatch_result.get("dispatched_agent", task.agent_slug)
        task.updated_at = _now_iso()
        _task_store[task_id] = task
    except Exception as exc:
        task.status = "working"
        task.updated_at = _now_iso()
        _task_store[task_id] = task
        from loguru import logger
        logger.debug("Phase 26 A2A Task Federation dispatch skipped: %s", exc)

    return task


@router.get("/tasks/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str) -> TaskResponse:
    """A2A 1.0: TaskGet —— 获取 Task 详情."""
    _check_a2a_enabled()
    task = _task_store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return task


@router.post("/tasks/{task_id}/cancel", response_model=TaskResponse)
async def cancel_task(task_id: str) -> TaskResponse:
    """A2A 1.0: TaskCancel —— 取消运行中的 Task."""
    _check_a2a_enabled()
    task = _task_store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    if task.status not in ("submitted", "working"):
        raise HTTPException(status_code=400, detail=f"Cannot cancel task in state={task.status}")
    task.status = "canceled"
    task.updated_at = _now_iso()
    _task_store[task_id] = task
    return task


@router.post("/tasks/{task_id}/resubmit", response_model=TaskResponse)
async def resubmit_task(task_id: str) -> TaskResponse:
    """A2A 1.0: TaskResubmit —— 重新提交失败的 Task."""
    _check_a2a_enabled()
    task = _task_store.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    if task.status not in ("failed", "canceled", "expired"):
        raise HTTPException(status_code=400, detail=f"Cannot resubmit task in state={task.status}")
    task.status = "submitted"
    task.progress_percent = 0
    task.error = None
    task.updated_at = _now_iso()
    _task_store[task_id] = task
    return task
