from agentportcore.engine.domain.stable.services.agent_market import AgentMarket, AgentMarketCandidate, agent_market
from agentportcore.engine.domain.stable.services.governance import (
    PARAM_THRESHOLD_RULES,
    GovernanceEngine,
    RiskAssessment,
    RiskLevel,
    governance,
)
from agentportcore.engine.domain.stable.services.llm_security import set_logger as _set_llm_sec_logger
from agentportcore.engine.domain.stable.services.manifest import Fingerprint, ManifestComputer
from agentportcore.engine.domain.stable.services.manifest_loader import load_agent_manifest_yaml, load_all_agent_manifests
from agentportcore.engine.domain.stable.services.manifest_loader import set_logger as _set_manifest_logger
from agentportcore.engine.domain.stable.services.quota_enforcer import TenantResolver, tenant_resolver
from agentportcore.engine.domain.stable.services.quota_enforcer import set_logger as _set_quota_logger
from agentportcore.engine.domain.stable.services.token_governor import TokenBudget, TokenGovernor
from agentportcore.engine.domain.stable.services.unified_reconciler import UnifiedReconciler
from agentportcore.engine.domain.stable.services.verifier import RunVerifier, Verdict, run_verifier
from agentportcore.engine.domain.stable.ports.core_facade import (
    ConsistencyPort,
    CoreFacadePort,
    DataModelPort,
    EngineServicePort,
    PermissionPort,
    QuotaPort,
)
from agentportcore.engine.domain.stable.services.aaif_governance import (
    AAIFGovernanceDefault,
    get_default_governance,
)
from agentportcore.engine.domain.stable.services.core_facade_impl import CoreFacade, get_core_facade

__all__ = [
    # Port 协议
    "CoreFacadePort", "CoreFacade",
    "ConsistencyPort", "DataModelPort", "EngineServicePort",
    "PermissionPort", "QuotaPort",
    # 工厂函数
    "get_core_facade", "get_core_facade_with_clock", "get_default_governance",
    "set_logger",
    # 枚举 / 常量 / DTO — Adapter 层构造请求/响应需要
    "AAIFGovernanceDefault",
    "AgentMarketCandidate",
    "Fingerprint", "ManifestComputer",
    "PARAM_THRESHOLD_RULES",
    "RiskAssessment", "RiskLevel",
    "Verdict",
    "TokenBudget",
    # 单例 — 架构迁移中临时允许（通过白名单放行）
    "governance", "run_verifier", "tenant_resolver", "agent_market",
    "load_agent_manifest_yaml", "load_all_agent_manifests",
]


def get_core_facade_with_clock(clock=None) -> CoreFacade:
    """Provider 工厂 — 允许 Application 层注入 clock 依赖而不直接 import 内部实现。"""
    from agentportcore.engine.domain.stable.services.core_facade_impl import CoreFacade as _CF

    return _CF(clock=clock)


def set_logger(logger):
    _set_llm_sec_logger(logger)
    _set_manifest_logger(logger)
    _set_quota_logger(logger)