import pytest
from agentportcore.engine.domain.stable import TokenBudget
from agentportcore.engine.domain.stable.services.token_governor import TokenGovernor


@pytest.fixture
def governor():
    return TokenGovernor(default_budget=10000)


class TestTokenBudget:
    def test_must_provide_total(self):
        b = TokenBudget(total=100000)
        assert b.total == 100000
        assert b.remaining == 100000
        assert b.used == 0

    def test_custom_total(self):
        b = TokenBudget(total=50000)
        assert b.total == 50000

    def test_consume(self):
        b = TokenBudget(total=10000)
        actual = b.consume("llm_call", 100)
        assert actual == 100
        assert b.remaining == 9900
        assert b.used == 100
        assert b.category_used["llm_call"] == 100

    def test_consume_multiple_categories(self):
        b = TokenBudget(total=100000)
        b.consume("llm_call", 7000)
        b.consume("knowledge_retrieve", 1500)
        b.consume("mcp_tool", 1500)
        assert b.remaining == 90000
        assert b.used == 10000

    def test_would_exceed_total(self):
        b = TokenBudget(total=100000)
        assert b.would_exceed("llm_call", 50000) is False
        assert b.would_exceed("llm_call", 80000) is True

    def test_would_exceed_category_ratio(self):
        b = TokenBudget(total=10000)
        assert b.category_budget("llm_call") == 7000
        assert b.would_exceed("llm_call", 8000) is True
        assert b.would_exceed("knowledge_retrieve", 1600) is True
        assert b.would_exceed("mcp_tool", 1600) is True

    def test_is_exhausted(self):
        b = TokenBudget(total=100000)
        assert b.is_exhausted() is False
        b.consume("llm_call", 70000)
        b.consume("knowledge_retrieve", 15000)
        b.consume("mcp_tool", 15000)
        assert b.is_exhausted() is True

    def test_consume_capped_by_category_ratio(self):
        b = TokenBudget(total=10000)
        actual = b.consume("llm_call", 8000)
        assert actual == 7000
        assert b.category_used["llm_call"] == 7000


class TestTokenGovernor:
    def test_create_budget(self, governor):
        budget = governor.create_budget("run-001")
        assert budget is not None
        assert budget.total == 10000

    def test_create_budget_with_custom_total(self, governor):
        budget = governor.create_budget("run-002", total=50000)
        assert budget.total == 50000

    def test_get_budget_missing(self, governor):
        assert governor.get_budget("nonexistent") is None

    @pytest.mark.asyncio
    async def test_check_and_consume_ok(self, governor):
        ok, actual = await governor.check_and_consume("run-003", "llm_call", 100)
        assert ok is True
        assert actual == 100
        budget = governor.get_budget("run-003")
        assert budget.remaining == 9900

    @pytest.mark.asyncio
    async def test_check_and_consume_reject(self, governor):
        ok, _ = await governor.check_and_consume("run-004", "llm_call", 6000)
        assert ok is True
        ok2, actual2 = await governor.check_and_consume("run-004", "llm_call", 2000)
        assert ok2 is False
        assert actual2 == 0

    @pytest.mark.asyncio
    async def test_auto_create_budget(self, governor):
        ok, _ = await governor.check_and_consume("auto-run", "llm_call", 50)
        assert ok is True
        assert governor.get_budget("auto-run") is not None
