"""Layer 3 适配器层 (DCPAA) — 双核心端口-适配器架构的外围技术实现层。

分层约定（数字越小越基础，Layer 0 = 地基）：
  Layer 4 产品消费层 → Layer 3 适配器层（本层） → Layer 2 应用门面层
  → Layer 1 领域核心层 → Layer 0 跨包契约层

唯一权威 FastAPI app 在 agentportcore.engine.server.main.app。
此处仅做向后兼容 re-export。

硬边界: Adapter 层禁止 import domain 内部 service，
只能 import application 与 contracts.ports。
"""

from agentportcore.engine.server.main import app as create_app

__all__ = ["create_app"]
