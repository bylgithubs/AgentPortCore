from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any


def _json_safe(val: Any) -> Any:
    """递归转换为 JSON 可安全序列化的基础类型.

    处理: datetime→ISO字符串, Enum→value, Path→str, dataclass→dict, set→list
    其余类型原样返回 (默认 JSON encoder 会抛 TypeError 由调用方兜底).
    """
    if val is None or isinstance(val, (str, int, float, bool)):
        return val
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, Path):
        return str(val)
    if isinstance(val, Enum):
        return val.value
    if is_dataclass(val):
        return {fn.name: _json_safe(getattr(val, fn.name)) for fn in fields(val)}
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in val]
    return val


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


def runtime_only(default: Any = None, *, default_factory: Any = None, **meta: Any) -> Any:
    """运行时内部字段 — 不参与 configurable_items() 输出, 不接受用户配置覆盖.

    用于 run_id、subagent_depth、uid 等运行时注入字段.
    """
    metadata: dict[str, Any] = {"configurable": False, "runtime_only": True, **meta}
    if default_factory is not None:
        return field(default_factory=default_factory, metadata=metadata)
    return field(default=default, metadata=metadata)


@dataclass
class BaseContext:
    """骨架的配置 Schema — 与 AgentManifest.context_schema_slug 关联.

    核心设计：
    1. configurable() → 标记哪些字段可被用户/实例层覆盖
    2. runtime_only() → 标记运行时内部字段, 不进入配置 UI
    3. metadata 中 role → 支持按 ACL 过滤（admin-only 对普通用户隐藏）
    4. merge_overrides() → 实例层 config_json 合并覆盖骨架默认值
    5. filter_by_role() → 按角色过滤敏感字段
    6. configurable_items() → UI 驱动配置表单（来自 AAP 核心设计）
    7. to_dict() / from_dict() → 序列化（给 GraphRegistry.compute_key + prepare_runtime_context）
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

    uid: str | None = runtime_only(default=None, description="当前运行的用户标识")
    run_id: str | None = runtime_only(default=None, description="Run ID")
    conversation_thread_id: str | None = runtime_only(default=None, description="对话线程 ID")
    subagent_depth: int = runtime_only(default=0, description="当前子智能体递归深度")
    is_subagent: bool = runtime_only(default=False, description="是否以 SubAgent 模式运行")
    skip_default_domain_tools: bool = runtime_only(default=False)
    disable_default_tools: bool = runtime_only(default=False)
    disabled_tools: list[str] = runtime_only(default_factory=list)
    model: str = configurable(
        default="deepseek-v4.1-flash", kind="model", role="admin",
        description="底层模型标识",
    )

    @classmethod
    def configurable_items(cls) -> list[dict[str, Any]]:
        """→ UI 驱动配置表单。只返回 configurable=True 的字段，排除 runtime_only."""
        items: list[dict[str, Any]] = []
        for f in fields(cls):
            if f.metadata.get("configurable") is not True:
                continue
            items.append({
                "key": f.name,
                "type": type(f.default).__name__ if f.default is not None else "field",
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
        """实例层 config_json → 合并覆盖骨架默认值。只覆盖 configurable 字段，runtime_only 保持不变."""
        if not overrides:
            return self
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        configurable_keys = {
            f.name for f in fields(self)
            if f.metadata.get("configurable") is True
        }
        for key, value in overrides.items():
            if key in configurable_keys:
                data[key] = value
        return self.__class__(**data)

    def merge_runtime(self, runtime_overrides: dict[str, Any]) -> BaseContext:
        """运行时字段注入 — 只覆盖 runtime_only 或已知字段, 用于 uid/run_id/subagent_depth 等."""
        if not runtime_overrides:
            return self
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        all_keys = {f.name for f in fields(self)}
        for key, value in runtime_overrides.items():
            if key in all_keys:
                data[key] = value
        return self.__class__(**data)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if val is None and "list" in str(f.type):
                val = []
            result[f.name] = _json_safe(val)
        return result

    def to_runtime_dict(self) -> dict[str, Any]:
        """给 prepare_runtime_context / graph_registry 用的 dict, 包含所有字段."""
        return self.to_dict()


@dataclass
class ChatbotContext(BaseContext):
    """ChatbotAgent 专属配置 Schema.

    在 BaseContext 基础上增加 deep_research 编排器常用字段.
    """

    subagents: list[str] = configurable(
        default=None, kind="subagents", role="user",
        description="可引用的子智能体 slug 列表（deep_research 等编排骨架使用）",
    )
    default_tools_enabled: bool = configurable(
        default=True, kind="tools", role="user",
        description="是否启用骨架自带的默认工具（沙箱/知识库/多模态/web_search 等）",
    )
    prompt_scene: str = runtime_only(default="chat", description="prompt 模板场景")


@dataclass
class SubAgentContext(BaseContext):
    """SubAgent 专属配置 Schema.

    SubAgent 的 runtime_only 默认值:
      - temperature: 0.3（更确定的输出）
      - skip_default_domain_tools: True（裁剪骨架默认工具, 避免工具堆积）
      - default_tools: 空（避免工具堆积）
    """

    temperature: float = configurable(
        default=0.3, kind="model", role="user",
        description="SubAgent 建议低温度（更确定性）",
    )
    subagent_depth: int = runtime_only(default=0)
    skip_default_domain_tools: bool = runtime_only(default=True)
    disable_default_tools: bool = runtime_only(default=True)
    prompt_scene: str = runtime_only(default="subagent")


class _InMemoryContextRegistry:
    """BaseContext 子类的内存注册中心 — 实现 ContextRegistryPort.

    热插拔 API:
      - register(slug, cls):    运行时注册新 Schema
      - unregister(slug):       卸载
      - clear():                清空所有注册
      - auto_discover():        扫描 BaseContext.__subclasses__() 自动注册未注册的子类
      - reload():               先 clear 再 bootstrap + auto_discover
    """

    def __init__(self) -> None:
        self._slugs: dict[str, type[BaseContext]] = {}
        self._cls_to_slug: dict[type[BaseContext], str] = {}

    def register(self, slug: str, context_cls: type[BaseContext]) -> None:
        self._slugs[slug] = context_cls
        self._cls_to_slug[context_cls] = slug

    def unregister(self, slug: str) -> type[BaseContext] | None:
        cls = self._slugs.pop(slug, None)
        if cls is not None:
            self._cls_to_slug.pop(cls, None)
        return cls

    def clear(self) -> None:
        self._slugs.clear()
        self._cls_to_slug.clear()

    def get(self, slug: str) -> type[BaseContext] | None:
        return self._slugs.get(slug)

    def list_all(self) -> dict[str, type[BaseContext]]:
        return dict(self._slugs)

    def slug_for(self, context_cls: type[BaseContext]) -> str | None:
        return self._cls_to_slug.get(context_cls)

    def auto_discover(self) -> list[str]:
        """扫描 BaseContext 的所有已导入子类, 自动注册未注册的.

        典型场景: 插件系统动态 import 了新的 Context 子类后调一次 auto_discover.
        返回新注册的 slug 列表.
        """
        registered_slugs = set(self._slugs.keys())
        new_slugs: list[str] = []
        stack: list[type[BaseContext]] = list(BaseContext.__subclasses__())
        visited: set[type[BaseContext]] = set()
        while stack:
            cls = stack.pop()
            if cls in visited:
                continue
            visited.add(cls)
            stack.extend(cls.__subclasses__())
            slug = cls.__name__
            if slug not in registered_slugs:
                self.register(slug, cls)
                new_slugs.append(slug)
        return new_slugs

    def reload(self) -> list[str]:
        """清空后重新 bootstrap + auto_discover, 返回当前全部 slug 列表."""
        self.clear()
        bootstrap_context_registry()
        self.auto_discover()
        return list(self._slugs.keys())


context_registry = _InMemoryContextRegistry()


def bootstrap_context_registry() -> None:
    """启动时注册所有内置 Context Schema.

    子类 Schema 继承链:
      BaseContext → ChatbotContext  (ChatbotAgent 默认)
      BaseContext → SubAgentContext (SubAgent 默认)
    """
    context_registry.register("BaseContext", BaseContext)
    context_registry.register("ChatbotContext", ChatbotContext)
    context_registry.register("SubAgentContext", SubAgentContext)


bootstrap_context_registry()