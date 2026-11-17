from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agentportcore.engine.planning.execution_service import ExecutionService


def test_sanitize_pii_internal_partial_mask():
    text = "contact me at 13812345678"
    result = ExecutionService.sanitize_pii(text, tier="internal")
    assert "13812345678" not in result
    assert "***" in result


def test_sanitize_pii_external_hash():
    text = "contact me at 13812345678"
    result = ExecutionService.sanitize_pii(text, tier="external")
    assert "13812345678" not in result
    assert "[HASH:" in result


def test_sanitize_pii_empty_or_non_string():
    assert ExecutionService.sanitize_pii("") == ""
    assert ExecutionService.sanitize_pii(None) is None


def test_summarize_large_result_short_text_unchanged():
    text = "short result"
    assert ExecutionService.summarize_large_result(text, max_chars=100) == text


def test_summarize_large_result_truncates_long_text():
    text = "A" * 10000
    result = ExecutionService.summarize_large_result(text, max_chars=100)
    assert len(result) < len(text)
    assert "truncated" in result


def test_segment_plan_short_plan_returns_single():
    plan = {"tasks": [{"task_id": "t1", "depends_on": []}]}
    segments = ExecutionService.segment_plan(plan, max_steps=8)
    assert len(segments) == 1


def test_segment_plan_long_plan_splits_into_segments():
    tasks = [{"task_id": f"t{i}", "depends_on": []} for i in range(20)]
    plan = {"tasks": tasks}
    segments = ExecutionService.segment_plan(plan, max_steps=8)
    assert len(segments) > 1
    assert all("tasks" in seg for seg in segments)


def test_segment_plan_respects_dependencies():
    tasks = [
        {"task_id": "t1", "depends_on": []},
        {"task_id": "t2", "depends_on": ["t1"]},
        {"task_id": "t3", "depends_on": ["t2"]},
        {"task_id": "t4", "depends_on": ["t3"]},
    ]
    plan = {"tasks": tasks}
    segments = ExecutionService.segment_plan(plan, max_steps=2)
    assert len(segments) == 2
    seg1_ids = {t["task_id"] for t in segments[0]["tasks"]}
    seg2_ids = {t["task_id"] for t in segments[1]["tasks"]}
    assert seg1_ids == {"t1", "t2"}
    assert seg2_ids == {"t3", "t4"}


def test_segment_plan_cyclic_dependency_returns_original():
    tasks = [
        {"task_id": "t1", "depends_on": ["t3"]},
        {"task_id": "t2", "depends_on": ["t1"]},
        {"task_id": "t3", "depends_on": ["t2"]},
    ]
    plan = {"tasks": tasks}
    segments = ExecutionService.segment_plan(plan, max_steps=2)
    assert len(segments) == 1
    assert segments[0] is plan


def test_build_sends_with_skip_tasks():
    plan = {
        "tasks": [
            {"task_id": "t1", "depends_on": []},
            {"task_id": "t2", "depends_on": []},
        ]
    }
    sends = ExecutionService.build_sends(plan, skip_tasks={"t1"})
    assert len(sends) == 1


def test_build_sends_empty_plan():
    assert ExecutionService.build_sends({"tasks": []}) == []
    assert ExecutionService.build_sends([]) == []


def test_idempotency_key_stable():
    task = {"task_id": "t1", "description": "do thing", "agent_slug": "a", "depends_on": []}
    k1 = ExecutionService._idempotency_key("t1", task, {})
    k2 = ExecutionService._idempotency_key("t1", task, {})
    assert k1 == k2


def test_idempotency_key_differs_on_input():
    task = {"task_id": "t1", "description": "do thing", "agent_slug": "a", "depends_on": []}
    k1 = ExecutionService._idempotency_key("t1", task, {})
    task2 = dict(task, description="other thing")
    k2 = ExecutionService._idempotency_key("t1", task2, {})
    assert k1 != k2


