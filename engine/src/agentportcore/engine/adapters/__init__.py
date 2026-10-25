"""Layer 3 适配器层 (DCHA) — 双核心六边形架构的外围技术实现层。

分层约定（数字越小越基础，Layer 0 = 地基）：
  Layer 4 产品消费层 → Layer 3 适配器层（本层） → Layer 2 应用门面层
  → Layer 1 领域核心层 → Layer 0 跨包契约层
"""
唯一权威 FastAPI app 在 agentportcore.engine.server.main.app。
此处仅做向后兼容 re-export，旧的 fastapi_adapter.py 已删除。

Adapter 层唯一职责:
1. 反序列化外部请求 → 构造 Domain DTO
2. 调用 Layer 2 Application Facade 的 EngineOrchestrator
3. 序列化结果 → 返回外部格式

硬边界: Adapter 层禁止 import domain 内部 service，
只能 import application.EngineOrchestrator 和 contracts.ports.
"""

from agentportcore.engine.adapters.cli_adapter import main as cli_main
from agentportcore.engine.server.main import app as create_app

__all__ = ["cli_main", "create_app"]