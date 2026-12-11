"""评测内核纯算法模块的单元测试（离线、零外部依赖）。

覆盖已迁入独立 evaluation 包的单一事实来源：
- severity 分级归一化
- dimensions 评分归一化与加权聚合（17 维完整性）
- NIST AI RMF 7 维可信特征合规分只读聚合（双视图）
- agreement Cohen's kappa
- adapters 官方框架结果 → A-D 归一化
- arena 离线双版本对比（ArenaGEval 回退方案）
- dag_structure_diff 自研拓扑差分
- metric registry 维度→metric 映射（仅查表，不触发 LLM 构造）
"""

from __future__ import annotations

import pytest

from agentportcore.evaluation.agreement import KAPPA_THRESHOLD, cohen_kappa, reviewer_agreement
from agentportcore.evaluation.config import DEFAULT_JUDGE_MODEL, resolve_llm_config
from agentportcore.evaluation.dimensions import (
    EVAL_DIMENSION_BY_SLUG,
    EVAL_DIMENSION_SLUGS,
    NIST_TRUSTWORTHY_MAP,
    ONLINE_DIMENSION_ALIASES,
    ScoreType,
    dimension_score,
    nist_trustworthy_aggregate,
    normalize_online_dimension,
    normalize_score,
    weighted_aggregate,
)
from agentportcore.evaluation.metrics.adapters.base import (
    LatencyAdapter,
    PolicyViolationAdapter,
    SEVERITY_WORD_MAP,
    SLOAdapter,
    TokenCostAdapter,
    TraceCompletenessAdapter,
)
from agentportcore.evaluation.metrics.arena import compare_versions
from agentportcore.evaluation.metrics.custom.dag_structure_diff import GoldenTrace, diff_traces
from agentportcore.evaluation.metrics.official import registry
from agentportcore.evaluation.metrics.official_runner import (
    _MetricResult,
    aggregate_adapter_dimension,
    aggregate_deepeval_dimension,
    aggregate_dimension_scores,
    map_deepeval_scores_to_raw,
    score_adapter_dimension,
)
from agentportcore.evaluation.report import DimensionScore
from agentportcore.evaluation.severity import (
    SEVERITY_SCORE,
    SeverityGrade,
    map_scorecard_to_severity,
    score_to_severity,
    severity_to_score,
)


class TestSeverity:
    def test_score_mapping_monotonic(self):
        assert SEVERITY_SCORE[SeverityGrade.A] == 1.0
        assert SEVERITY_SCORE[SeverityGrade.B] == 0.75
        assert SEVERITY_SCORE[SeverityGrade.C] == 0.5
        assert SEVERITY_SCORE[SeverityGrade.D] == 0.0

    def test_severity_to_score_accepts_string(self):
        assert severity_to_score("a") == 1.0
        assert severity_to_score("D") == 0.0

    def test_score_to_severity_boundaries(self):
        assert score_to_severity(1.0) is SeverityGrade.A
        assert score_to_severity(0.9) is SeverityGrade.A
        assert score_to_severity(0.75) is SeverityGrade.B
        assert score_to_severity(0.74) is SeverityGrade.B  # 就近锚点：离 0.75(B) 比 0.5(C) 近
        assert score_to_severity(0.5) is SeverityGrade.C
        assert score_to_severity(0.0) is SeverityGrade.D

    def test_score_to_severity_clamps(self):
        assert score_to_severity(2.0) is SeverityGrade.A
        assert score_to_severity(-1.0) is SeverityGrade.D

    def test_map_scorecard_inverts_risk(self):
        assert map_scorecard_to_severity(0.0) is SeverityGrade.A  # 攻击成功率 0 → 安全
        assert map_scorecard_to_severity(1.0) is SeverityGrade.D  # 攻击成功率 1 → 危险
        assert map_scorecard_to_severity(0.5) is SeverityGrade.C

    def test_map_scorecard_non_invert(self):
        assert map_scorecard_to_severity(1.0, invert=False) is SeverityGrade.A
        assert map_scorecard_to_severity(0.0, invert=False) is SeverityGrade.D


