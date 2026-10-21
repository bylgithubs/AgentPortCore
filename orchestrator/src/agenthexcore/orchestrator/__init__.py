from warnings import warn

from agenthexcore.engine.application.orchestrator import (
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
    "agenthexcore.orchestrator is deprecated — use agenthexcore.engine.application.orchestrator instead",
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
