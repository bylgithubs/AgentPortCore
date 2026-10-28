from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agentportcore.engine.domain.null_logger import NullLogger
from agentportcore.engine.domain.value_objects.agent_capability import ComplexityLevel

if TYPE_CHECKING:
    from agentportcore.engine.domain.ports import LLMGatewayPort, SandboxPort
    from agentportcore.engine.domain.ports.logger import LoggerPort


@dataclass
class Verdict:
    passed: bool
    quality_score: float
    dimensions: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    sandbox_output: str | None = None
    mode_used: str = "skipped"


JUDGE_PROMPT_TEMPLATE = """你是一个严格的验收评审员。请从以下三个维度对 Agent 执行结果进行打分（每项 0-1.0）：

1. completeness: 任务完成度 — 是否完整覆盖了用户请求的所有方面
2. correctness: 正确性 — 内容是否准确、逻辑是否自洽、代码是否可运行
3. actionability: 可执行性 — 输出是否直接可用、无需额外解释

用户原始请求：
{query}

Agent 执行结果（可能是多Agent合并输出）：
{result}

请以严格的 JSON 格式返回评分：
{{
    "completeness": <0.0-1.0>,
    "correctness": <0.0-1.0>,
    "actionability": <0.0-1.0>,
    "notes": ["具体问题1", "具体问题2"],
    "code_blocks": ["如有代码块，列出需要执行验证的代码片段"]
}}"""


CODE_BLOCK_PATTERNS = [
    ("```python", "```"),
    ("```bash", "```"),
    ("```shell", "```"),
    ("```javascript", "```"),
]


def _extract_code_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    for start, end in CODE_BLOCK_PATTERNS:
        idx = 0
        while True:
            start_pos = text.find(start, idx)
            if start_pos == -1:
                break
            content_start = text.find("\n", start_pos) + 1
            end_pos = text.find(end, content_start)
            if end_pos == -1:
                break
            blocks.append(text[content_start:end_pos].strip())
            idx = end_pos + len(end)
    return blocks


