from warnings import warn

from agentportcore.engine.application.orchestrator import (
    BuildPlanInput,
    ComplexityLevel,
    DagNode,
    DagPlan,
    DagPlanBuilder,
    DagSession,
    EngineEndpoint,
    FederationRouter,
    Replanner,
)

warn(
    "agentportcore.orchestrator is deprecated — use agentportcore.engine.application.orchestrator instead",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = [
    "BuildPlanInput",
    "ComplexityLevel",
    "DagNode",
    "DagPlan",
    "DagPlanBuilder",
    "DagSession",
    "EngineEndpoint",
    "FederationRouter",
    "Replanner",
]
