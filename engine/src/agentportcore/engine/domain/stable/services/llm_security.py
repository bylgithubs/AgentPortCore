from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.ports.logger import LoggerPort
from agentportcore.engine.domain.value_objects.tool_security_gateway import ToolSecurityGateway

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports.llm_gateway import LLMGatewayPort


class _NullLogger(LoggerPort):
    def debug(self, msg: str, *args, **kwargs) -> None:
        pass

    def info(self, msg: str, *args, **kwargs) -> None:
        pass

    def warning(self, msg: str, *args, **kwargs) -> None:
        pass

    def error(self, msg: str, *args, **kwargs) -> None:
        pass

    def exception(self, msg: str, *args, **kwargs) -> None:
        pass


_logger: LoggerPort = _NullLogger()


def set_logger(logger: LoggerPort) -> None:
    global _logger
    _logger = logger


async def llm_enhanced_sideeffect_check(
    tool_name: str,
    tool_args: dict[str, Any],
    keyword_decision: str,
    llm_gateway: LLMGatewayPort | None = None,
) -> str:
    """Phase 3.3 — 当关键词检测到疑似副作用时，用 LLM 做语义级确认。

    通过 LLMGatewayPort 注入 LLM 实现，domain 层零技术依赖。
    未注入时降级为 keyword_decision。
    返回: ALLOW | DENY | REQUIRE_APPROVAL
    """
    if keyword_decision != ToolSecurityGateway.REQUIRE_APPROVAL:
        return keyword_decision

    if llm_gateway is None:
        _logger.debug("LLM security check: no gateway injected, keeping keyword decision")
        return keyword_decision

    try:
        prompt = f"""你是一个 Agent 工具安全检查员。请判断以下工具调用是否具有真实的副作用风险（如删除数据、执行破坏性命令、发送外部请求等）。

工具名: {tool_name}
工具参数: {tool_args}

如果有真实风险，输出: RISK
如果关键词是误报（如 "delete" 在查询字符串中），输出: SAFE

只输出 RISK 或 SAFE。"""

        content = (await llm_gateway.invoke_text(prompt, temperature=0.0)).strip().upper()

        if "SAFE" in content:
            _logger.info(f"LLM security check: {tool_name} → SAFE (keyword was false positive)")
            return ToolSecurityGateway.ALLOW
        _logger.warning(f"LLM security check: {tool_name} → RISK (confirmed)")
        return ToolSecurityGateway.REQUIRE_APPROVAL

    except Exception as exc:
        _logger.warning(f"LLM security check failed: {exc}, defaulting to keyword decision")
        return keyword_decision