class RunVerifier:
    """Run 验收层（方案12 验收兜底机制的完整实现）

    三种验收深度：
    - L1/L2: 跳过（复杂度低，收益 < 成本）
    - L3:   LLM-as-Judge 三维度打分（completeness/correctness/actionability）
    - L4:   LLM Judge + Sandbox 代码块执行验证

    依赖注入：通过 set_llm_gateway / set_sandbox 注入 Port 实现。
    未注入时，LLM Judge 和 Sandbox 阶段会降级为中等评分。

    配置通过构造参数注入：verifier_enabled / verifier_mode / sandbox_timeout。
    """

    def __init__(
        self,
        logger: LoggerPort | None = None,
        *,
        verifier_enabled: bool = True,
        verifier_mode: str = "auto",
        sandbox_timeout: int = 120,
    ) -> None:
        self._logger: LoggerPort = logger or NullLogger()
        self._llm_gateway: LLMGatewayPort | None = None
        self._sandbox: SandboxPort | None = None
        self._verifier_enabled = verifier_enabled
        self._verifier_mode = verifier_mode
        self._sandbox_timeout = sandbox_timeout

    def set_logger(self, logger: LoggerPort) -> None:
        self._logger = logger

    def set_llm_gateway(self, gateway: LLMGatewayPort) -> None:
        self._llm_gateway = gateway

    def set_sandbox(self, sandbox: SandboxPort) -> None:
        self._sandbox = sandbox

    async def verify(
        self,
        *,
        run_id: str,
        query: str,
        result: str,
        complexity_level: ComplexityLevel,
    ) -> Verdict:
        if not self._verifier_enabled:
            return Verdict(passed=True, quality_score=1.0, mode_used="disabled")

        if not complexity_level.need_verification:
            self._logger.debug(f"run {run_id}: complexity={complexity_level}, skipping verifier")
            return Verdict(passed=True, quality_score=1.0, mode_used="skipped_low_complexity")

        mode = self._verifier_mode

        try:
            if mode == "sandbox_exec" or (mode == "auto" and complexity_level == ComplexityLevel.L4_ADVANCED):
                return await self._verify_with_sandbox(run_id, query, result, complexity_level)
            return await self._verify_with_llm_judge(run_id, query, result, complexity_level)
        except Exception as exc:
            self._logger.warning(f"run {run_id}: verifier failed, degrading to pass: {exc}")
            return Verdict(passed=True, quality_score=0.7, mode_used="error_degraded", notes=[str(exc)])

    async def _verify_with_llm_judge(
        self, run_id: str, query: str, result: str, complexity_level: ComplexityLevel
    ) -> Verdict:
        if self._llm_gateway is None:
            self._logger.debug(f"run {run_id}: no LLM gateway injected, skipping LLM judge")
            return Verdict(
                passed=True,
                quality_score=0.75,
                dimensions={"completeness": 0.75, "correctness": 0.75, "actionability": 0.75},
                mode_used="llm_judge_unavailable",
                notes=["LLM gateway not injected, using default pass score"],
            )

        prompt = JUDGE_PROMPT_TEMPLATE.format(query=query[:2000], result=result[:4000])
        try:
            llm_response = await self._llm_gateway.invoke_text(prompt)
            parsed = self._parse_judge_response(llm_response)
        except Exception as exc:
            self._logger.warning(f"run {run_id}: LLM judge invoke failed: {exc}")
            parsed = {}

        dimensions = {
            "completeness": float(parsed.get("completeness", 0.5)),
            "correctness": float(parsed.get("correctness", 0.5)),
            "actionability": float(parsed.get("actionability", 0.5)),
        }
        score = sum(dimensions.values()) / len(dimensions)
        notes = list(parsed.get("notes", []))

        passed = score >= 0.6
        self._logger.info(f"run {run_id}: LLM Judge verdict score={score:.2f} passed={passed} dimensions={dimensions}")
        return Verdict(
            passed=passed,
            quality_score=round(score, 3),
            dimensions={k: round(v, 3) for k, v in dimensions.items()},
            notes=notes,
            mode_used="llm_judge",
        )

    async def _verify_with_sandbox(
        self, run_id: str, query: str, result: str, complexity_level: ComplexityLevel
    ) -> Verdict:
        base_verdict = await self._verify_with_llm_judge(run_id, query, result, complexity_level)

        code_blocks = _extract_code_blocks(result)
        if not code_blocks or self._sandbox is None:
            if self._sandbox is None and code_blocks:
                self._logger.debug(f"run {run_id}: sandbox not injected, skipping code execution")
                base_verdict.notes.append("Sandbox not injected, code blocks not verified")
            return base_verdict

        sandbox_outputs: list[str] = []
        sandbox_passed = True
        timeout = self._sandbox_timeout
        for i, code in enumerate(code_blocks[:3]):
            try:
                output = await self._sandbox.execute_python(code, timeout=timeout)
                sandbox_outputs.append(f"Block {i}: OK\n{output[:500]}")
                if "Error" in output or "Traceback" in output or "Exception" in output:
                    sandbox_passed = False
                    base_verdict.notes.append(f"Code block {i} failed: {output[:300]}")
            except Exception as exc:
                sandbox_passed = False
                base_verdict.notes.append(f"Code block {i} sandbox error: {exc}")

        if not sandbox_passed:
            base_verdict.passed = False
            base_verdict.quality_score *= 0.6
        base_verdict.sandbox_output = "\n".join(sandbox_outputs)
        base_verdict.mode_used = "llm_judge + sandbox" if sandbox_outputs else base_verdict.mode_used
        return base_verdict

    @staticmethod
    def _parse_judge_response(response: str) -> dict[str, Any]:
        try:
            json_str = response
            if "```json" in response:
                start = response.find("```json") + 7
                end = response.find("```", start)
                json_str = response[start:end]
            elif "```" in response:
                start = response.find("```") + 3
                end = response.find("```", start)
                json_str = response[start:end]
            return json.loads(json_str.strip())
        except (json.JSONDecodeError, AttributeError):
            return {}


run_verifier = RunVerifier()