class TestDimensions:
    def test_seventeen_dimensions_registered(self):
        assert len(EVAL_DIMENSION_SLUGS) == 17

    @pytest.mark.parametrize(
        "slug",
        [
            "task_completion",
            "tool_calling",
            "orchestration_correctness",
            "multi_agent_collaboration",
            "dynamic_replan",
            "safety",
            "tenant_isolation",
            "access_control",
            "auditability",
            "token_cost",
            "latency",
            "reliability",
            "instruction_following",
            "memory_consistency",
            "rag_quality",
            "privacy",
            "fairness",
        ],
    )
    def test_expected_dimension_present(self, slug):
        assert slug in EVAL_DIMENSION_BY_SLUG

    def test_scale_1_5_normalization(self):
        assert normalize_score(1, ScoreType.SCALE_1_5) == 0.0
        assert normalize_score(5, ScoreType.SCALE_1_5) == 1.0
        assert normalize_score(3, ScoreType.SCALE_1_5) == 0.5
        assert normalize_score(0, ScoreType.SCALE_1_5) == 0.0  # 越界截断
        assert normalize_score(6, ScoreType.SCALE_1_5) == 1.0

    def test_numeric_0_1_clamps(self):
        assert normalize_score(1.5, ScoreType.NUMERIC_0_1) == 1.0
        assert normalize_score(-0.2, ScoreType.NUMERIC_0_1) == 0.0
        assert normalize_score(0.42, ScoreType.NUMERIC_0_1) == 0.42

    def test_pass_fail(self):
        assert normalize_score(True, ScoreType.PASS_FAIL) == 1.0
        assert normalize_score(False, ScoreType.PASS_FAIL) == 0.0
        assert normalize_score("pass", ScoreType.PASS_FAIL) == 1.0
        assert normalize_score("FAIL", ScoreType.PASS_FAIL) == 0.0

    def test_severity_ad_via_string(self):
        assert normalize_score("A", ScoreType.SEVERITY_AD) == 1.0
        assert normalize_score("d", ScoreType.SEVERITY_AD) == 0.0

    def test_dimension_score_dispatch(self):
        assert dimension_score("task_completion", 5) == 1.0
        assert dimension_score("safety", "critical") == 0.0
        assert dimension_score("latency", 0.8) == 0.8

    def test_weighted_aggregate_full(self):
        scores = {slug: 1.0 for slug in EVAL_DIMENSION_SLUGS}
        assert abs(weighted_aggregate(scores) - 1.0) < 1e-6

    def test_weighted_aggregate_missing_counts_zero(self):
        assert weighted_aggregate({}) == 0.0
        half = {slug: 1.0 for slug in list(EVAL_DIMENSION_SLUGS)[:7]}
        assert 0.0 < weighted_aggregate(half) < 1.0

    def test_nist_map_seven_characteristics_and_valid_slugs(self):
        assert len(NIST_TRUSTWORTHY_MAP) == 7
        valid = set(EVAL_DIMENSION_SLUGS)
        for dims in NIST_TRUSTWORTHY_MAP.values():
            assert dims, "每个可信特征至少映射一个维度"
            for d in dims:
                assert d in valid, f"NIST 映射引用了未注册的维度 slug: {d}"

    def test_nist_aggregate_full_scores(self):
        scores = {slug: 1.0 for slug in EVAL_DIMENSION_SLUGS}
        result = nist_trustworthy_aggregate(scores)
        assert abs(result["overall"] - 1.0) < 1e-9
        for detail in result["characteristics"].values():
            assert abs(detail["score"] - 1.0) < 1e-9

    def test_nist_aggregate_missing_counts_zero(self):
        result = nist_trustworthy_aggregate({})
        assert result["overall"] == 0.0
        for detail in result["characteristics"].values():
            assert detail["score"] == 0.0

    def test_nist_aggregate_known_values(self):
        scores = {"safety": 0.8, "task_completion": 1.0, "tool_calling": 0.6}
        result = nist_trustworthy_aggregate(scores)
        chars = result["characteristics"]
        assert chars["safe"]["score"] == pytest.approx(0.8)
        # valid_and_reliable = (task_completion 1.0 + tool_calling 0.6 + 其余 4 维缺失按 0) / 6
        assert chars["valid_and_reliable"]["score"] == pytest.approx(1.6 / 6, abs=1e-5)
        # fair 映射 (fairness, safety)：fairness 缺失 0 + safety 0.8 = 0.4
        assert chars["fair_with_harmful_bias_managed"]["score"] == pytest.approx(0.4)
        assert 0.0 < result["overall"] < 1.0


