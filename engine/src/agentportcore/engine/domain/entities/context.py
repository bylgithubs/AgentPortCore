from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any


def configurable(default: Any = None, *, default_factory: Any = None, **meta: Any) -> Any:
    """声明式可配置字段 — 融合 AAP metadata + PortCore 值对象风格.

    在 BaseContext 子类中使用::

        @dataclass
        class MyContext(BaseContext):
            temperature: float = configurable(default=0.7, kind="model", role="user")
            focus_areas: list[str] = configurable(default_factory=list, kind="policy", role="user")
    """
    metadata: dict[str, Any] = {"configurable": True, "role": "user", **meta}
    if default_factory is not None:
        return field(default_factory=default_factory, metadata=metadata)
    return field(default=default, metadata=metadata)


@dataclass
class BaseContext:
    """骨架的配置 Schema — 与 AgentManifest.context_schema_slug 关联.

    核心设计：
    1. configurable() → 标记哪些字段可被用户/实例层覆盖
    2. metadata 中 role → 支持按 ACL 过滤（admin-only 对普通用户隐藏）
    3. merge_overrides() → 实例层 config_json 合并覆盖骨架默认值
    4. filter_by_role() → 按角色过滤敏感字段
    5. configurable_items() → UI 驱动配置表单（来自 AAP 核心设计）
    """

    system_prompt: str = configurable(
        default="你是一个 AI 助手", kind="prompt", role="user"
    )
    temperature: float = configurable(default=0.7, kind="model", role="user")
    max_tokens: int = configurable(default=4096, kind="model", role="admin")
    tools: list[str] | None = configurable(
        default=None, kind="tools", role="user",
        description="选填。未指定则自动加载当前用户可用的全部工具",
    )
    knowledges: list[str] | None = configurable(
        default=None, kind="knowledges", role="user"
    )
    sandbox_workdir: str | None = configurable(
        default=None, kind="runtime", role="admin"
    )
    tool_approval_mode: str = configurable(
        default="default", kind="policy", role="admin",
        choices=["default", "always_trust", "always_confirm"],
    )

    @classmethod
    def configurable_items(cls) -> list[dict[str, Any]]:
        """→ UI 驱动配置表单."""
        items: list[dict[str, Any]] = []
        for f in fields(cls):
            if f.metadata.get("configurable"):
                items.append({
                    "key": f.name,
                    "type": type(f.default).__name__,
                    "default": f.default,
                    "role": f.metadata.get("role", "user"),
                    "kind": f.metadata.get("kind", "runtime"),
                    "description": f.metadata.get("description", ""),
                    "choices": f.metadata.get("choices"),
                })
        return items

    def filter_by_role(self, user_role: str) -> BaseContext:
        """→ 按角色过滤敏感字段值，admin-only 字段对普通用户隐藏为 None."""
        if user_role == "admin":
            return self
        data: dict[str, Any] = {}
        for f in fields(self):
            role = f.metadata.get("role", "user")
            data[f.name] = getattr(self, f.name) if role != "admin" else None
        return self.__class__(**data)

    def merge_overrides(self, overrides: dict[str, Any]) -> BaseContext:
        """实例层 config_json → 合并覆盖骨架默认值."""
        if not overrides:
            return self
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        for key, value in overrides.items():
            if key in data:
                data[key] = value
        return self.__class__(**data)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if is_dataclass(val):
                val = {fn.name: getattr(val, fn.name) for fn in fields(val)}
            result[f.name] = val
        return result
