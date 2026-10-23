from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent
from langgraph.prebuilt import create_react_agent
from loguru import logger

DEFAULT_PROMPT = """你是一个智能对话助手，名叫AgentPortCore。
你可以使用工具来帮助解决用户的问题。
请根据用户的需求，选择合适的工具并给出准确的回答。"""


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础对话机器人，可使用工具解决问题"
    capabilities = ["knowledge_query", "mcp_tool_integration", "document_analysis"]

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        model_name = context.get("model") or "deepseek-v4.1-flash"
        temperature = context.get("temperature", 0.7)

        system_prompt = context.get("system_prompt")
        if not system_prompt:
            template_id = context.get("prompt_template_id")
            scene = context.get("prompt_scene", "chat")
            uid = context.get("uid") or "default-user"
            try:
                from agentportcore.engine.infrastructure.knowledge.prompt_templates import (
                    ensure_default_templates,
                    get_template,
                    get_template_for_scene,
                )

                await ensure_default_templates(uid=uid)
                if template_id:
                    tpl = await get_template(template_id, uid=uid)
                else:
                    tpl = await get_template_for_scene(scene, uid=uid)
                if tpl:
                    from agentportcore.engine.infrastructure.knowledge.prompt_templates import render_template

                    system_prompt = render_template(tpl)
                    logger.debug(f"loaded prompt template: {tpl['id']} (scene={tpl['scene']})")
            except Exception as exc:
                logger.debug(f"prompt template lookup failed: {exc}")
            system_prompt = system_prompt or DEFAULT_PROMPT

        model = llm_factory.create_llm(model=model_name, temperature=temperature)

        tools = list(context.get("tools") or [])
        if not context.get("disable_default_tools"):
            tools.extend(self._default_tools())

        from agentportcore.engine.agents.middlewares.document_preprocess import document_preprocess_hook

        graph = create_react_agent(
            model=model,
            tools=tools,
            prompt=system_prompt,
            pre_model_hook=document_preprocess_hook,
        )

        logger.debug("ChatbotAgent graph built (langgraph-prebuilt v1.1 API)")
        return graph

    def _default_tools(self) -> list:
        from langchain_core.tools import tool

        @tool
        async def sandbox_execute(command: str, timeout: int = 180) -> str:
            """在沙箱中执行命令（Python/Shell），返回 stdout + stderr。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                rc, stdout, stderr = await sandbox.execute_command(command, timeout=timeout)
                return f"exit_code={rc}\nstdout:\n{stdout[:2000]}\nstderr:\n{stderr[:500]}"
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_python(code: str, timeout: int = 60) -> str:
            """在沙箱中执行 Python 代码，返回 stdout + stderr。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                return await sandbox.execute_python(code, timeout=timeout)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_ls(path: str = ".", recursive: bool = False) -> str:
            """列出沙箱工作区的文件和目录。path 默认为当前目录 '.'。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.list_files(path=path, recursive=recursive)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_read_file(path: str) -> str:
            """读取沙箱工作区中的文件内容（文本）。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                content = await adapter.read_file(path)
                return content[:8000] if len(content) > 8000 else content
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_write_file(path: str, content: str) -> str:
            """写入文件到沙箱工作区。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.write_file(path, content)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def sandbox_rm(path: str) -> str:
            """删除沙箱工作区中的文件或目录。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                return await adapter.delete_file(path)
            except Exception as exc:
                return f"error: {exc}"

        @tool
        async def kb_search(query: str, kb_id: str | None = None, kb_ids: list[str] | str | None = None, top_k: int = 5, retrieval_strategy: str = "hybrid_rerank") -> str:
            """从 ParadeDB 知识库（pgvector + pg_search + pg_trgm 混合检索）检索相关内容。
            kb_ids 可传列表或逗号分隔字符串，kb_id 为单库简写；retrieval_strategy 可选: vector / bm25 / hybrid / hybrid_rerank / graph / hybrid_graph。"""
            from agentportcore.engine.application.deps import knowledge_base

            try:
                resolved_kb_ids: list[str] = []
                if kb_ids:
                    if isinstance(kb_ids, str):
                        resolved_kb_ids = [x.strip() for x in kb_ids.split(",") if x.strip()]
                    else:
                        resolved_kb_ids = list(kb_ids)
                if kb_id and kb_id not in resolved_kb_ids:
                    resolved_kb_ids.insert(0, kb_id)
                if not resolved_kb_ids:
                    resolved_kb_ids = ["default"]

                valid = {"vector", "bm25", "hybrid", "hybrid_rerank", "graph", "hybrid_graph"}
                resolved = retrieval_strategy if retrieval_strategy in valid else "hybrid_rerank"
                results = await knowledge_base.search(
                    resolved_kb_ids, query,
                    uid="tool-kb-search",
                    top_k=top_k,
                    retrieval_strategy=resolved,
                )
                if not results:
                    return f"(kb_ids={resolved_kb_ids}) 无匹配内容"
                lines = []
                for i, r in enumerate(results):
                    parts = [f"[{i + 1}] (score={r.final_score or r.rrf_score or r.dense_score or 0:.4f}, src={r.source})"]
                    if r.kb_id:
                        parts.append(f"kb={r.kb_id}")
                    if r.file_id:
                        parts.append(f"file={r.file_id}")
                    parts.append(r.content[:800])
                    lines.append(" ".join(parts))
                return "\n---\n".join(lines)
            except Exception as exc:
                return f"kb_search error: {exc!r}"

        @tool
        async def multimodal_ocr(image_url: str) -> str:
            """对图片执行 OCR 识别，提取图片中的文字内容。支持 HTTP/HTTPS URL、MinIO 对象路径、data: URL。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().ocr(image_url) or "(OCR 未检测到文字)"
            except Exception as exc:
                return f"multimodal_ocr error: {exc!r}"

        @tool
        async def multimodal_vision_analyze(image_url: str, prompt: str) -> str:
            """调用多模态视觉模型分析图片，返回对图片的视觉理解结果（描述、问答、内容提取等）。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().vision_analyze(image_url, prompt)
            except Exception as exc:
                return f"multimodal_vision_analyze error: {exc!r}"

        @tool
        async def multimodal_audio_transcribe(audio_url: str) -> str:
            """对音频文件执行语音转写（ASR），返回文本 transcript。支持 wav/mp3/m4a 等格式。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().transcribe(audio_url) or "(ASR 转写失败)"
            except Exception as exc:
                return f"multimodal_audio_transcribe error: {exc!r}"

        @tool
        async def multimodal_generate_image(prompt: str, size: str = "square_hd") -> str:
            """根据文本 prompt 生成图片并返回图片 URL。size 可选: square_hd / square / portrait_4_3 / portrait_16_9 / landscape_4_3 / landscape_16_9。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().generate_image(prompt, size) or "(图片生成失败)"
            except Exception as exc:
                return f"multimodal_generate_image error: {exc!r}"

        @tool
        async def multimodal_table_extract(image_url: str) -> str:
            """从图片中提取结构化表格，返回 Markdown / CSV。使用 PaddleX 做表格结构化识别，PaddleX 不可用时 fallback 到 OCR 原始文本。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().table_extract(image_url) or "(表格提取失败)"
            except Exception as exc:
                return f"multimodal_table_extract error: {exc!r}"

        @tool
        async def web_search(query: str, max_results: int = 5) -> str:
            """实时搜索工具。优先使用 Bing 中国站（国内可达），失败回退 DuckDuckGo HTML。
            适合回答：今天几号、城市天气、新闻、事实查询、API文档等需要联网的问题。"""
            import httpx
            import re
            from html import unescape

            headers = {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml",
            }

            def _strip_tags(html: str) -> str:
                html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
                html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.DOTALL | re.IGNORECASE)
                html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
                html = re.sub(r"</(p|div|li|h[1-6]|tr|blockquote)>", "\n", html, flags=re.IGNORECASE)
                html = re.sub(r"<[^>]+>", "", html)
                html = unescape(html)
                html = re.sub(r"&[a-zA-Z]+;", "", html)
                html = re.sub(r"\s+", " ", html).strip()
                return html

            async def _bing(q: str) -> list[dict]:
                async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
                    r = await c.get(
                        "https://cn.bing.com/search",
                        params={"q": q, "setlang": "zh-CN"},
                        headers=headers,
                    )
                r.raise_for_status()
                blocks = re.findall(r'<li class="b_algo"[^>]*>(.*?)</li>', r.text, re.DOTALL)
                out: list[dict] = []
                for b in blocks:
                    h2 = re.search(r"<h2>(.*?)</h2>", b, re.DOTALL)
                    title_url = ""
                    if h2:
                        a = re.search(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', h2.group(1), re.DOTALL)
                        if a:
                            title_url = a.group(1)
                            title = _strip_tags(a.group(2))
                        else:
                            title = ""
                    else:
                        title = ""
                    ptag = re.search(r'<p[^>]*>(.*?)</p>', b, re.DOTALL)
                    snippet = _strip_tags(ptag.group(1)) if ptag else ""
                    if title or snippet:
                        out.append({"title": title, "url": title_url, "snippet": snippet})
                return out

            async def _ddg(q: str) -> list[dict]:
                async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
                    r = await c.get(
                        "https://duckduckgo.com/html/",
                        params={"q": q},
                        headers=headers,
                    )
                r.raise_for_status()
                blocks = re.findall(
                    r'<div class="result results_links results_links_deep web-result[^"]*"[^>]*>(.*?)</div>\s*</div>\s*</div>',
                    r.text,
                    re.DOTALL,
                )
                out: list[dict] = []
                for b in blocks:
                    title_a = re.search(r'<a rel="nofollow" class="result__a" href="([^"]+)"[^>]*>(.*?)</a>', b, re.DOTALL)
                    if not title_a:
                        continue
                    url = title_a.group(1)
                    title = _strip_tags(title_a.group(2))
                    snip = re.search(r'<a class="result__snippet"[^>]*>(.*?)</a>', b, re.DOTALL)
                    snippet = _strip_tags(snip.group(1)) if snip else ""
                    out.append({"title": title, "url": url, "snippet": snippet})
                return out

            try:
                results = await _bing(query)
                if not results:
                    results = await _ddg(query)
            except httpx.HTTPError:
                try:
                    results = await _ddg(query)
                except httpx.HTTPError as exc2:
                    return f"web_search: 所有可用搜索引擎均无法连通 ({exc2})。请稍后重试或检查网络。"
            except Exception as exc:
                return f"web_search: {exc!r}"

            results = results[:max_results]
            if not results:
                return f"web_search: 未找到与「{query}」相关的结果。请尝试更简短的关键词。"
            lines = [f"### 搜索结果（{query}）\n"]
            for i, r in enumerate(results, 1):
                lines.append(f"{i}. **{r.get('title') or '(无标题)'}**")
                if r.get("snippet"):
                    lines.append(f"   {r['snippet']}")
                if r.get("url"):
                    lines.append(f"   {r['url']}")
                lines.append("")
            return "\n".join(lines)

        from agentportcore.engine.domain.stable.services.governance import GovernanceEngine, RiskLevel

        gov = GovernanceEngine()
        gov.register_tool_risk("sandbox_execute", RiskLevel.L0_AUTO)
        gov.register_tool_risk("sandbox_python", RiskLevel.L0_AUTO)
        gov.register_tool_risk("sandbox_ls", RiskLevel.L0_AUTO)
        gov.register_tool_risk("sandbox_read_file", RiskLevel.L0_AUTO)
        gov.register_tool_risk("sandbox_write_file", RiskLevel.L1_THRESHOLD)
        gov.register_tool_risk("sandbox_rm", RiskLevel.L1_THRESHOLD)
        gov.register_tool_risk("web_search", RiskLevel.L0_AUTO)

        return [
            sandbox_execute,
            sandbox_python,
            sandbox_ls,
            sandbox_read_file,
            sandbox_write_file,
            sandbox_rm,
            kb_search,
            multimodal_ocr,
            multimodal_vision_analyze,
            multimodal_audio_transcribe,
            multimodal_generate_image,
            multimodal_table_extract,
            web_search,
        ]


def _build_default_middlewares() -> list[Any]:
    from agentportcore.engine.agents.middlewares.image_input import ImageInputCompatibilityMiddleware

    middlewares: list[Any] = [ImageInputCompatibilityMiddleware()]

    try:
        from agentportcore.engine.agents.middlewares.otel_middleware import OTelModelMiddleware

        middlewares.append(OTelModelMiddleware())
    except Exception:
        pass

    return middlewares