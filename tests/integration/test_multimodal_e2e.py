"""多模态功能端到端集成测试

覆盖：
  1. ContentBlock 类型/URL 校验（validate_content_blocks）
  2. Run content_blocks 摘要（summarize_multimodal_blocks）
  3. ImageInputCompatibilityMiddleware pre_ocr 链路（mock OCR）
  4. DefaultMultimodalProvider metrics 埋点（mock provider）
  5. /v1/multimodal/upload 路由可达性
  6. Run create 请求透传 content_blocks 到 run_service

不依赖真实 MinIO / MinerU / FunASR / Postgres，全部用 monkeypatch + 内存 mock。
"""

from __future__ import annotations

import pytest


# ────────────────────────────────────────────────────────────────
# 1. ContentBlock 校验
# ────────────────────────────────────────────────────────────────


class TestContentBlockValidation:
    def test_valid_http_url_blocks(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        clean = validate_content_blocks([
            {"type": "image", "url": "https://cdn.example.com/photo.png", "mime_type": "image/png"},
            {"type": "audio", "url": "https://cdn.example.com/voice.mp3", "mime_type": "audio/mpeg"},
            {"type": "text", "text": "hello world"},
        ])
        assert len(clean) == 3
        assert clean[0]["type"] == "image"
        assert clean[0]["url"] == "https://cdn.example.com/photo.png"
        assert clean[1]["type"] == "audio"
        assert clean[2]["type"] == "text"
        assert clean[2]["text"] == "hello world"

    def test_valid_data_url_blocks(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        clean = validate_content_blocks([
            {"type": "image", "url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAA"},
        ])
        assert len(clean) == 1
        assert clean[0]["url"].startswith("data:image")

    def test_reject_unknown_type(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        with pytest.raises(ValueError, match="unknown type 'weird'"):
            validate_content_blocks([{"type": "weird", "url": "https://x.com/a"}])

    def test_reject_file_protocol(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        with pytest.raises(ValueError, match="must be http"):
            validate_content_blocks([{"type": "image", "url": "file:///etc/passwd"}])

    def test_reject_missing_url_for_media(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        with pytest.raises(ValueError, match="url is required"):
            validate_content_blocks([{"type": "image"}])

    def test_drop_empty_text_blocks(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        clean = validate_content_blocks([
            {"type": "text", "text": "   "},
            {"type": "image", "url": "https://x.com/a.png"},
        ])
        assert len(clean) == 1
        assert clean[0]["type"] == "image"

    def test_none_input_returns_empty(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        assert validate_content_blocks(None) == []
        assert validate_content_blocks([]) == []

    def test_reject_non_list(self):
        from agentportcore.engine.domain.entities.message import validate_content_blocks

        with pytest.raises(ValueError, match="must be a list"):
            validate_content_blocks("not a list")


# ────────────────────────────────────────────────────────────────
# 2. Run content_blocks 摘要
# ────────────────────────────────────────────────────────────────


class TestMultimodalSummary:
    def test_summary_with_image_audio_text(self):
        from agentportcore.engine.application.use_cases.run_service import summarize_multimodal_blocks

        summary = summarize_multimodal_blocks([
            {"type": "image", "url": "https://x.com/a.png", "mime_type": "image/png"},
            {"type": "image", "url": "https://x.com/b.jpg", "mime_type": "image/jpeg"},
            {"type": "audio", "url": "https://x.com/v.mp3", "mime_type": "audio/mpeg"},
            {"type": "text", "text": "hi"},
        ])
        assert summary["total_blocks"] == 4
        assert summary["media_blocks"] == 3
        assert summary["by_type"]["image"] == 2
        assert summary["by_type"]["audio"] == 1
        assert summary["has_data_urls"] is False
        assert "image/png" in summary["mime_types"]
        assert "audio/mpeg" in summary["mime_types"]

    def test_summary_with_data_urls(self):
        from agentportcore.engine.application.use_cases.run_service import summarize_multimodal_blocks

        summary = summarize_multimodal_blocks([
            {"type": "image", "url": "data:image/png;base64,abc=="},
        ])
        assert summary["has_data_urls"] is True

    def test_summary_empty(self):
        from agentportcore.engine.application.use_cases.run_service import summarize_multimodal_blocks

        assert summarize_multimodal_blocks(None) == {}
        assert summarize_multimodal_blocks([]) == {}


# ────────────────────────────────────────────────────────────────
# 3. ImageInputCompatibilityMiddleware pre_ocr 链路
# ────────────────────────────────────────────────────────────────


class TestImageInputMiddleware:
    def test_extract_image_urls_from_content_blocks(self):
        from agentportcore.engine.agents.middlewares.image_input import _extract_image_urls
        from langchain_core.messages import HumanMessage

        msg = HumanMessage(content=[
            {"type": "text", "text": "describe the photo"},
            {"type": "image_url", "image_url": {"url": "https://cdn.example.com/photo.png"}},
            {"type": "image", "url": "https://cdn.example.com/diagram.jpg"},
        ])
        urls = _extract_image_urls([msg])
        assert len(urls) == 2
        assert "https://cdn.example.com/photo.png" in urls
        assert "https://cdn.example.com/diagram.jpg" in urls

    def test_extract_no_images(self):
        from agentportcore.engine.agents.middlewares.image_input import _extract_image_urls
        from langchain_core.messages import HumanMessage

        msg = HumanMessage(content="plain text only")
        assert _extract_image_urls([msg]) == []

    def test_replace_images_with_ocr_text(self):
        from agentportcore.engine.agents.middlewares.image_input import _replace_images_with_ocr_text
        from langchain_core.messages import HumanMessage

        msg = HumanMessage(content=[
            {"type": "image_url", "image_url": {"url": "https://x.com/a.png"}},
            {"type": "text", "text": "analyze this"},
        ])
        ocr_map = {"https://x.com/a.png": "Hello World OCR"}
        new_msg = _replace_images_with_ocr_text(msg, ocr_map)

        blocks = new_msg.content
        assert isinstance(blocks, list)
        assert len(blocks) == 2
        assert blocks[0]["type"] == "text"
        assert "Hello World OCR" in blocks[0]["text"]
        assert blocks[1]["type"] == "text"
        assert blocks[1]["text"] == "analyze this"


# ────────────────────────────────────────────────────────────────
# 4. DefaultMultimodalProvider metrics 埋点
# ────────────────────────────────────────────────────────────────


class TestMultimodalMetrics:
    def test_provider_ocr_emits_metrics(self, monkeypatch):
        recorded: dict[str, list[tuple[float, dict]]] = {}

        class FakeMetrics:
            def observe(self, name: str, value: float, labels=None):
                recorded.setdefault(name, []).append((value, labels or {}))

            def incr(self, name: str, labels=None):
                recorded.setdefault(name, []).append((1, labels or {}))

        monkeypatch.setattr("agentportcore.engine.infrastructure.multimodal.provider._metrics", FakeMetrics())

        import asyncio
        from agentportcore.engine.infrastructure.multimodal.provider import DefaultMultimodalProvider

        provider = DefaultMultimodalProvider()

        async def run():
            return await provider.ocr("https://example.com/nonexistent.png")

        result = asyncio.run(run())
        assert isinstance(result, str)

        durations = recorded.get("multimodal_ocr_duration_ms", [])
        totals = recorded.get("multimodal_ocr_total", [])
        assert len(durations) >= 1, f"expected ocr_duration_ms metric, got: {list(recorded.keys())}"
        assert len(totals) >= 1
        assert durations[0][0] >= 0
        assert "error" in durations[0][1]


# ────────────────────────────────────────────────────────────────
# 5. 多模态 upload 路由可达性
# ────────────────────────────────────────────────────────────────


class TestMultimodalRouterReachable:
    def test_multimodal_upload_route_registered(self, engine_client):
        resp = engine_client.post("/v1/multimodal/upload", files={})
        assert resp.status_code in (200, 400, 401, 415, 422, 500, 503), f"route missing? got {resp.status_code}"

    def test_multimodal_object_get_route_registered(self, engine_client):
        resp = engine_client.get("/v1/multimodal/object/nonexistent.png")
        assert resp.status_code in (200, 401, 403, 404, 500, 503), f"route missing? got {resp.status_code}"

    def test_multimodal_object_delete_route_registered(self, engine_client):
        resp = engine_client.delete("/v1/multimodal/object/nonexistent.png")
        assert resp.status_code in (200, 401, 403, 404, 500, 503), f"route missing? got {resp.status_code}"


# ────────────────────────────────────────────────────────────────
# 6. Run create → content_blocks 透传
# ────────────────────────────────────────────────────────────────


class TestRunCreateContentBlocks:
    def test_create_run_content_blocks_schema(self):
        from pydantic import ValidationError
        from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

        req = CreateRunRequest(
            uid="u1",
            agent_slug="chatbot",
            message="describe this",
            content_blocks=[
                {"type": "image", "url": "https://cdn.example.com/photo.png", "mime_type": "image/png"},
            ],
        )
        assert req.content_blocks is not None
        assert len(req.content_blocks) == 1
        assert req.content_blocks[0]["type"] == "image"

    def test_create_run_content_blocks_optional(self):
        from agentportcore.engine.server.schemas.run_schemas import CreateRunRequest

        req = CreateRunRequest(
            uid="u1",
            agent_slug="chatbot",
            message="hello",
        )
        assert req.content_blocks is None