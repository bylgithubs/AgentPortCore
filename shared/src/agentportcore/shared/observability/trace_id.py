from __future__ import annotations

import hashlib


def run_id_to_trace_id_hex(run_id: str) -> str:
    """将任意 run_id/trace_id 字符串映射为 OTel W3C 32-hex trace_id。

    全项目唯一映射来源：OTel Span 根 trace_id、A2A traceparent 注入、
    Tempo 跳转查询、Langfuse trace/score 写入必须共用此函数，保证
    Tempo / Langfuse / 审计三系统可互相关联（OTel trace_id 不允许任意
    字符串，run_id 仅作为业务标识与 span attribute / metadata 传递）。
    """
    return hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:32]