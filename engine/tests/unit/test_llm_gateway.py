from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentportcore.engine.planning.llm_gateway import LLMGateway, _StructuredFallback


@pytest.fixture(autouse=True)
def reset_singleton():
    LLMGateway._instance = None
    yield
    LLMGateway._instance = None


def _fake_provider_cfg(api_key: str = "sk-test", base_url: str = "https://api.test.com", model: str = "test-model"):
    cfg = MagicMock()
    cfg.model = model
    cfg.base_url = base_url
    cfg.get_plain_api_key.return_value = api_key
    return cfg


class TestLLMGatewaySingleton:
    def test_singleton(self):
        g1 = LLMGateway()
        g2 = LLMGateway()
        assert g1 is g2

    def test_cache_initialized_once(self):
        g = LLMGateway()
        assert g._cache == {}


class TestGetChatModel:
    @patch("agentportcore.engine.config.settings.get_settings")
    def test_returns_cached_model(self, mock_settings):
        mock_settings.return_value.llm_providers = {"openai": _fake_provider_cfg()}
        mock_settings.return_value.default_llm_provider = "openai"
        mock_settings.return_value.default_llm_model = "test-model"
        mock_settings.return_value.default_llm_temperature = 0.7
        mock_settings.return_value.default_llm_max_tokens = 1024

        g = LLMGateway()
        with patch.object(g, "_create_model", return_value="model_obj") as mock_create:
            m1 = g.get_chat_model(provider="openai", model="test-model")
            m2 = g.get_chat_model(provider="openai", model="test-model")
            assert m1 == m2 == "model_obj"
            assert mock_create.call_count == 1

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_unknown_provider_raises(self, mock_settings):
        mock_settings.return_value.llm_providers = {}
        mock_settings.return_value.default_llm_provider = "unknown"
        g = LLMGateway()
        with pytest.raises(ValueError, match="not configured"):
            g.get_chat_model(provider="unknown")

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_default_params_from_settings(self, mock_settings):
        mock_settings.return_value.llm_providers = {"openai": _fake_provider_cfg(model=None)}
        mock_settings.return_value.default_llm_provider = "openai"
        mock_settings.return_value.default_llm_model = "default-model"
        mock_settings.return_value.default_llm_temperature = 0.7
        mock_settings.return_value.default_llm_max_tokens = 1024

        g = LLMGateway()
        with patch.object(g, "_create_model") as mock_create:
            g.get_chat_model()
            kwargs = mock_create.call_args[0][1]
            assert kwargs["model"] == "default-model"
            assert kwargs["temperature"] == 0.7
            assert kwargs["max_tokens"] == 1024

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_custom_params_override(self, mock_settings):
        mock_settings.return_value.llm_providers = {"openai": _fake_provider_cfg()}
        mock_settings.return_value.default_llm_provider = "openai"
        mock_settings.return_value.default_llm_model = "default-model"
        mock_settings.return_value.default_llm_temperature = 0.7
        mock_settings.return_value.default_llm_max_tokens = 1024

        g = LLMGateway()
        with patch.object(g, "_create_model") as mock_create:
            g.get_chat_model(temperature=0.1, max_tokens=512, model="custom")
            kwargs = mock_create.call_args[0][1]
            assert kwargs["model"] == "custom"
            assert kwargs["temperature"] == 0.1
            assert kwargs["max_tokens"] == 512

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_api_key_and_base_url_passed(self, mock_settings):
        mock_settings.return_value.llm_providers = {
            "openai": _fake_provider_cfg(api_key="sk-abc", base_url="https://custom.com")
        }
        mock_settings.return_value.default_llm_provider = "openai"
        mock_settings.return_value.default_llm_model = "m"
        mock_settings.return_value.default_llm_temperature = 0.7
        mock_settings.return_value.default_llm_max_tokens = 1024

        g = LLMGateway()
        with patch.object(g, "_create_model") as mock_create:
            g.get_chat_model()
            kwargs = mock_create.call_args[0][1]
            assert kwargs["api_key"] == "sk-abc"
            assert kwargs["base_url"] == "https://custom.com"

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_empty_api_key_not_passed(self, mock_settings):
        mock_settings.return_value.llm_providers = {
            "openai": _fake_provider_cfg(api_key="", base_url="")
        }
        mock_settings.return_value.default_llm_provider = "openai"
        mock_settings.return_value.default_llm_model = "m"
        mock_settings.return_value.default_llm_temperature = 0.7
        mock_settings.return_value.default_llm_max_tokens = 1024

        g = LLMGateway()
        with patch.object(g, "_create_model") as mock_create:
            g.get_chat_model()
            kwargs = mock_create.call_args[0][1]
            assert "api_key" not in kwargs
            assert "base_url" not in kwargs