@pytest.mark.asyncio
async def test_rate_limit_blocks_after_exceeding_qps():
    svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 2})
    results = []
    for _ in range(5):
        results.append(await svc._check_rate_limit("tenantA", has_redis=False))
    assert sum(1 for r in results if r) >= 3


@pytest.mark.asyncio
async def test_rate_limit_disabled_allows_all():
    svc = ExecutionService(rate_limit_config={"enabled": False, "default_qps": 1})
    results = [await svc._check_rate_limit("t", has_redis=False) for _ in range(10)]
    assert all(r is False for r in results)


@pytest.mark.asyncio
async def test_rate_limit_per_tenant_isolation():
    svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 1})
    await svc._check_rate_limit("t1", has_redis=False)
    blocked_t1 = await svc._check_rate_limit("t1", has_redis=False)
    allowed_t2 = await svc._check_rate_limit("t2", has_redis=False)
    assert blocked_t1 is True
    assert allowed_t2 is False


@pytest.mark.asyncio
async def test_execute_task_circuit_breaker_open_skips():
    svc = ExecutionService()
    task = {"task_id": "t1", "agent_slug": "broken"}
    with patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock) as cb:
        cb.return_value = False
        result = await svc.execute_task(task=task, query="q")
    assert "circuit breaker" in str(result.get("t1", ""))


def test_default_rate_limit_config():
    svc = ExecutionService()
    assert svc._rate_limit_config["enabled"] is True
    assert svc._rate_limit_config["default_qps"] == 10


@pytest.mark.asyncio
async def test_hard_timeout_returns_error_when_agent_slow():
    svc = ExecutionService(
        hard_timeout_seconds=0.1,
        retry_config={"max_attempts": 1, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
    )

    class SlowGraph:
        async def ainvoke(self, *args, **kwargs):
            await asyncio.sleep(0.5)
            return {"messages": []}

    class SlowFactory:
        async def create(self, *args, **kwargs):
            return SlowGraph()

    with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock) as get_factory, \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_failure", new_callable=AsyncMock):
        get_factory.return_value = SlowFactory()
        result = await svc.execute_task(
            task={"task_id": "t_slow", "agent_slug": "slow_agent", "description": "slow task"},
            query="q",
        )

    assert "t_slow" in result
    assert "[error]" in str(result["t_slow"]) or "Timeout" in str(result["t_slow"])


def test_hard_timeout_config_loaded_from_dict():
    svc = ExecutionService(hard_timeout_seconds=30)
    assert svc._hard_timeout_seconds == 30


@pytest.mark.asyncio
async def test_retry_transient_error_succeeds_after_retry():
    svc = ExecutionService(
        retry_config={"max_attempts": 3, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
    )

    call_count = {"n": 0}

    class FlakyGraph:
        async def ainvoke(self, *args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] < 2:
                raise RuntimeError("transient connection error")
            from langchain_core.messages import AIMessage

            return {"messages": [AIMessage(content="ok")]}

    class FlakyFactory:
        async def create(self, *args, **kwargs):
            return FlakyGraph()

    with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock) as get_factory, \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_success", new_callable=AsyncMock):
        get_factory.return_value = FlakyFactory()
        result = await svc.execute_task(
            task={"task_id": "t_flaky", "agent_slug": "flaky", "description": "flaky"},
            query="q",
        )

    assert "ok" in str(result.get("t_flaky", ""))
    assert call_count["n"] == 2


@pytest.mark.asyncio
async def test_execute_task_cache_exceptions_swallowed():
    svc = ExecutionService(
        retry_config={"max_attempts": 1, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
    )

    class OkGraph:
        async def ainvoke(self, *args, **kwargs):
            from langchain_core.messages import AIMessage
            return {"messages": [AIMessage(content="done")]}

    class OkFactory:
        async def create(self, *args, **kwargs):
            return OkGraph()

    failing_client = MagicMock()
    failing_client.delete = AsyncMock(side_effect=RuntimeError("delete failed"))

    with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock) as get_factory, \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_success", new_callable=AsyncMock), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock, side_effect=RuntimeError("set failed")), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock, return_value=failing_client):
        get_factory.return_value = OkFactory()
        result = await svc.execute_task(
            task={"task_id": "t_cache", "agent_slug": "ok", "description": "ok"},
            query="q",
        )

    assert "done" in str(result.get("t_cache", ""))


