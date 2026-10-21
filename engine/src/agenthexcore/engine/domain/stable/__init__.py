from agenthexcore.engine.domain.services.agent_market import AgentMarket, AgentMarketCandidate
from agenthexcore.engine.domain.services.evaluation_framework import (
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
from agenthexcore.engine.domain.services.governance import (
    PARAM_THRESHOLD_RULES,
    GovernanceEngine,
    RiskAssessment,
    RiskLevel,
    governance,
)
from agenthexcore.engine.domain.services.manifest import Fingerprint, ManifestComputer
from agenthexcore.engine.domain.services.manifest_loader import load_agent_manifest_yaml, load_all_agent_manifests
from agenthexcore.engine.domain.services.quota_enforcer import TenantResolver
from agenthexcore.engine.domain.services.token_governor import TokenBudget, TokenGovernor
from agenthexcore.engine.domain.services.unified_reconciler import UnifiedReconciler
from agenthexcore.engine.domain.services.verifier import RunVerifier, Verdict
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
    "eval_engine",
    "get_core_facade",
    "get_default_governance",
    "governance",
    "load_agent_manifest_yaml",
    "load_all_agent_manifests",
]


def get_core_facade_with_clock(clock=None) -> CoreFacade:
    """Provider 工厂 — 允许 Application 层注入 clock 依赖而不直接 import 内部实现。"""
    from agenthexcore.engine.domain.stable.services.core_facade_impl import CoreFacade as _CF

    return _CF(clock=clock)
