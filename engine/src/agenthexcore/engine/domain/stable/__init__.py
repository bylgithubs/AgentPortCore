from agenthexcore.engine.domain.stable.services.agent_market import AgentMarket, AgentMarketCandidate, agent_market
from agenthexcore.engine.domain.dynamic.services.evaluation_framework import (
    EvalLevel,
    EvaluationCriterion,
    EvaluationLevel,
    EvaluationResult,
    EvaluationStatus,
    EvaluationSuite,
    HumanReviewQueue,
    HumanReviewTicket,
    JudgeEvalResult,
    eval_engine,
)
from agenthexcore.engine.domain.stable.services.governance import (
    PARAM_THRESHOLD_RULES,
    GovernanceEngine,
    RiskAssessment,
    RiskLevel,
    governance,
)
from agenthexcore.engine.domain.stable.services.llm_security import set_logger as _set_llm_sec_logger
from agenthexcore.engine.domain.stable.services.manifest import Fingerprint, ManifestComputer
from agenthexcore.engine.domain.stable.services.manifest_loader import load_agent_manifest_yaml, load_all_agent_manifests
from agenthexcore.engine.domain.stable.services.manifest_loader import set_logger as _set_manifest_logger
from agenthexcore.engine.domain.stable.services.quota_enforcer import TenantResolver, tenant_resolver
from agenthexcore.engine.domain.stable.services.quota_enforcer import set_logger as _set_quota_logger
from agenthexcore.engine.domain.stable.services.token_governor import TokenBudget, TokenGovernor
from agenthexcore.engine.domain.stable.services.unified_reconciler import UnifiedReconciler
from agenthexcore.engine.domain.stable.services.verifier import RunVerifier, Verdict, run_verifier
from agenthexcore.engine.domain.stable.ports.core_facade import (
    ConsistencyPort,
    CoreFacadePort,
    DataModelPort,
    EngineServicePort,
    PermissionPort,
    QuotaPort,
)
from agenthexcore.engine.domain.stable.services.aaif_governance import (
    AAIFGovernanceDefault,
    get_default_governance,
)
from agenthexcore.engine.domain.stable.services.core_facade_impl import CoreFacade, get_core_facade

__all__ = [
    "PARAM_THRESHOLD_RULES",
    "AAIFGovernanceDefault",
    "AgentMarket",
    "AgentMarketCandidate",
    "ConsistencyPort",
    "CoreFacade",
    "CoreFacadePort",
    "DataModelPort",
    "EngineServicePort",
    "EvalLevel",
    "EvaluationCriterion",
    "EvaluationLevel",
    "EvaluationResult",
    "EvaluationStatus",
    "EvaluationSuite",
    "Fingerprint",
    "GovernanceEngine",
    "HumanReviewQueue",
    "HumanReviewTicket",
    "JudgeEvalResult",
    "ManifestComputer",
    "PermissionPort",
    "QuotaPort",
    "RiskAssessment",
    "RiskLevel",
    "RunVerifier",
    "TenantResolver",
    "TokenBudget",
    "TokenGovernor",
    "UnifiedReconciler",
    "Verdict",
    "agent_market",
    "eval_engine",
    "get_core_facade",
    "get_default_governance",
    "governance",
    "load_agent_manifest_yaml",
    "load_all_agent_manifests",
    "run_verifier",
    "set_logger",
    "tenant_resolver",
]


def get_core_facade_with_clock(clock=None) -> CoreFacade:
    """Provider 工厂 — 允许 Application 层注入 clock 依赖而不直接 import 内部实现。"""
    from agenthexcore.engine.domain.stable.services.core_facade_impl import CoreFacade as _CF

    return _CF(clock=clock)


def set_logger(logger):
    _set_llm_sec_logger(logger)
    _set_manifest_logger(logger)
    _set_quota_logger(logger)