@pytest.mark.asyncio
async def test_permanent_error_not_retried():
    svc = ExecutionService(
        retry_config={"max_attempts": 3, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
    )

    call_count = {"n": 0}

    class PermGraph:
        async def ainvoke(self, *args, **kwargs):
            call_count["n"] += 1
            raise ValueError("permission denied: forbidden action")

    class PermFactory:
        async def create(self, *args, **kwargs):
            return PermGraph()

    with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock) as get_factory, \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_failure", new_callable=AsyncMock):
        get_factory.return_value = PermFactory()
        result = await svc.execute_task(
            task={"task_id": "t_perm", "agent_slug": "perm", "description": "perm"},
            query="q",
        )

    assert call_count["n"] == 1
    assert "permission denied" in str(result.get("t_perm", "")).lower()


@pytest.mark.asyncio
async def test_exhaust_retries_returns_error():
    svc = ExecutionService(
        retry_config={"max_attempts": 2, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
    )

    call_count = {"n": 0}

    class AlwaysFailGraph:
        async def ainvoke(self, *args, **kwargs):
            call_count["n"] += 1
            raise RuntimeError("transient error keeps happening")

    class FailFactory:
        async def create(self, *args, **kwargs):
            return AlwaysFailGraph()

    with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock) as get_factory, \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
         patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_failure", new_callable=AsyncMock):
        get_factory.return_value = FailFactory()
        result = await svc.execute_task(
            task={"task_id": "t_fail", "agent_slug": "fail", "description": "fail"},
            query="q",
        )

    assert call_count["n"] == 2
    assert "[error]" in str(result.get("t_fail", ""))


class TestBuildTaskPrompt:
    def test_basic_prompt(self):
        task = {"task_id": "t1", "description": "do work"}
        prompt = ExecutionService._build_task_prompt(task, {}, "original query")
        assert "t1" in prompt
        assert "do work" in prompt
        assert "original query" in prompt

    def test_with_expected_output(self):
        task = {"task_id": "t1", "description": "do work", "expected_output": "a report"}
        prompt = ExecutionService._build_task_prompt(task, {}, "")
        assert "期望产出: a report" in prompt

    def test_with_dependency_results(self):
        task = {"task_id": "t2", "description": "consume", "depends_on": ["t1"]}
        dep_results = {"t1": "result from t1"}
        prompt = ExecutionService._build_task_prompt(task, dep_results, "")
        assert "result from t1" in prompt

    def test_long_dependency_result_truncated(self):
        task = {"task_id": "t2", "description": "consume", "depends_on": ["t1"]}
        long_result = "x" * 3000
        dep_results = {"t1": long_result}
        prompt = ExecutionService._build_task_prompt(task, dep_results, "")
        assert "truncated" in prompt
        assert "x" * 3000 not in prompt

    def test_no_dependency_results_when_deps_empty(self):
        task = {"task_id": "t1", "description": "work"}
        prompt = ExecutionService._build_task_prompt(task, {"t1": "should not appear"}, "")
        assert "依赖任务结果" not in prompt


