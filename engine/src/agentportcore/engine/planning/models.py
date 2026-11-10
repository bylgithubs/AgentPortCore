from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


class TaskSpec(BaseModel):
    task_id: str = Field(
        pattern=r"^[ta]\d+$",
        description="Task ID: t1/t2/t3... (top-level) or a1/a2... (parallel branch)",
    )
    description: str = Field(min_length=2, max_length=500, description="具体可执行的子任务描述")
    agent_slug: str = Field(description="分配的 agent slug — 必须在 agent_capabilities 表中注册")
    depends_on: list[str] = Field(
        default_factory=list,
        description="依赖的 task_ids, [] = 无依赖可立即并行",
    )
    can_parallel: bool = Field(
        default=True,
        description="是否可与其他无依赖任务并行执行",
    )
    expected_output: str | None = Field(
        default=None,
        description="期望产出说明 (可选, 帮助 Agent 聚焦)",
    )
    tool: str | None = Field(
        default=None,
        description="任务调用的工具名 (可选, 用于风险分级评估)",
    )
    tool_args: dict[str, Any] | None = Field(
        default=None,
        description="工具调用参数摘要 (可选, 用于参数阈值风险检测)",
    )


class TaskPlan(BaseModel):
    tasks: list[TaskSpec] = Field(min_length=1, max_length=20, description="子任务列表")
    synthesis_task_id: str = Field(description="综合/最终任务的 task_id")
    reasoning: str = Field(
        min_length=2,
        max_length=1000,
        description="规划逻辑说明 (<300字), 帮助后续反思和调试",
    )

    @field_validator("tasks")
    @classmethod
    def unique_task_ids(cls, v: list[TaskSpec]) -> list[TaskSpec]:
        ids = [t.task_id for t in v]
        if len(ids) != len(set(ids)):
            dups = [x for x in ids if ids.count(x) > 1]
            raise ValueError(f"Duplicate task_ids: {set(dups)}")
        return v

    @model_validator(mode="after")
    def depends_on_refs_exist(self) -> "TaskPlan":
        all_ids = {t.task_id for t in self.tasks}
        for t in self.tasks:
            missing = set(t.depends_on) - all_ids
            if missing:
                raise ValueError(f"Task {t.task_id} depends on unknown: {missing}")
        return self

    @model_validator(mode="after")
    def no_cyclic_dependency(self) -> "TaskPlan":
        all_ids = {t.task_id for t in self.tasks}
        indeg = {t.task_id: len(t.depends_on) for t in self.tasks}
        graph: dict[str, list[str]] = {tid: [] for tid in all_ids}
        for t in self.tasks:
            for dep in t.depends_on:
                graph[dep].append(t.task_id)
        queue = [tid for tid, d in indeg.items() if d == 0]
        visited = 0
        while queue:
            node = queue.pop(0)
            visited += 1
            for nb in graph[node]:
                indeg[nb] -= 1
                if indeg[nb] == 0:
                    queue.append(nb)
        if visited != len(all_ids):
            raise ValueError("TaskPlan contains cyclic dependency")
        return self

    @model_validator(mode="after")
    def synthesis_valid(self) -> "TaskPlan":
        all_ids = {t.task_id for t in self.tasks}
        if self.synthesis_task_id not in all_ids:
            raise ValueError(f"synthesis_task_id '{self.synthesis_task_id}' not found in tasks")
        for t in self.tasks:
            if self.synthesis_task_id in t.depends_on:
                raise ValueError(f"Task {t.task_id} depends on synthesis_task_id — invalid")
        return self

    @model_validator(mode="after")
    def agent_slugs_not_empty(self) -> "TaskPlan":
        for t in self.tasks:
            if not t.agent_slug or not t.agent_slug.strip():
                raise ValueError(f"Task {t.task_id} has empty agent_slug")
        return self

    def topo_order(self) -> list[str]:
        all_ids = {t.task_id for t in self.tasks}
        indeg = {t.task_id: len(t.depends_on) for t in self.tasks}
        graph: dict[str, list[str]] = {t.task_id: [] for t in self.tasks}
        for t in self.tasks:
            for dep in t.depends_on:
                graph[dep].append(t.task_id)
        queue = [tid for tid, d in indeg.items() if d == 0]
        result: list[str] = []
        while queue:
            node = queue.pop(0)
            result.append(node)
            for nb in graph[node]:
                indeg[nb] -= 1
                if indeg[nb] == 0:
                    queue.append(nb)
        return result

    def executable_tasks(self, done: set[str]) -> list[TaskSpec]:
        return [
            t for t in self.tasks
            if t.task_id not in done
            and all(dep in done for dep in t.depends_on)
        ]

    def get_task(self, task_id: str) -> TaskSpec | None:
        for t in self.tasks:
            if t.task_id == task_id:
                return t
        return None