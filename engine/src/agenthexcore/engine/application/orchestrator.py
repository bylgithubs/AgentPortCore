"""orchestrator.py — 三层六边形统一编排入口 (re-export).

实际 EngineOrchestrator 实现在 engine_orchestrator.py,
本文件保持向后兼容:
  - 旧 import: BuildPlanInput, DagPlanBuilder, FederationRouter 等
  - 新 import: EngineOrchestrator, RunRequest, RunResponse
"""

from agenthexcore.contracts.collaboration import CollaborationPort
from agenthexcore.engine.application.collaboration_engine import CollaborationEngine
from agenthexcore.engine.application.dag_executor import DagExecutor
from agenthexcore.engine.application.engine_orchestrator import (
    EngineOrchestrator,
    RunRequest,
    RunResponse,
)
from agenthexcore.engine.domain.dynamic import (
    BoundedCollaborationOrchestrator,
    BuildPlanInput,
    ComplexityEstimator,
    DagPlanBuilder,
    EngineEndpoint,
    FederationRouter,
    Replanner,
)
from agenthexcore.engine.domain.entities.dag import DagNode, DagPlan, DagSession
from agenthexcore.engine.domain.value_objects.agent_capability import ComplexityLevel

__all__ = [
    "BoundedCollaborationOrchestrator",
    "BuildPlanInput",
    "CollaborationEngine",
    "CollaborationPort",
    "ComplexityEstimator",
    "ComplexityLevel",
    "DagExecutor",
    "DagNode",
    "DagPlan",
    "DagPlanBuilder",
    "DagSession",
    "EngineEndpoint",
    "EngineOrchestrator",
    "FederationRouter",
    "Replanner",
    "RunRequest",
    "RunResponse",
]