from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class SystemUnderTest(Protocol):
    """被测系统（SUT）适配器契约。

    评测内核只能通过本契约驱动 Agent 真实执行，从架构上杜绝用预置文本充当结果。
    engine / 产品侧实现本协议，将一次 query 转换为平台真实 run 并返回结构化输出。

    实现要求：
    - ``run`` 必须真实触发 Agent 执行（不可返回硬编码文本）；
    - 返回 dict 至少包含 ``output``（最终回答）、``run_id``、``trace``（可选，编排决策链）；
    - 会话型用例（多轮记忆评测）通过 ``session_id`` 关联同一对话上下文。
    """

    async def run(self, query: str, *, session_id: str | None = None, **kwargs: Any) -> dict[str, Any]: ...