class TestBudgetDegradation:
    @patch("agentportcore.engine.config.settings.get_settings")
    def test_no_run_id_no_degradation(self, mock_settings):
        g = LLMGateway()
        assert g._maybe_degrade_model_for_budget(None, "openai", "gpt-4o") == "gpt-4o"

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_low_usage_no_degradation(self, mock_settings):
        g = LLMGateway()
        with patch("agentportcore.engine.infrastructure.audit.token_budget.token_budget_manager") as mock_mgr:
            budget = MagicMock()
            budget.limit = 1000
            budget.used = 100
            mock_mgr.get_budget.return_value = budget
            result = g._maybe_degrade_model_for_budget("run1", "openai", "gpt-4o")
            assert result == "gpt-4o"

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_high_usage_degrades(self, mock_settings):
        g = LLMGateway()
        with patch("agentportcore.engine.infrastructure.audit.token_budget.token_budget_manager") as mock_mgr:
            budget = MagicMock()
            budget.limit = 1000
            budget.used = 900
            mock_mgr.get_budget.return_value = budget
            result = g._maybe_degrade_model_for_budget("run1", "openai", "gpt-4o")
            assert result == "gpt-4o-mini"

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_no_budget_no_degradation(self, mock_settings):
        g = LLMGateway()
        with patch("agentportcore.engine.infrastructure.audit.token_budget.token_budget_manager") as mock_mgr:
            mock_mgr.get_budget.return_value = None
            result = g._maybe_degrade_model_for_budget("run1", "openai", "gpt-4o")
            assert result == "gpt-4o"

    @patch("agentportcore.engine.config.settings.get_settings")
    def test_zero_limit_no_degradation(self, mock_settings):
        g = LLMGateway()
        with patch("agentportcore.engine.infrastructure.audit.token_budget.token_budget_manager") as mock_mgr:
            budget = MagicMock()
            budget.limit = 0
            budget.used = 0
            mock_mgr.get_budget.return_value = budget
            result = g._maybe_degrade_model_for_budget("run1", "openai", "gpt-4o")
            assert result == "gpt-4o"


class TestStructured:
    def test_force_json_object_returns_fallback(self):
        g = LLMGateway()
        mock_llm = MagicMock()
        mock_llm.bind.return_value = "bound_llm"
        result = g.structured(mock_llm, dict, force_json_object=True)
        assert isinstance(result, _StructuredFallback)
        mock_llm.bind.assert_called_once_with(response_format={"type": "json_object"})

    def test_no_force_uses_with_structured_output(self):
        g = LLMGateway()
        mock_llm = MagicMock()
        mock_llm.with_structured_output.return_value = "structured"
        result = g.structured(mock_llm, dict, force_json_object=False)
        assert result == "structured"

    def test_no_force_fallback_on_exception(self):
        g = LLMGateway()
        mock_llm = MagicMock()
        mock_llm.with_structured_output.side_effect = RuntimeError("not supported")
        mock_llm.bind.return_value = "bound_llm"
        result = g.structured(mock_llm, dict, force_json_object=False)
        assert isinstance(result, _StructuredFallback)


class TestStructuredFallback:
    def test_or_operator(self):
        fb = _StructuredFallback(MagicMock(), dict)
        other = MagicMock()
        result = fb | other
        assert result is not None

    def test_ror_operator(self):
        fb = _StructuredFallback(MagicMock(), dict)
        other = MagicMock()
        result = other | fb
        assert result is not None

    def test_parse_simple_json(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str

        fb = _StructuredFallback(MagicMock(), Schema)
        result = fb._parse('{"name": "test"}')
        assert result.name == "test"

    def test_parse_code_block_json(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str

        fb = _StructuredFallback(MagicMock(), Schema)
        result = fb._parse('```json\n{"name": "test"}\n```')
        assert result.name == "test"

    def test_parse_json_prefix(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str

        fb = _StructuredFallback(MagicMock(), Schema)
        result = fb._parse('json {"name": "test"}')
        assert result.name == "test"

    def test_parse_invalid_json_extracts_object(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str

        fb = _StructuredFallback(MagicMock(), Schema)
        result = fb._parse('noise {"name": "test"} noise')
        assert result.name == "test"

    def test_parse_garbage_returns_empty(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str = "default"

        fb = _StructuredFallback(MagicMock(), Schema)
        result = fb._parse("not json at all")
        assert result.name == "default"

    @pytest.mark.asyncio
    async def test_ainvoke(self):
        from pydantic import BaseModel

        class Schema(BaseModel):
            name: str

        mock_llm = MagicMock()
        mock_response = MagicMock()
        mock_response.content = '{"name": "hello"}'
        mock_llm.ainvoke = AsyncMock(return_value=mock_response)

        fb = _StructuredFallback(mock_llm, Schema)
        result = await fb.ainvoke("input")
        assert result.name == "hello"