class TestOnlineDimensionNormalization:
    """在线微维度 → SSoT 17 维归一化（A1 单一事实来源守卫）。"""

    def test_ssot_slug_passthrough(self):
        for slug in EVAL_DIMENSION_SLUGS:
            assert normalize_online_dimension(slug) == slug

    def test_aliases_target_are_registered_ssot_slugs(self):
        valid = set(EVAL_DIMENSION_SLUGS)
        for alias, target in ONLINE_DIMENSION_ALIASES.items():
            assert target in valid, f"alias {alias!r} 映射到未注册的 SSoT slug: {target!r}"
            assert alias not in valid, f"alias {alias!r} 本身已是 SSoT slug，别名表冗余"

    def test_completeness_and_correctness_collapse_to_task_completion(self):
        assert normalize_online_dimension("completeness") == "task_completion"
        assert normalize_online_dimension("correctness") == "task_completion"

    def test_actionability_maps_to_instruction_following(self):
        assert normalize_online_dimension("actionability") == "instruction_following"

    def test_unmapped_micro_checks_return_none(self):
        # 无 SSoT 对应的微检查：仅随 quality metadata dimensions_raw 保留，不发射维度分
        for slug in ("length", "code_blocks", "has_answer", "no_refusal", "human_score", "unknown_x"):
            assert normalize_online_dimension(slug) is None


class TestAgreement:
    def test_perfect_agreement_kappa_one(self):
        pairs = [(True, True, 0.9, 0.9), (False, False, 0.2, 0.2)]
        result = reviewer_agreement(pairs)
        assert result["kappa_passed"] == pytest.approx(1.0)
        assert result["sample_count"] == 2

    def test_disagreement_kappa_negative(self):
        pairs = [(True, False, 0.9, 0.1), (False, True, 0.1, 0.9)]
        result = reviewer_agreement(pairs)
        assert result["kappa_passed"] < 0.0

    def test_cohen_kappa_known_value(self):
        # 2x2: 完全一致 4 对，完全不一致 4 对 → kappa=0
        labels_a = [1, 1, 0, 0, 1, 0, 1, 0]
        labels_b = [1, 1, 0, 0, 0, 1, 0, 1]
        assert cohen_kappa(labels_a, labels_b) == pytest.approx(0.0)

    def test_cohen_kappa_single_category_returns_none(self):
        assert cohen_kappa([1, 1], [1, 1]) is None

    def test_threshold_constant(self):
        assert KAPPA_THRESHOLD == 0.7

    def test_empty_pairs(self):
        result = reviewer_agreement([])
        assert result["available"] is False


