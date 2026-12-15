"""漂移检测 + HITL/漂移生产接入的单元测试（离线，无服务端依赖）。"""

from agentportcore.evaluation import compute_baseline, detect_drift, langfuse_client


def test_compute_baseline_empty():
    assert compute_baseline([]) == (0.0, 0.0)


def test_compute_baseline_basic():
    mean, std = compute_baseline([0.8, 0.82, 0.79, 0.81, 0.8])
    assert abs(mean - 0.804) < 1e-9
    assert std > 0


def test_detect_drift_down():
    prior = [0.8, 0.81, 0.79, 0.8, 0.82]
    mean, std = compute_baseline(prior)
    recent = [0.4, 0.42, 0.41, 0.43, 0.4]
    result = detect_drift(recent, mean, std, metric="faithfulness")
    assert result.drifted is True
    assert result.direction == "down"
    assert result.metric == "faithfulness"
    assert result.z_score is not None and result.z_score < 0


def test_detect_drift_up():
    prior = [0.4, 0.41, 0.42, 0.4, 0.41]
    mean, std = compute_baseline(prior)
    recent = [0.9, 0.91, 0.89, 0.9, 0.92]
    result = detect_drift(recent, mean, std, metric="coherence")
    assert result.drifted is True
    assert result.direction == "up"


def test_detect_drift_none():
    prior = [0.8, 0.81, 0.79, 0.8, 0.82]
    mean, std = compute_baseline(prior)
    recent = [0.8, 0.81, 0.79, 0.8, 0.82]
    result = detect_drift(recent, mean, std, metric="relevancy")
    assert result.drifted is False
    assert result.direction == "none"


def test_detect_drift_insufficient_samples():
    result = detect_drift([0.4, 0.42], 0.8, 0.01, min_samples=5, metric="x")
    assert result.drifted is False
    assert result.sample_count == 2
    assert "insufficient" in result.reason


def test_detect_drift_empty_current():
    result = detect_drift([], 0.8, 0.01, metric="x")
    assert result.drifted is False
    assert result.z_score is None
    assert result.sample_count == 0


def test_detect_drift_zero_std_fallback():
    result = detect_drift([0.95, 0.96, 0.95, 0.94, 0.95], 0.8, 0.0, metric="x")
    assert result.drifted is True
    assert result.z_score is None


def test_drift_result_to_dict_roundtrip():
    result = detect_drift([0.4, 0.42, 0.41, 0.43, 0.4], 0.8, 0.01, metric="x")
    d = result.to_dict()
    assert d["metric"] == "x"
    assert d["drifted"] is True
    assert d["direction"] == "down"
    assert isinstance(d["z_score"], float)


def test_langfuse_client_degrades_without_config(monkeypatch):
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("AGENTPORTCORE_LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("AGENTPORTCORE_LANGFUSE_PUBLIC_KEY", raising=False)
    assert langfuse_client.langfuse_configured() is False
    assert langfuse_client.fetch_scores(name="x", limit=5) == []
    assert langfuse_client.ensure_annotation_queue("q", ["s"]) is None
    assert langfuse_client.enqueue_annotation("qid", "oid") is False
    assert langfuse_client.list_annotation_items("qid") == []
    assert langfuse_client.fetch_completed_annotations("qid") == []
    assert langfuse_client.check_drift("x", 0.8, 0.01) is None


def test_hitl_degrades_without_langfuse(monkeypatch):
    """HITL 软流程在 Langfuse 未配置时优雅降级：不抛异常、不影响门禁决策。

    原实现位于已删除的 eval.runner（enqueue_for_human_review / run_drift_check），
    新体系统一由 eval.hitl 承接（auto_enqueue / reflow），降级保障保持不变。
    Langfuse client 侧的降级由 test_langfuse_client_degrades_without_config 覆盖。
    """
    for key in (
        "LANGFUSE_BASE_URL",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_PUBLIC_KEY",
        "AGENTPORTCORE_LANGFUSE_SECRET_KEY",
        "AGENTPORTCORE_LANGFUSE_PUBLIC_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    langfuse_client.reset_client()

    from eval import hitl

    # 无凭证时解析队列优雅返回 None，不抛异常
    assert hitl.resolve_queue_id("nonexistent-queue") is None

    # auto_enqueue 在无平台时吞掉异常，返回降级结构（绝不影响门禁）
    class _EmptyResult:
        item_results: list = []
        experiment_url = None

    res = hitl.auto_enqueue(_EmptyResult(), {"hitl": {"enabled": True}}, "/tmp")
    assert isinstance(res, dict)
