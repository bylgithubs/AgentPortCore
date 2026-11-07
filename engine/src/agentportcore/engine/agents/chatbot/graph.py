from __future__ import annotations

from typing import Any

from agentportcore.engine.agents.base import BaseAgent, prepare_runtime_context
from agentportcore.engine.agents.middlewares.document_preprocess import DocumentPreprocessMiddleware
from langchain.agents import create_agent
from loguru import logger

DEFAULT_PROMPT = """你是AgentPortCore智能助手。严格按以下工具选择表执行，禁止用错工具:

✅ web_search — 联网查询类问题:
   • 天气(任何城市)、温度、空气质量
   • 今天几号、当前时间(需联网验证)、节假日
   • 新闻、股价、汇率、实时数据
   • 任何需要访问外部网站/API的信息

✅ kb_search — 内部知识库检索(用户上传文档)

✅ sandbox_python / sandbox_execute — 仅用于:
   • 写 Python 代码计算/数据处理
   • 执行 shell 脚本、文件读写
   • 数据处理、格式转换

❌ 严禁用 sandbox 工具做以下事情:
   • 执行 `curl`、`wget`、`date`、`ping` 获取外部信息
   • 查询天气、日期、新闻(这些用 web_search!)
   • 任何可以用 web_search 解决的问题

💡 你自己知道的常识(2+2=4、现在年份等)直接回答，不用调工具。"""


class ChatbotAgent(BaseAgent):
    name = "智能助手"
    description = "基础对话机器人，可使用工具解决问题"
    capabilities = ["knowledge_query", "mcp_tool_integration", "document_analysis"]
    context_schema_slug = "ChatbotContext"
    default_config = {
        "temperature": 0.7,
        "max_tokens": 4096,
        "tool_approval_mode": "default",
    }
    max_subagent_depth = 1
    is_subagent_capable = False
    supported_plan_levels = ("direct",)
    can_orchestrate = False

    async def _build_graph(self, context: dict) -> Any:
        from agentportcore.engine.application.deps import llm_factory

        ctx = await prepare_runtime_context(context)

        model = llm_factory.create_llm(
            model=ctx["model"],
            temperature=ctx["temperature"],
        )

        tools = list(ctx.get("tools") or [])
        default_tools = await self.get_default_tools(ctx, is_subagent=False)
        if not ctx.get("disable_default_tools"):
            tools.extend(default_tools)

        disabled_tools = set(ctx.get("disabled_tools") or [])
        if disabled_tools:
            before_count = len(tools)
            tools = [t for t in tools if getattr(t, "name", None) not in disabled_tools]
            removed = before_count - len(tools)
            if removed > 0:
                intent = ctx.get("query_intent", "default")
                logger.info(
                    f"[QueryRouter] intent={intent}: {before_count} tools → "
                    f"{len(tools)} tools (disabled={removed}, names={disabled_tools})"
                )

        middlewares = await self.build_middlewares(ctx, is_subagent=False)

        if ctx.get("use_enhanced_tools", True):
            try:
                from agentportcore.engine.planning.execution_service import ExecutionService
                tools = ExecutionService.wrap_tools(tools)
            except Exception as _exc:
                logger.debug(f"[ChatbotAgent] wrap_tools skipped: {_exc}")

        graph = create_agent(
            model=model,
            tools=tools,
            system_prompt=ctx["system_prompt"],
            middleware=[DocumentPreprocessMiddleware()],
            checkpointer=self._get_checkpointer(),
        )

        logger.debug(
            f"ChatbotAgent graph built "
            f"(tools={len(tools)}, middlewares={len(middlewares)})"
        )
        return graph

    async def get_default_tools(
        self,
        context: dict[str, Any],
        *,
        is_subagent: bool = False,
    ) -> list[Any]:
        return self._default_tools()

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

        from agentportcore.engine.agents.domain_tools import get_web_search_tools

        web_search = get_web_search_tools()[0]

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