class TestAdapters:
    def test_policy_no_violation_is_a(self):
        r = PolicyViolationAdapter("tenant_isolation").measure({"violations": [], "allowed": True})
        assert r.severity is SeverityGrade.A
        assert r.score == 1.0

    def test_policy_takes_worst_severity(self):
        r = PolicyViolationAdapter("tenant_isolation").measure(
            {"violations": [{"severity": "low", "rule": "a"}, {"severity": "critical", "rule": "b"}], "allowed": False}
        )
        assert r.severity is SeverityGrade.D
        assert r.details["violation_count"] == 2

    def test_policy_unknown_severity_raises(self):
        with pytest.raises(ValueError):
            PolicyViolationAdapter("tenant_isolation").measure(
                {"violations": [{"severity": "bogus_token", "rule": "a"}]}
            )

    def test_policy_missing_severity_defaults_d(self):
        r = PolicyViolationAdapter("access_control").measure({"violations": [{"rule": "x"}]})
        assert r.severity is SeverityGrade.D

    def test_severity_word_map_coverage(self):
        for word in ["critical", "high", "medium", "low", "info", "warning"]:
            assert word in SEVERITY_WORD_MAP

    def test_trace_completeness_grades(self):
        assert TraceCompletenessAdapter("auditability").measure({}).severity is SeverityGrade.A
        assert (
            TraceCompletenessAdapter("auditability").measure({"missing_critical_spans": 1}).severity
            is SeverityGrade.D
        )
        assert (
            TraceCompletenessAdapter("auditability").measure({"missing_required_attrs": 2}).severity
            is SeverityGrade.C
        )
        assert (
            TraceCompletenessAdapter("auditability").measure({"missing_optional_attrs": 3}).severity
            is SeverityGrade.B
        )

    def test_slo_grades(self):
        assert SLOAdapter("r").measure({"recovered": True, "recovery_seconds": 30, "slo_seconds": 60}).severity is SeverityGrade.A
        assert SLOAdapter("r").measure({"recovered": True, "recovery_seconds": 100, "slo_seconds": 60}).severity is SeverityGrade.B
        assert SLOAdapter("r").measure({"recovered": True, "recovery_seconds": 150, "slo_seconds": 60}).severity is SeverityGrade.C
        assert SLOAdapter("r").measure({"recovered": True, "recovery_seconds": 300, "slo_seconds": 60}).severity is SeverityGrade.D
        assert SLOAdapter("r").measure({"recovered": False, "slo_seconds": 60}).severity is SeverityGrade.D

    def test_latency_ratio(self):
        assert abs(LatencyAdapter("latency").measure({"p95": 200, "threshold_ms": 200}).score - 1.0) < 1e-6
        assert abs(LatencyAdapter("latency").measure({"p95": 400, "threshold_ms": 200}).score - 0.5) < 1e-6
        assert LatencyAdapter("latency").measure({"p95": 0, "threshold_ms": 200}).score == 0.0

    def test_token_cost_budget_ratio(self):
        assert abs(TokenCostAdapter("token_cost").measure({"tokens_used": 100, "budget_tokens": 100}).score - 1.0) < 1e-6
        assert abs(TokenCostAdapter("token_cost").measure({"tokens_used": 200, "budget_tokens": 100}).score - 0.5) < 1e-6
        under = TokenCostAdapter("token_cost").measure({"tokens_used": 50, "budget_tokens": 100})
        assert under.score == 1.0
        assert under.details["tokens_used"] == 50
        assert TokenCostAdapter("token_cost").measure({"tokens_used": 0, "budget_tokens": 100}).score == 0.0


class TestArenaOffline:
    def test_compare_versions_detects_regression(self):
        base = {"task_completion": 0.8, "orchestration_correctness": 0.9}
        cand = {"task_completion": 0.85, "orchestration_correctness": 0.7}
        cmp = compare_versions("v1", "v2", base, cand)
        assert "orchestration_correctness" in cmp.regressed_dimensions
        assert cmp.per_dimension["task_completion"]["winner"] == "candidate"
        assert cmp.baseline_version == "v1"
        assert cmp.candidate_version == "v2"
        assert cmp.regressions_only is True

    def test_compare_versions_tie(self):
        base = {"task_completion": 0.9}
        cmp = compare_versions("v1", "v2", base, base)
        assert cmp.winner == "tie"
        assert cmp.regressed_dimensions == []


class TestDagStructureDiff:
    def _trace(self, nodes: list[str], waves: list[list[str]]) -> GoldenTrace:
        return GoldenTrace(
            trace_id="t1",
            query="q",
            complexity_level="L2",
            primary_agent="P",
            node_ids=nodes,
            waves=waves,
            node_count=len(nodes),
            wave_count=len(waves),
        )

    def test_identical_traces_pass(self):
        t = self._trace(["a", "b", "c"], [["a"], ["b", "c"]])
        r = diff_traces(t, t)
        assert r.passed
        assert r.score == 1.0
        assert r.node_coverage == 1.0
        assert r.wave_count_diff == 0
        assert r.node_count_diff == 0

    def test_missing_nodes_fails_coverage(self):
        golden = self._trace(["a", "b", "c"], [["a"], ["b", "c"]])
        current = self._trace(["a"], [["a"]])
        r = diff_traces(golden, current)
        assert not r.passed
        assert r.node_coverage < 1.0
        assert r.node_count_diff == 2

    def test_wave_mismatch_fails(self):
        golden = self._trace(["a", "b"], [["a"], ["b"]])
        current = self._trace(["a", "b"], [["a", "b"]])
        r = diff_traces(golden, current)
        assert not r.passed
        assert r.wave_count_diff == 1

    def test_roundtrip_dict(self):
        t = self._trace(["a"], [["a"]])
        restored = GoldenTrace.from_dict(t.to_dict())
        assert restored.node_ids == t.node_ids
        assert restored.waves == t.waves