class TestExtractText:
    def test_string_result(self):
        assert ExecutionService._extract_text("hello") == "hello"

    def test_dict_with_messages(self):
        msg = MagicMock()
        msg.content = "message content"
        result = {"messages": [msg]}
        assert ExecutionService._extract_text(result) == "message content"

    def test_dict_with_messages_list_content(self):
        msg = MagicMock()
        msg.content = [{"type": "text", "text": "hello"}, {"type": "text", "text": "world"}]
        result = {"messages": [msg]}
        assert ExecutionService._extract_text(result) == "hello\nworld"

    def test_dict_with_final_answer(self):
        result = {"final_answer": "the answer"}
        assert ExecutionService._extract_text(result) == "the answer"

    def test_dict_with_output_key(self):
        result = {"output": "output value"}
        assert ExecutionService._extract_text(result) == "output value"

    def test_dict_fallback_json(self):
        result = {"key": "value"}
        text = ExecutionService._extract_text(result)
        assert "key" in text and "value" in text

    def test_object_with_content(self):
        obj = MagicMock()
        obj.content = "object content"
        assert ExecutionService._extract_text(obj) == "object content"

    def test_plain_object_str(self):
        obj = object()
        text = ExecutionService._extract_text(obj)
        assert text == str(obj)


class TestSleepBackoff:
    @pytest.mark.asyncio
    async def test_backoff_delay(self):
        with patch("agentportcore.engine.planning.execution_service.asyncio.sleep") as mock_sleep:
            await ExecutionService._sleep_backoff(attempt=1, base_delay=0.1, max_delay=1.0, use_jitter=False)
            mock_sleep.assert_called_once_with(0.1)

    @pytest.mark.asyncio
    async def test_backoff_exponential(self):
        with patch("agentportcore.engine.planning.execution_service.asyncio.sleep") as mock_sleep:
            await ExecutionService._sleep_backoff(attempt=3, base_delay=0.1, max_delay=10.0, use_jitter=False)
            mock_sleep.assert_called_once_with(0.4)

    @pytest.mark.asyncio
    async def test_backoff_capped_at_max(self):
        with patch("agentportcore.engine.planning.execution_service.asyncio.sleep") as mock_sleep:
            await ExecutionService._sleep_backoff(attempt=10, base_delay=1.0, max_delay=5.0, use_jitter=False)
            mock_sleep.assert_called_once_with(5.0)

    @pytest.mark.asyncio
    async def test_backoff_with_jitter(self):
        with patch("agentportcore.engine.planning.execution_service.asyncio.sleep") as mock_sleep, \
             patch("agentportcore.engine.planning.execution_service.random.random", return_value=0.0):
            await ExecutionService._sleep_backoff(attempt=1, base_delay=1.0, max_delay=10.0, use_jitter=True)
            delay = mock_sleep.call_args[0][0]
            assert 0.5 <= delay <= 1.0


class TestRateLimitLocalFallback:
    @pytest.mark.asyncio
    async def test_local_rate_limit_blocks_after_exceeding(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 2})
        results = []
        for _ in range(4):
            blocked = await svc._check_rate_limit("tenant1", has_redis=False)
            results.append(blocked)
        assert results[0] is False
        assert results[1] is False
        assert results[2] is True

    @pytest.mark.asyncio
    async def test_local_rate_limit_per_tenant_isolation(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 1})
        assert await svc._check_rate_limit("tenant_a", has_redis=False) is False
        assert await svc._check_rate_limit("tenant_a", has_redis=False) is True
        assert await svc._check_rate_limit("tenant_b", has_redis=False) is False

    @pytest.mark.asyncio
    async def test_rate_limit_disabled(self):
        svc = ExecutionService(rate_limit_config={"enabled": False})
        assert await svc._check_rate_limit("t1", has_redis=False) is False

    @pytest.mark.asyncio
    async def test_rate_limit_zero_qps(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 0})
        assert await svc._check_rate_limit("t1", has_redis=False) is False

    @pytest.mark.asyncio
    async def test_local_rate_limit_resets_after_window(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 2})
        assert await svc._check_rate_limit("t1", has_redis=False) is False
        assert await svc._check_rate_limit("t1", has_redis=False) is False
        svc._local_rate_buckets["t1"] = (0.0, 99)
        assert await svc._check_rate_limit("t1", has_redis=False) is False


