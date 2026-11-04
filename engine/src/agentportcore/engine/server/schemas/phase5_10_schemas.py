from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class PhaseSwitchesResponse(BaseModel):
    phase5_plan_memory_quality: bool = Field(default=False, description="Phase 5: PlanMemory 质量感知权重排序 (quality_weight_enabled)")
    phase5_plan_memory_adaptation: bool = Field(default=False, description="Phase 5: baseline Plan 增量适配 (adaptation_enabled)")
    phase6_llm_native_planner: bool = Field(default=False, description="[DEPRECATED 2026-11-05] Phase 6 NativeLLMPlanner 已删除, 此开关无效果. Phase 6 新架构: 纯规则 baseline + build_plan_from_query")
    phase7_llm_conditional: bool = Field(default=False, description="Phase 7: LLM 条件分支求值器 LLMConditionalEvaluator 开关")
    phase8_dynamic_node_manager: bool = Field(default=False, description="Phase 8: 运行时动态节点增删 DynamicNodeManager 开关")
    phase8_replanner_expand: bool = Field(default=False, description="Phase 8: Replanner S5 Expand — replanner_expand_enabled")
    phase9_meta_cognition: bool = Field(default=False, description="Phase 9: 执行过程元认知评估 MetaCognitionService 开关")
    phase10_federation: bool = Field(default=False, description="Phase 10: Federation 跨引擎 Plan 协作开关")


class FederationStatusResponse(BaseModel):
    enabled: bool = Field(description="Phase 10 Federation 总开关 (enable_federated_plan_coordination)")
    endpoints: list[str] = Field(default_factory=list, description="FederationGateway 已注册远端引擎 endpoint URL 列表")
    registered_engines: list[dict[str, Any]] = Field(default_factory=list, description="RemoteRegistry 已注册运行时节点信息")
    circuit_breaker: dict[str, Any] = Field(default_factory=dict, description="PerEngineCircuitBreaker 聚合诊断 (enabled, state_counts, slow_call_count...)")
    calls_total: int = Field(default=0, description="FederationGateway 累计跨引擎调用次数")
    calls_failed: int = Field(default=0, description="FederationGateway 累计失败次数 (熔断 + 超时)")
    error: str | None = Field(default=None, description="网关初始化失败时返回错误信息")


class CircuitDiagnosticsResponse(BaseModel):
    enabled: bool
    engines: dict[str, Any] = Field(default_factory=dict, description="per-engine 熔断器状态 {engine_id: {state, failure_count, ...}}")


class ReplannerCheckpointResponse(BaseModel):
    dag_thread_id: str
    replan_round: int
    checkpoints: list[dict[str, Any]] = Field(default_factory=list, description="Replanner _snapshot_before_replan 快照历史")


class PlannerInfoResponse(BaseModel):
    planner_source: Literal["baseline_adaptation", "baseline", "human", "replanner", "rule_baseline", "complexity_driven"] | None = None
    planner_reasoning: str | None = None
    baseline_plan_id: str | None = None
    baseline_similarity: float | None = None
    build_strategy: Literal["plan_memory_retrieval", "baseline_refine", "complexity_driven", "rule_baseline"] | None = None
