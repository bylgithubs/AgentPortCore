"""Adapter Layer (Layer 1) — 三层六边形架构的外部入口。

三种 Adapter 类型:
- FastAPI REST Adapter: HTTP API 端点，供前端/外部系统调用
- CLI Adapter: 命令行入口，供运维/脚本调用
- (预留) Telemetry/SSE Adapter: LangSmith 遥测事件流

Adapter 层唯一职责:
1. 反序列化外部请求 → 构造 Domain DTO
2. 调用 Layer 2 Application Facade 的 EngineOrchestrator
3. 序列化结果 → 返回外部格式

硬边界: Adapter 层禁止 import domain 内部 service，
只能 import application.EngineOrchestrator 和 contracts.hexagon_ports.
"""

from agenthexcore.engine.adapters.fastapi_adapter import create_app
from agenthexcore.engine.adapters.cli_adapter import main as cli_main

__all__ = ["create_app", "cli_main"]