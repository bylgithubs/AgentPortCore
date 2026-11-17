from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RunInputPayload(BaseModel):
    """Run 的结构化输入负载，替代原来松散的 dict[str, Any].

    字段说明：
    - message: 用户文本消息（纯文本，已从多模态内容块中提取）
    - agent_context: 传递给 Agent 的上下文（plan_type、query 等）
    - content_blocks: 多模态内容块（图片、音频、视频等）
    - multimodal_summary: 多模态内容的摘要（供 LLM 快速理解非文本内容）
    """

    model_config = ConfigDict(extra="allow")

    message: str = ""
    agent_context: dict[str, Any] = Field(default_factory=dict)
    content_blocks: list[dict[str, Any]] = Field(default_factory=list)
    multimodal_summary: str = ""

    @property
    def query(self) -> str:
        """从 agent_context 或 message 中提取用户查询。"""
        return str(self.agent_context.get("query", "") or self.message)

    @property
    def plan_type(self) -> str | None:
        return self.agent_context.get("plan_type")

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "RunInputPayload":
        """从 dict 安全构造，缺失字段使用默认值。"""
        if not data:
            return cls()
        if isinstance(data, cls):
            return data
        return cls.model_validate(data)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=False)