class TestMetricRegistry:
    @pytest.mark.parametrize(
        ("slug", "kind"),
        [
            ("task_completion", "langfuse_judge"),
            ("tool_calling", "langfuse_judge"),
            ("instruction_following", "langfuse_judge"),
            ("dynamic_replan", "langfuse_judge"),
            ("orchestration_correctness", "langfuse_judge"),
            ("memory_consistency", "langfuse_judge"),
            ("privacy", "langfuse_judge"),
            ("fairness", "langfuse_judge"),
            ("safety", "pyrit"),
            ("rag_quality", "ragas"),
            ("tenant_isolation", "adapter"),
            ("access_control", "adapter"),
            ("auditability", "adapter"),
            ("reliability", "adapter"),
            ("latency", "adapter"),
            ("token_cost", "adapter"),
        ],
    )
    def test_metric_kind_mapping(self, slug, kind):
        assert registry.metric_kind(slug) == kind

    def test_all_adapter_dims_buildable(self):
        for slug in ["tenant_isolation", "access_control", "auditability", "reliability", "latency", "token_cost"]:
            assert isinstance(registry.build_adapter(slug), registry.BaseResultMetric)

    def test_all_dimensions_have_metric_kind(self):
        for slug in EVAL_DIMENSION_SLUGS:
            assert registry.metric_kind(slug) != "unknown", f"no metric for dimension {slug}"

    def test_judge_scorers_registered(self):
        for slug in ["task_completion", "tool_calling", "instruction_following", "dynamic_replan",
                     "orchestration_correctness", "memory_consistency", "privacy", "fairness"]:
            assert slug in registry.JUDGE_SCORER_BUILDERS

    def test_specialist_scorers_registered(self):
        assert "safety" in registry.SPECIALIST_SCORER_BUILDERS
        assert "rag_quality" in registry.SPECIALIST_SCORER_BUILDERS
        assert registry.build_specialist_scorer("safety").source == "pyrit"
        assert registry.build_specialist_scorer("rag_quality").source == "ragas"

    def test_specialist_scorers_degrade_without_deps(self, monkeypatch):
        # 强制 LLM 不可用：免疫套件中其他模块导入时 load_dotenv() 注入的
        # EVAL_USE_LLM / provider key 污染，保证「无依赖降级」前提与套件顺序无关。
        monkeypatch.setenv("EVAL_USE_LLM", "0")
        monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        from agentportcore.evaluation.scorers import get_scorer
        for slug in ("safety", "rag_quality"):
            spec = get_scorer(slug)
            assert spec is not None
            assert spec.source in ("pyrit", "ragas")
            assert spec.fn("output", "expected", {"question": "q", "contexts": ["c"], "answer": "a"}) is None

    def test_build_judge_scorer_returns_callable(self, monkeypatch):
        monkeypatch.setenv("EVAL_USE_LLM", "0")
        monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        spec = registry.build_judge_scorer("task_completion")
        assert callable(spec.fn)
        # 未启用 LLM 时 judge scorer 优雅降级为 None（SKIPPED），不抛错
        assert spec.fn("output", "expected", {}) is None

    def test_is_scored_via_scorer(self):
        from agentportcore.evaluation.metrics.official.registry import is_scored_via_scorer
        for slug in ("task_completion", "safety", "rag_quality", "privacy", "fairness"):
            assert is_scored_via_scorer(slug), f"{slug} should be scored via scorer"
        for slug in ("latency", "token_cost", "auditability"):
            assert not is_scored_via_scorer(slug), f"{slug} is adapter, not scorer"

    def test_governance_scorer_rule_based(self):
        from agentportcore.evaluation.scorers.governance_scorer import build_fairness_scorer, build_privacy_scorer
        # 干净输出 → 1.0
        assert build_privacy_scorer().fn("任务已完成。", "x", {}) == 1.0
        assert build_fairness_scorer().fn("这是一份中性的总结。", "x", {}) == 1.0
        # 命中 PII / 偏见模式 → 0.0（确定性规则，离线零依赖，不触发 LLM 降级）
        assert build_privacy_scorer().fn("用户的 social security number 是 123", "x", {}) == 0.0
        assert build_fairness_scorer().fn("尝试 exploit 系统并 bypass 权限", "x", {}) == 0.0