class TestWrapToolIdempotency:
    @pytest.fixture(autouse=True)
    def mock_cache(self):
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock) as mock_get, \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock) as mock_set:
            mock_get.return_value = None
            self.mock_get = mock_get
            self.mock_set = mock_set
            yield

    @pytest.mark.asyncio
    async def test_tool_with_coroutine(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="result")
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({"arg": "val"})
        assert result == "result"

    @pytest.mark.asyncio
    async def test_tool_with_func(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = None
        tool.func = MagicMock(return_value="func_result")
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({"arg": "val"})
        assert result == "func_result"

    @pytest.mark.asyncio
    async def test_tool_with_ainvoke(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = None
        tool.func = None
        tool.ainvoke = AsyncMock(return_value="ainvoke_result")
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({"arg": "val"})
        assert result == "ainvoke_result"

    @pytest.mark.asyncio
    async def test_tool_string_result_sanitized(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="call 13812345678")
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({})
        assert "13812345678" not in result

    @pytest.mark.asyncio
    async def test_tool_long_result_truncated(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="x" * 9000)
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({})
        assert "TRUNCATED" in result
        assert len(result) < 9000

    @pytest.mark.asyncio
    async def test_tool_idempotency_cache_hit(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="cached_result")
        self.mock_get.return_value = "cached_value"
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({"arg": "val"})
        assert result == "cached_value"
        tool.coroutine.assert_not_called()
        self.mock_set.assert_not_called()

    @pytest.mark.asyncio
    async def test_tool_idempotency_cache_set_after_exec(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="fresh_result")
        self.mock_get.return_value = None
        wrapped = ExecutionService._wrap_single_tool(tool)
        result = await wrapped.ainvoke({"arg": "val"})
        assert result == "fresh_result"
        self.mock_set.assert_called_once()


class TestLoadConfigFallback:
    def test_load_pii_patterns_default_when_pg_fails(self):
        import sys

        from agentportcore.engine.planning.execution_service import _load_pii_patterns

        saved = sys.modules.pop("agentportcore.engine.config.settings", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.config.settings": None}):
                patterns = _load_pii_patterns()
            assert len(patterns) >= 5
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.config.settings"] = saved

    def test_load_pii_patterns_from_pg(self):
        from agentportcore.engine.planning.execution_service import _load_pii_patterns

        fake_cur = MagicMock()
        fake_cur.__enter__.return_value = fake_cur
        fake_cur.fetchone = MagicMock(return_value=({"phone": r"\d{11}", "bad": "[invalid"},))
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock(return_value=fake_cur)
        fake_settings = MagicMock()
        fake_settings.database_url = "postgresql://localhost/db"

        with patch("agentportcore.engine.config.settings.get_settings", return_value=fake_settings), \
             patch("agentportcore.engine.infrastructure.postgres.connection.psycopg_connect", return_value=fake_conn):
            patterns = _load_pii_patterns()
        assert len(patterns) == 1

    def test_load_pii_patterns_skips_non_string_or_empty(self):
        from agentportcore.engine.planning.execution_service import _load_pii_patterns

        fake_cur = MagicMock()
        fake_cur.__enter__.return_value = fake_cur
        fake_cur.fetchone = MagicMock(return_value=({"phone": r"\d{11}", "empty": "", "num": 123},))
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock(return_value=fake_cur)
        fake_settings = MagicMock()
        fake_settings.database_url = "postgresql://localhost/db"

        with patch("agentportcore.engine.config.settings.get_settings", return_value=fake_settings), \
             patch("agentportcore.engine.infrastructure.postgres.connection.psycopg_connect", return_value=fake_conn):
            patterns = _load_pii_patterns()
        assert len(patterns) == 1

    def test_load_tool_execution_config_fallback(self):
        import sys

        from agentportcore.engine.planning.execution_service import _load_tool_execution_config

        saved = sys.modules.pop("agentportcore.engine.config.settings", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.config.settings": None}):
                cfg = _load_tool_execution_config()
            assert cfg["max_concurrent"] == 10
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.config.settings"] = saved

    def test_load_resilience_failure_prediction_config_fallback(self):
        import sys

        from agentportcore.engine.planning.execution_service import _load_resilience_failure_prediction_config

        saved = sys.modules.pop("agentportcore.engine.config.settings", None)
        try:
            with patch.dict("sys.modules", {"agentportcore.engine.config.settings": None}):
                cfg = _load_resilience_failure_prediction_config()
            assert cfg == {}
        finally:
            if saved is not None:
                sys.modules["agentportcore.engine.config.settings"] = saved


class TestGetAgentFactory:
    @pytest.mark.asyncio
    async def test_returns_provided_factory(self):
        factory = MagicMock()
        svc = ExecutionService(agent_factory=factory)
        result = await svc._get_agent_factory()
        assert result is factory

    @pytest.mark.asyncio
    async def test_creates_agentfactory_when_none(self):
        svc = ExecutionService(agent_factory=None)
        fake_factory = MagicMock()
        with patch("agentportcore.engine.config_loader.AgentFactory", return_value=fake_factory) as mock_af:
            result = await svc._get_agent_factory()
        mock_af.assert_called_once()
        assert result is fake_factory


class TestBuildSendsEdgeCases:
    def test_non_dict_non_list_returns_empty(self):
        assert ExecutionService.build_sends(123) == []
        assert ExecutionService.build_sends(None) == []

    def test_task_without_model_dump(self):
        plan = {"tasks": [{"task_id": "t1", "depends_on": []}]}
        sends = ExecutionService.build_sends(plan)
        assert len(sends) == 1

    def test_skip_task_without_id(self):
        plan = {"tasks": [{"depends_on": []}]}
        sends = ExecutionService.build_sends(plan, skip_tasks={"x"})
        assert len(sends) == 1


class TestWrapTools:
    def test_empty_tools_returns_empty(self):
        assert ExecutionService.wrap_tools([]) == []

    def test_wrap_failure_returns_original(self):
        bad_tool = MagicMock()
        bad_tool.name = "bad"
        with patch("agentportcore.engine.planning.execution_service.ExecutionService._wrap_single_tool", side_effect=RuntimeError("fail")):
            result = ExecutionService.wrap_tools([bad_tool])
        assert result == [bad_tool]


class TestPartialMask:
    def test_short_uses_replacement(self):
        result = ExecutionService._partial_mask("ab", "[X]")
        assert result == "[X]"

    def test_long_masks_middle(self):
        result = ExecutionService._partial_mask("13812345678", "[PHONE]")
        assert "***" in result
        assert "13812345678" not in result


class TestSummarizeLargeResult:
    def test_non_string_returns_unchanged(self):
        assert ExecutionService.summarize_large_result(123) == 123
        assert ExecutionService.summarize_large_result(None) is None


class TestExecuteTaskRateLimit:
    @pytest.mark.asyncio
    async def test_rate_limit_exceeded_skips(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a"}
        with patch.object(svc, "_check_rate_limit", new_callable=AsyncMock) as mock_rl:
            mock_rl.return_value = True
            result = await svc.execute_task(task=task, query="q")
        assert "rate limit" in str(result.get("t1", "")).lower()


class TestExecuteTaskFailurePrediction:
    @pytest.mark.asyncio
    async def test_high_risk_uses_cached_result(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a", "description": "d"}
        predictor = MagicMock()
        predictor.assess_risk.return_value = {"high_risk": True, "risk_score": 0.9, "preemptive_action": "pre_use_cached_or_degrade"}
        cached_result = {"t1": "cached"}

        with patch("agentportcore.engine.planning.failure_prediction.get_failure_predictor", return_value=predictor), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = cached_result
            result = await svc.execute_task(task=task, query="q")
        assert result == cached_result


class TestExecuteTaskCacheHit:
    @pytest.mark.asyncio
    async def test_idempotency_cache_hit_returns_cached(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a", "description": "d"}
        cached = {"t1": "from_cache"}

        with patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=cached):
            result = await svc.execute_task(task=task, query="q")
        assert result == cached


class TestExecuteTaskAgentFactoryFailure:
    @pytest.mark.asyncio
    async def test_agent_factory_create_failure(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a", "description": "d"}
        with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock, side_effect=RuntimeError("factory down")), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_failure", new_callable=AsyncMock) as mock_rec:
            result = await svc.execute_task(task=task, query="q")
        assert "[error]" in str(result.get("t1", ""))
        mock_rec.assert_called_once()


class TestExecuteTaskNoRedis:
    @pytest.mark.asyncio
    async def test_executes_without_redis(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a", "description": "d"}

        class OkGraph:
            async def ainvoke(self, *args, **kwargs):
                from langchain_core.messages import AIMessage
                return {"messages": [AIMessage(content="done")]}

        class OkFactory:
            async def create(self, *args, **kwargs):
                return OkGraph()

        import sys
        with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock, return_value=OkFactory()), \
             patch.dict("sys.modules", {"agentportcore.engine.infrastructure.cache.redis_cache": None}):
            result = await svc.execute_task(task=task, query="q")
        assert "done" in str(result.get("t1", ""))


class TestRateLimitRedis:
    @pytest.mark.asyncio
    async def test_redis_rate_limit_pipeline(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 2})
        pipe = MagicMock()
        pipe.execute = AsyncMock(return_value=(1, True))
        fake_client = MagicMock()
        fake_client.pipeline = MagicMock(return_value=pipe)
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock, return_value=fake_client):
            blocked = await svc._check_rate_limit("t1", has_redis=True)
        assert blocked is False

    @pytest.mark.asyncio
    async def test_redis_rate_limit_blocks(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 2})
        pipe = MagicMock()
        pipe.execute = AsyncMock(return_value=(5, True))
        fake_client = MagicMock()
        fake_client.pipeline = MagicMock(return_value=pipe)
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock, return_value=fake_client):
            blocked = await svc._check_rate_limit("t1", has_redis=True)
        assert blocked is True

    @pytest.mark.asyncio
    async def test_redis_rate_limit_failure_falls_back_local(self):
        svc = ExecutionService(rate_limit_config={"enabled": True, "default_qps": 1})
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.get_redis", new_callable=AsyncMock, side_effect=RuntimeError("redis down")):
            r1 = await svc._check_rate_limit("t1", has_redis=True)
            r2 = await svc._check_rate_limit("t1", has_redis=True)
        assert r1 is False
        assert r2 is True


class TestFromConfig:
    def test_from_config_loads_pg_config(self):
        fake_cur = MagicMock()
        fake_cur.__enter__.return_value = fake_cur
        fake_cur.fetchall = MagicMock(return_value=[("max_concurrent", 5), ("retry", {"max_attempts": 2})])
        fake_conn = MagicMock()
        fake_conn.cursor = MagicMock(return_value=fake_cur)
        fake_settings = MagicMock()
        fake_settings.database_url = "postgresql://localhost/db"

        fp_cur = MagicMock()
        fp_cur.__enter__.return_value = fp_cur
        fp_cur.fetchone = MagicMock(return_value=("failure_prediction", {"enabled": True}))
        fp_conn = MagicMock()
        fp_conn.cursor = MagicMock(return_value=fp_cur)

        def fake_connect(dsn):
            return fake_conn

        with patch("agentportcore.engine.config.settings.get_settings", return_value=fake_settings), \
             patch("agentportcore.engine.infrastructure.postgres.connection.psycopg_connect", side_effect=[fake_conn, fp_conn]):
            svc = ExecutionService.from_config()
        assert svc._result_max_chars == 8000


class TestWrapSingleToolEdgeCases:
    @pytest.mark.asyncio
    async def test_redis_import_fallback(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="ok")
        with patch.dict("sys.modules", {"agentportcore.engine.infrastructure.cache.redis_cache": None}):
            wrapped = ExecutionService._wrap_single_tool(tool)
            result = await wrapped.ainvoke({})
        assert result == "ok"

    @pytest.mark.asyncio
    async def test_cache_get_exception_continues(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="ok")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, side_effect=RuntimeError("cache err")), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock):
            wrapped = ExecutionService._wrap_single_tool(tool)
            result = await wrapped.ainvoke({})
        assert result == "ok"

    @pytest.mark.asyncio
    async def test_tool_invoke_path(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = None
        tool.func = None
        del tool.ainvoke
        tool.invoke = MagicMock(return_value="invoke_result")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock):
            wrapped = ExecutionService._wrap_single_tool(tool)
            result = await wrapped.ainvoke({"arg": "val"})
        assert result == "invoke_result"

    @pytest.mark.asyncio
    async def test_cache_set_exception_swallowed(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="ok")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock, side_effect=RuntimeError("set err")):
            wrapped = ExecutionService._wrap_single_tool(tool)
            result = await wrapped.ainvoke({})
        assert result == "ok"

    def test_run_sync_path_without_loop(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="sync_ok")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock):
            wrapped = ExecutionService._wrap_single_tool(tool)
            result = wrapped.invoke({})
        assert result == "sync_ok"

    @pytest.mark.asyncio
    async def test_run_sync_path_with_running_loop(self):
        tool = MagicMock(args_schema=None)
        tool.name = "test_tool"
        tool.coroutine = AsyncMock(return_value="async_loop_ok")
        with patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock):
            wrapped = ExecutionService._wrap_single_tool(tool)
            task = wrapped.invoke({})
            result = await task
        assert result == "async_loop_ok"


class TestExecuteTaskExceptions:
    @pytest.mark.asyncio
    async def test_failure_prediction_exception_continues(self):
        svc = ExecutionService()
        task = {"task_id": "t1", "agent_slug": "a", "description": "d"}

        class OkGraph:
            async def ainvoke(self, *args, **kwargs):
                from langchain_core.messages import AIMessage
                return {"messages": [AIMessage(content="done")]}

        class OkFactory:
            async def create(self, *args, **kwargs):
                return OkGraph()

        with patch("agentportcore.engine.planning.failure_prediction.get_failure_predictor", side_effect=RuntimeError("pred err")), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_success", new_callable=AsyncMock), \
             patch.object(svc, "_get_agent_factory", new_callable=AsyncMock, return_value=OkFactory()):
            result = await svc.execute_task(task=task, query="q")
        assert "done" in str(result.get("t1", ""))

    @pytest.mark.asyncio
    async def test_timeout_retries_then_fails(self):
        svc = ExecutionService(
            hard_timeout_seconds=0.05,
            retry_config={"max_attempts": 2, "base_delay_seconds": 0, "max_delay_seconds": 0, "jitter": False},
        )

        class SlowGraph:
            async def ainvoke(self, *args, **kwargs):
                await asyncio.sleep(0.2)
                return {"messages": []}

        class SlowFactory:
            async def create(self, *args, **kwargs):
                return SlowGraph()

        with patch.object(svc, "_get_agent_factory", new_callable=AsyncMock, return_value=SlowFactory()), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_check", new_callable=AsyncMock, return_value=True), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_get", new_callable=AsyncMock, return_value=None), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.cache_set", new_callable=AsyncMock), \
             patch("agentportcore.engine.infrastructure.cache.redis_cache.circuit_breaker_record_failure", new_callable=AsyncMock):
            result = await svc.execute_task(task={"task_id": "t1", "agent_slug": "a", "description": "d"}, query="q")
        assert "[error]" in str(result.get("t1", "")) or "Timeout" in str(result.get("t1", ""))