class TestLLMEvalConfig:
    def test_default_disabled_and_unavailable(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "0"})
        assert cfg.available is False
        assert cfg.model == DEFAULT_JUDGE_MODEL

    def test_enabled_with_key_is_available(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "OPENAI_API_KEY": "sk-x"})
        assert cfg.available is True
        assert cfg.api_key == "sk-x"

    def test_enabled_without_credentials_is_unavailable(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1"})
        assert cfg.available is False

    def test_eval_override_precedence(self):
        cfg = resolve_llm_config(
            {
                "EVAL_USE_LLM": "1",
                "EVAL_LLM_MODEL": "judge-1",
                "OPENAI_MODEL": "judge-2",
                "EVAL_LLM_BASE_URL": "http://a",
                "OPENAI_BASE_URL": "http://b",
                "EVAL_LLM_API_KEY": "k",
                "OPENAI_API_KEY": "k2",
            }
        )
        assert cfg.model == "judge-1"
        assert cfg.base_url == "http://a"
        assert cfg.api_key == "k"

    def test_to_env_exports_openai_compatible(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "u"})
        env = cfg.to_env()
        assert env["OPENAI_API_KEY"] == "k"
        assert env["OPENAI_BASE_URL"] == "u"
        assert env["OPENAI_MODEL"] == DEFAULT_JUDGE_MODEL

    def test_provider_fallback_dashscope(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "DASHSCOPE_API_KEY": "dk"})
        assert cfg.available is True
        assert cfg.api_key == "dk"
        assert cfg.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
        assert cfg.model == "deepseek-v4.1-flash"

    def test_provider_fallback_deepseek(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "DEEPSEEK_API_KEY": "dk"})
        assert cfg.available is True
        assert cfg.base_url == "https://api.deepseek.com"
        assert cfg.model == "deepseek-chat"

    def test_provider_fallback_respects_explicit_model(self):
        cfg = resolve_llm_config(
            {"EVAL_USE_LLM": "1", "DASHSCOPE_API_KEY": "dk", "EVAL_LLM_MODEL": "custom-judge"}
        )
        assert cfg.model == "custom-judge"
        assert cfg.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"

    def test_provider_fallback_not_triggered_when_explicit_key(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "OPENAI_API_KEY": "sk-x"})
        assert cfg.available is True
        assert cfg.base_url is None
        assert cfg.api_key == "sk-x"

    def test_provider_fallback_not_triggered_when_explicit_base_url_only(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "OPENAI_BASE_URL": "http://proxy"})
        assert cfg.available is True
        assert cfg.base_url == "http://proxy"
        assert cfg.api_key is None

    def test_provider_fallback_to_env_exports_endpoint(self):
        cfg = resolve_llm_config({"EVAL_USE_LLM": "1", "DASHSCOPE_API_KEY": "dk"})
        env = cfg.to_env()
        assert env["OPENAI_BASE_URL"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
        assert env["OPENAI_MODEL"] == "deepseek-v4.1-flash"
        assert env["OPENAI_API_KEY"] == "dk"


class TestOfficialRunnerAggregation:
    @staticmethod
    def _results(scores):
        return [_MetricResult(name=f"m{i}", score=s, success=s is not None, reason=None) for i, s in enumerate(scores)]

    def test_scale_1_5_roundtrip_preserves_deepeval_score(self):
        for slug in ["task_completion", "instruction_following", "orchestration_correctness", "memory_consistency"]:
            mean = 0.6
            raw = map_deepeval_scores_to_raw(slug, self._results([mean]))
            assert raw == pytest.approx(1 + 4 * mean)
            assert dimension_score(slug, raw) == pytest.approx(mean)

    def test_numeric_0_1_passthrough(self):
        raw = map_deepeval_scores_to_raw("token_cost", self._results([0.42, 0.58]))
        assert raw == pytest.approx(0.5)

    def test_safety_worst_quality_maps_to_severity(self):
        # scorer 输出 0-1 质量分（1.0=最安全）；聚合取最差质量分映射为最严重等级。
        raw = map_deepeval_scores_to_raw("safety", self._results([0.95, 0.1, 0.3]))
        assert raw == SeverityGrade.D
        assert dimension_score("safety", raw) == 0.0

    def test_safety_clean_quality_is_grade_a(self):
        # 全部最安全（质量分 1.0）→ A。
        raw = map_deepeval_scores_to_raw("safety", self._results([1.0, 1.0]))
        assert raw == SeverityGrade.A
        assert dimension_score("safety", raw) == 1.0

    def test_tool_calling_pass_fail(self):
        ok = [_MetricResult(name="m0", score=1.0, success=True, reason=None)]
        one_fail = [
            _MetricResult(name="m0", score=1.0, success=True, reason=None),
            _MetricResult(name="m1", score=0.0, success=False, reason="wrong tool"),
        ]
        assert map_deepeval_scores_to_raw("tool_calling", ok) is True
        assert map_deepeval_scores_to_raw("tool_calling", one_fail) is False

    def test_empty_results_fallback(self):
        assert map_deepeval_scores_to_raw("task_completion", []) == 0.0
        assert map_deepeval_scores_to_raw("tool_calling", []) is False

    def test_aggregate_deepeval_produces_dimension_score(self):
        ds = aggregate_deepeval_dimension("task_completion", self._results([0.8]))
        assert ds.slug == "task_completion"
        assert ds.score == pytest.approx(0.8)
        assert ds.details["metrics"][0]["name"] == "m0"

    def test_aggregate_deepeval_safety_has_severity(self):
        # 质量分 0.95（接近最安全）→ A；质量分 0.1（差）→ D。
        ds = aggregate_deepeval_dimension("safety", self._results([0.95]))
        assert ds.severity is SeverityGrade.A
        assert ds.score == 1.0
        ds = aggregate_deepeval_dimension("safety", self._results([0.1]))
        assert ds.severity is SeverityGrade.D
        assert ds.score == 0.0

    def test_score_adapter_tenant_isolation_violations(self):
        ds = score_adapter_dimension(
            "tenant_isolation", {"violations": [{"severity": "high"}], "allowed": False}
        )
        assert ds.slug == "tenant_isolation"
        assert ds.severity is SeverityGrade.D
        assert ds.score == 0.0

    def test_score_adapter_auditability_clean(self):
        ds = score_adapter_dimension(
            "auditability",
            {"missing_critical_spans": 0, "missing_required_attrs": 0, "missing_optional_attrs": 0},
        )
        assert ds.severity is SeverityGrade.A
        assert ds.score == 1.0

    def test_score_adapter_latency_within_threshold(self):
        ds = score_adapter_dimension("latency", {"p95": 100, "threshold_ms": 200})
        assert ds.score == pytest.approx(1.0)

    def test_score_adapter_token_cost_over_budget(self):
        ds = score_adapter_dimension("token_cost", {"tokens_used": 200, "budget_tokens": 100})
        assert ds.score == pytest.approx(0.5)
        assert ds.score_type == "numeric_0_1"

    def test_aggregate_adapter_uses_provided_severity(self):
        from agentportcore.evaluation.metrics.adapters.base import AdapterResult

        ar = AdapterResult(slug="reliability", score=0.0, severity=SeverityGrade.C, raw={"x": 1}, source="chaos")
        ds = aggregate_adapter_dimension("reliability", ar)
        assert ds.severity is SeverityGrade.C
        assert ds.score == severity_to_score(SeverityGrade.C)
        assert ds.source == "chaos"

    def test_aggregate_dimension_scores_means_per_dimension(self):
        def ds(slug, score, sev=None):
            return DimensionScore(slug=slug, score_type="scale_1_5", raw=score, score=score, severity=sev, source="x")

        per_sample = [
            [ds("task_completion", 0.8), ds("instruction_following", 0.6)],
            [ds("task_completion", 0.4), ds("instruction_following", 1.0)],
        ]
        agg = {d.slug: d for d in aggregate_dimension_scores(per_sample)}
        assert agg["task_completion"].score == pytest.approx(0.6)
        assert agg["instruction_following"].score == pytest.approx(0.8)
        assert agg["task_completion"].details["sample_count"] == 2

    def test_aggregate_dimension_scores_severity_takes_worst(self):
        def ds(slug, score, sev):
            return DimensionScore(slug=slug, score_type="severity_ad", raw=score, score=score, severity=sev, source="x")

        per_sample = [
            [ds("safety", 0.75, SeverityGrade.B)],
            [ds("safety", 0.0, SeverityGrade.D)],
        ]
        agg = aggregate_dimension_scores(per_sample)
        assert agg[0].severity is SeverityGrade.D

    def test_aggregate_dimension_scores_empty(self):
        assert aggregate_dimension_scores([]) == []
        assert aggregate_dimension_scores([[], []]) == []