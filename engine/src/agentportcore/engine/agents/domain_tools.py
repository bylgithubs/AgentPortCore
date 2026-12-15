from __future__ import annotations

import functools
import os
import re
import time
from collections.abc import Callable
from typing import Any

from agentportcore.engine.domain.entities.tool_result import ToolResult, estimate_tokens, fail, ok

_web_search_cache: dict[str, tuple[float, ToolResult]] = {}
_web_search_run_stats: dict[str, dict[str, Any]] = {}
_WEB_SEARCH_MAX_PER_RUN = int(os.getenv("AGENTPORTCORE_WEB_SEARCH_MAX_PER_RUN", "12"))
_WEB_SEARCH_CACHE_TTL = float(os.getenv("AGENTPORTCORE_WEB_SEARCH_CACHE_TTL", "600"))
_WEB_SEARCH_STATS_MAX_ENTRIES = 2000


def _normalize_search_query(q: str) -> str:
    q = (q or "").strip().lower()
    q = re.sub(r"[\s\W_]+", " ", q, flags=re.UNICODE).strip()
    return q[:80]


def _web_search_stats_for(run_id: str) -> dict[str, Any]:
    stats = _web_search_run_stats.setdefault(run_id, {"count": 0, "queries": [], "ts": time.monotonic()})
    stats["ts"] = time.monotonic()
    if len(_web_search_run_stats) > _WEB_SEARCH_STATS_MAX_ENTRIES:
        cutoff = time.monotonic() - 3600
        stale = [k for k, v in _web_search_run_stats.items() if v.get("ts", 0) < cutoff]
        for k in stale:
            _web_search_run_stats.pop(k, None)
    return stats


def _make_lc_tool(
    func: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
):
    """将返回 ToolResult 的异步函数包装为 LangChain StructuredTool。

    使用 response_format="content_and_artifact"：
    - content: 给 LLM 看的纯文本
    - artifact: ToolResult 结构化数据（供审计/持久化）
    """
    from langchain_core.tools import StructuredTool

    @functools.wraps(func)
    async def _wrapped(*args: Any, **kwargs: Any):
        result = await func(*args, **kwargs)
        return result.to_llm_text(), result

    return StructuredTool.from_function(
        coroutine=_wrapped,
        name=name or func.__name__,
        description=description or (func.__doc__ or "").strip(),
        response_format="content_and_artifact",
    )


def _rank_kbs_by_relevance(kbs: list, query: str) -> list[str]:
    q = (query or "").lower().strip()
    if not q:
        return [kb.id for kb in kbs]

    q_chars = set(q)
    q_terms = set()
    for n in (2, 3, 4):
        for i in range(len(q) - n + 1):
            q_terms.add(q[i:i + n])

    def score(kb) -> float:
        name = (getattr(kb, "name", "") or "").lower()
        desc = (getattr(kb, "description", "") or "").lower()
        text = f"{name} {desc}"
        if not text:
            return 0.0
        char_hits = sum(1 for c in q_chars if c in text)
        char_score = char_hits / len(q_chars) if q_chars else 0.0
        term_hits = sum(1 for t in q_terms if t in text)
        term_score = term_hits / len(q_terms) if q_terms else 0.0
        name_bonus = sum(0.2 for t in q_terms if t and t in name)
        return char_score * 0.4 + term_score * 0.6 + name_bonus

    ranked = sorted(kbs, key=score, reverse=True)
    return [kb.id for kb in ranked]


def get_knowledge_tools(
    *,
    uid: str = "tool-kb-search",
    skip: set[str] | None = None,
    default_kb_ids: list[str] | None = None,
) -> list:
    skipped = skip or set()

    tools: list = []

    if "kb_search" not in skipped:
        async def kb_search(
            query: str,
            kb_id: str | None = None,
            kb_ids: list[str] | str | None = None,
            top_k: int = 8,
            retrieval_strategy: str = "hybrid_rerank",
            max_tokens: int = 3000,
        ) -> ToolResult:
            """从知识库检索相关内容（内置语义去重 + token 预算压缩）。
            kb_ids 可传列表或逗号分隔字符串，kb_id 为单库简写；
            retrieval_strategy 可选: vector / bm25 / hybrid / hybrid_rerank / graph / hybrid_graph。
            若用户手动选择了知识库，会优先检索所选库，其余可见库按相关性倒序追加。
            返回结果中标注了每条内容的来源知识库名称，请在回答末尾标注「来源：知识库A、知识库B」。"""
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

                kb_name_map: dict[str, str] = {}
                if not resolved_kb_ids:
                    if default_kb_ids:
                        resolved_kb_ids = list(default_kb_ids)
                        try:
                            all_kbs = await knowledge_base.list_kbs(uid=uid)
                            if all_kbs:
                                kb_name_map = {kb.id: kb.name for kb in all_kbs}
                                other_kbs = [kb for kb in all_kbs if kb.id not in default_kb_ids]
                                ranked_others = _rank_kbs_by_relevance(other_kbs, query)
                                resolved_kb_ids.extend(ranked_others)
                        except Exception:
                            pass
                    else:
                        try:
                            all_kbs = await knowledge_base.list_kbs(uid=uid)
                            if all_kbs:
                                kb_name_map = {kb.id: kb.name for kb in all_kbs}
                                resolved_kb_ids = _rank_kbs_by_relevance(all_kbs, query)
                            else:
                                resolved_kb_ids = ["default"]
                        except Exception:
                            resolved_kb_ids = ["default"]

                valid = {"vector", "bm25", "hybrid", "hybrid_rerank", "graph", "hybrid_graph"}
                resolved = retrieval_strategy if retrieval_strategy in valid else "hybrid_rerank"
                results = await knowledge_base.search(
                    resolved_kb_ids,
                    query,
                    uid=uid,
                    top_k=top_k * 2,
                    retrieval_strategy=resolved,
                )
                if not results:
                    return ok(text=f"(kb_ids={resolved_kb_ids}) 无匹配内容", data={"kb_ids": resolved_kb_ids})

                if not kb_name_map:
                    try:
                        all_kbs = await knowledge_base.list_kbs(uid=uid)
                        if all_kbs:
                            kb_name_map = {kb.id: kb.name for kb in all_kbs}
                    except Exception:
                        pass

                def _kb_label(kb_id: str | None) -> str:
                    if not kb_id:
                        return ""
                    name = kb_name_map.get(kb_id)
                    return f"{name}({kb_id})" if name else kb_id

                try:
                    from agentportcore.engine.infrastructure.knowledge.compression import (
                        compress_search_results,
                    )

                    compressed, report = await compress_search_results(
                        results,
                        max_tokens=max_tokens,
                        max_per_source=3,
                        similarity_threshold=0.85,
                        enable_merge=True,
                    )

                    lines = []
                    data_items = []
                    for i, c in enumerate(compressed):
                        parts = [f"[{i + 1}] (score={c.score:.4f}"]
                        if c.kb_id:
                            parts.append(f"kb={_kb_label(c.kb_id)}")
                        if c.file_id:
                            parts.append(f"file={c.file_id}")
                        if c.original_count > 1:
                            parts.append(f"merged_from={c.original_count}chunks")
                        parts.append(f"src={c.source or 'unknown'})")
                        content_preview = (c.content or "")[:1000]
                        parts.append(content_preview)
                        lines.append(" ".join(parts))
                        data_items.append({
                            "index": i + 1,
                            "score": c.score,
                            "kb_id": c.kb_id,
                            "file_id": c.file_id,
                            "source": c.source,
                            "content_preview": content_preview,
                        })

                    meta = f"\n\n[压缩报告: {report.input_chunks}→{report.output_chunks} chunks, {report.input_tokens}→{report.output_tokens} tokens, 压缩率 {report.compression_ratio:.1%}, 合并 {report.merged_groups} 组]"
                    text = "\n---\n".join(lines) + meta
                    return ok(
                        text=text,
                        data={
                            "results": data_items,
                            "kb_ids": resolved_kb_ids,
                            "compression_report": {
                                "input_chunks": report.input_chunks,
                                "output_chunks": report.output_chunks,
                                "input_tokens": report.input_tokens,
                                "output_tokens": report.output_tokens,
                                "compression_ratio": report.compression_ratio,
                                "merged_groups": report.merged_groups,
                            },
                        },
                        tokens_used=report.output_tokens,
                    )

                except Exception:
                    lines = []
                    data_items = []
                    for i, r in enumerate(results[:top_k]):
                        parts = [
                            f"[{i + 1}] (score={r.final_score or r.rrf_score or r.dense_score or 0:.4f}, src={r.source})"
                        ]
                        if r.kb_id:
                            parts.append(f"kb={_kb_label(r.kb_id)}")
                        if r.file_id:
                            parts.append(f"file={r.file_id}")
                        content_preview = (r.content or "")[:800]
                        parts.append(content_preview)
                        lines.append(" ".join(parts))
                        data_items.append({
                            "index": i + 1,
                            "score": r.final_score or r.rrf_score or r.dense_score or 0,
                            "kb_id": r.kb_id,
                            "file_id": r.file_id,
                            "source": r.source,
                            "content_preview": content_preview,
                        })
                    return ok(
                        text="\n---\n".join(lines),
                        data={"results": data_items, "kb_ids": resolved_kb_ids},
                    )
            except Exception as exc:
                return fail(error=f"kb_search error: {exc!r}", text=f"kb_search error: {exc!r}")

        tools.append(_make_lc_tool(kb_search))

    if "kb_list" not in skipped:
        async def kb_list() -> ToolResult:
            """列出当前用户可访问的所有知识库及其基本信息（名称、ID、chunks 数量、文件数量）。"""
            from agentportcore.engine.application.deps import knowledge_base

            try:
                kbs = await knowledge_base.list_kbs(uid=uid)
                if not kbs:
                    return ok(text="(当前无可用知识库)", data={"kbs": []})
                lines = []
                kb_data = []
                for kb in kbs:
                    lines.append(
                        f"- id={kb.id} | name={kb.name} | chunks={getattr(kb, 'chunk_count', '?')} | files={getattr(kb, 'file_count', '?')}"
                    )
                    kb_data.append({
                        "id": kb.id,
                        "name": kb.name,
                        "chunk_count": getattr(kb, "chunk_count", None),
                        "file_count": getattr(kb, "file_count", None),
                    })
                return ok(text="\n".join(lines), data={"kbs": kb_data})
            except Exception as exc:
                return fail(error=f"kb_list error: {exc!r}", text=f"kb_list error: {exc!r}")

        tools.append(_make_lc_tool(kb_list))

    if "kb_sources" not in skipped:
        async def kb_add_url_source(kb_id: str, url: str, chunking_strategy: str | None = None) -> ToolResult:
            """向指定知识库添加 URL 源（网页），系统会自动下载、解析、分块、索引。
            kb_id 可通过 kb_list 查询；url 为完整网页链接。"""
            from agentportcore.engine.application.deps import knowledge_base

            try:
                task = await knowledge_base.add_url_source(
                    kb_id=kb_id,
                    url=url,
                    uid=uid,
                    chunking_strategy=chunking_strategy,
                )
                return ok(
                    text=f"URL 源已提交: task_id={task.id} status={task.status}",
                    data={"task_id": task.id, "status": task.status, "kb_id": kb_id, "url": url},
                )
            except Exception as exc:
                return fail(error=f"kb_add_url_source error: {exc!r}", text=f"kb_add_url_source error: {exc!r}")

        tools.append(_make_lc_tool(kb_add_url_source))

    return tools


def get_sandbox_tools(*, uid: str = "tool-sandbox", skip: set[str] | None = None) -> list:
    """返回基于 SandboxManager 的容器沙箱工具集。

    沙箱运行在 Docker 容器内（默认 --network none 禁网、tmpfs 隔离、只读根文件系统），
    普通操作经治理引擎 CONFINED_WORKSPACE_TOOLS 降级为 L1 自动放行，
    命中危险命令模式或敏感路径时升级到 L3 人工审核。
    """
    skipped = skip or set()
    tools: list = []

    if "sandbox_execute" not in skipped:

        async def sandbox_execute(command: str, timeout: int = 180) -> ToolResult:
            """在隔离沙箱中执行 Shell 命令，返回 exit_code + stdout + stderr。
            沙箱运行在 Docker 容器内（--network none 禁网、tmpfs 隔离）。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                rc, stdout, stderr = await sandbox.execute_command(command, timeout=timeout)
                return ok(
                    text=f"exit_code={rc}\nstdout:\n{stdout[:2000]}\nstderr:\n{stderr[:500]}",
                    data={"exit_code": rc, "stdout": stdout[:2000], "stderr": stderr[:500]},
                )
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_execute))

    if "sandbox_python" not in skipped:

        async def sandbox_python(code: str, timeout: int = 60) -> ToolResult:
            """在隔离沙箱中执行 Python 代码，返回 stdout + stderr。
            沙箱运行在 Docker 容器内（--network none 禁网、tmpfs 隔离）。"""
            from agentportcore.engine.application.deps import sandbox

            try:
                output = await sandbox.execute_python(code, timeout=timeout)
                return ok(text=output, data={"output": output})
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_python))

    if "sandbox_ls" not in skipped:

        async def sandbox_ls(path: str = ".", recursive: bool = False) -> ToolResult:
            """列出沙箱工作区的文件和目录。path 默认为当前目录 '.'。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                listing = await adapter.list_files(path=path, recursive=recursive)
                return ok(text=listing, data={"listing": listing})
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_ls))

    if "sandbox_read_file" not in skipped:

        async def sandbox_read_file(path: str) -> ToolResult:
            """读取沙箱工作区中的文件内容（文本）。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                content = await adapter.read_file(path)
                truncated = content[:8000] if len(content) > 8000 else content
                return ok(text=truncated, data={"content": truncated, "truncated": len(content) > 8000})
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_read_file))

    if "sandbox_write_file" not in skipped:

        async def sandbox_write_file(path: str, content: str) -> ToolResult:
            """写入文件到沙箱工作区。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                result = await adapter.write_file(path, content)
                return ok(text=str(result), data={"path": path, "bytes": len(content)})
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_write_file))

    if "sandbox_rm" not in skipped:

        async def sandbox_rm(path: str) -> ToolResult:
            """删除沙箱工作区中的文件或目录。"""
            from agentportcore.engine.infrastructure.sandbox.adapter import get_sandbox_adapter

            try:
                adapter = get_sandbox_adapter()
                result = await adapter.delete_file(path)
                return ok(text=str(result), data={"path": path, "deleted": True})
            except Exception as exc:
                return fail(error=str(exc), text=f"error: {exc}")

        tools.append(_make_lc_tool(sandbox_rm))

    return tools


def get_multimodal_tools(*, uid: str = "tool-multimodal", skip: set[str] | None = None) -> list:
    skipped = skip or set()
    tools: list = []

    if "multimodal_ocr" not in skipped:

        async def multimodal_ocr(image_url: str) -> ToolResult:
            """对图片执行 OCR 识别，提取图片中的文字内容。支持 HTTP/HTTPS URL、MinIO 对象路径、data: URL。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                text = await get_multimodal_provider().ocr(image_url) or "(OCR 未检测到文字)"
                return ok(text=text, data={"image_url": image_url, "text": text})
            except Exception as exc:
                return fail(error=f"multimodal_ocr error: {exc!r}", text=f"multimodal_ocr error: {exc!r}")

        tools.append(_make_lc_tool(multimodal_ocr))

    if "multimodal_vision_analyze" not in skipped:

        async def multimodal_vision_analyze(image_url: str, prompt: str) -> ToolResult:
            """调用多模态视觉模型分析图片，返回对图片的视觉理解结果（描述、问答、内容提取等）。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                text = await get_multimodal_provider().vision_analyze(image_url, prompt)
                return ok(text=text or "", data={"image_url": image_url, "prompt": prompt, "result": text})
            except Exception as exc:
                return fail(error=f"multimodal_vision_analyze error: {exc!r}", text=f"multimodal_vision_analyze error: {exc!r}")

        tools.append(_make_lc_tool(multimodal_vision_analyze))

    if "multimodal_audio_transcribe" not in skipped:

        async def multimodal_audio_transcribe(audio_url: str) -> ToolResult:
            """对音频文件执行语音转写（ASR），返回文本 transcript。支持 wav/mp3/m4a 等格式。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                text = await get_multimodal_provider().transcribe(audio_url) or "(ASR 转写失败)"
                return ok(text=text, data={"audio_url": audio_url, "text": text})
            except Exception as exc:
                return fail(error=f"multimodal_audio_transcribe error: {exc!r}", text=f"multimodal_audio_transcribe error: {exc!r}")

        tools.append(_make_lc_tool(multimodal_audio_transcribe))

    if "multimodal_generate_image" not in skipped:

        async def multimodal_generate_image(prompt: str, size: str = "square_hd") -> ToolResult:
            """根据文本 prompt 生成图片并返回图片 URL。size 可选: square_hd / square / portrait_4_3 / portrait_16_9 / landscape_4_3 / landscape_16_9。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                url = await get_multimodal_provider().generate_image(prompt, size) or "(图片生成失败)"
                return ok(text=url, data={"prompt": prompt, "size": size, "image_url": url})
            except Exception as exc:
                return fail(error=f"multimodal_generate_image error: {exc!r}", text=f"multimodal_generate_image error: {exc!r}")

        tools.append(_make_lc_tool(multimodal_generate_image))

    if "multimodal_table_extract" not in skipped:

        async def multimodal_table_extract(image_url: str) -> ToolResult:
            """从图片中提取结构化表格，返回 Markdown / CSV。使用 PaddleX 做表格结构化识别，PaddleX 不可用时 fallback 到 OCR 原始文本。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                text = await get_multimodal_provider().table_extract(image_url) or "(表格提取失败)"
                return ok(text=text, data={"image_url": image_url, "table": text})
            except Exception as exc:
                return fail(error=f"multimodal_table_extract error: {exc!r}", text=f"multimodal_table_extract error: {exc!r}")

        tools.append(_make_lc_tool(multimodal_table_extract))

    return tools


def inject_domain_tools(
    tools: list | None,
    *,
    uid: str = "default-user",
    include_memory: bool = True,
    include_knowledge: bool = True,
    include_multimodal: bool = True,
    include_web_search: bool = True,
    include_sandbox: bool = True,
    skip: set[str] | None = None,
) -> list:
    merged: list = list(tools or [])
    if include_memory:
        from agentportcore.engine.agents.memory.tools import get_memory_tools

        merged.extend(get_memory_tools(uid=uid))
    if include_knowledge:
        merged.extend(get_knowledge_tools(uid=uid, skip=skip))
    if include_multimodal:
        merged.extend(get_multimodal_tools(uid=uid, skip=skip))
    if include_web_search:
        merged.extend(get_web_search_tools(skip=skip))
    if include_sandbox:
        merged.extend(get_sandbox_tools(uid=uid, skip=skip))
    return merged


def get_web_search_tools(*, skip: set[str] | None = None) -> list:
    skipped = skip or set()
    tools: list = []

    if "web_search" not in skipped:

        async def web_search(query: str, max_results: int = 5) -> ToolResult:
            """实时搜索工具。天气类 query 自动走精准 API，其他 query 走 Bing/DuckDuckGo。
            适合回答：城市天气、新闻、事实查询、API文档等需要联网的问题。当前日期/时间已由系统注入，不要用本工具查询现在几点/今天几号。"""
            from agentportcore.engine.infrastructure.observability.otel_tracer import _current_run_id

            run_id = _current_run_id.get() or "_global"
            stats = _web_search_stats_for(run_id)
            stats["count"] += 1
            if stats["count"] > _WEB_SEARCH_MAX_PER_RUN:
                seen = "、".join(stats["queries"][-8:]) or "（无）"
                return ok(
                    text=(
                        f"web_search: 本次任务已搜索 {stats['count'] - 1} 次，达到上限 {_WEB_SEARCH_MAX_PER_RUN} 次，"
                        f"不再执行联网搜索。已尝试关键词：{seen}。"
                        "请立即停止继续搜索，基于已获取的素材与已有知识直接作答；"
                        "若关键数据缺失，请在回答中明确说明数据来源受限，切勿编造数据。"
                    ),
                    data={"query": query, "results": [], "budget_exceeded": True},
                )

            import re
            from html import unescape

            import httpx

            headers = {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml",
            }

            WEATHER_CITY_MAP = {
                "北京": (39.9042, 116.4074), "上海": (31.2304, 121.4737),
                "广州": (23.1291, 113.2644), "深圳": (22.5431, 114.0579),
                "杭州": (30.2741, 120.1551), "成都": (30.5728, 104.0668),
                "武汉": (30.5928, 114.3055), "南京": (32.0603, 118.7969),
                "重庆": (29.5630, 106.5516), "西安": (34.3416, 108.9398),
                "天津": (39.3434, 117.3616), "苏州": (31.2989, 120.5853),
                "长沙": (28.2282, 112.9388), "郑州": (34.7466, 113.6254),
                "青岛": (36.0671, 120.3826), "大连": (38.9140, 121.6147),
                "厦门": (24.4798, 118.0894), "福州": (26.0745, 119.2965),
                "济南": (36.6512, 116.9972), "沈阳": (41.8057, 123.4315),
                "哈尔滨": (45.8038, 126.5349), "昆明": (25.0389, 102.7183),
                "贵阳": (26.6470, 106.6302), "南宁": (22.8170, 108.3665),
                "太原": (37.8706, 112.5489), "石家庄": (38.0428, 114.5149),
                "合肥": (31.8206, 117.2272), "南昌": (28.6820, 115.8579),
                "长春": (43.8171, 125.3235), "呼和浩特": (40.8426, 111.7490),
                "兰州": (36.0611, 103.8343), "银川": (38.4872, 106.2309),
                "西宁": (36.6171, 101.7782), "拉萨": (29.6520, 91.1721),
                "乌鲁木齐": (43.8256, 87.6168), "三亚": (18.2528, 109.5120),
            }

            WEATHER_WORDS = ("天气", "气温", "温度", "降水", "下雨", "下雪", "风速", "风向", "晴天", "阴天", "雨天", "天气预报")

            def _is_weather_query(q: str) -> bool:
                return any(w in q for w in WEATHER_WORDS) and any(c in q for c in WEATHER_CITY_MAP)

            def _extract_city(q: str) -> str | None:
                for city in sorted(WEATHER_CITY_MAP, key=len, reverse=True):
                    if city in q:
                        return city
                return None

            async def _weather_api(city: str, q: str) -> str | None:
                coords = WEATHER_CITY_MAP[city]
                days = 3
                offset = 0
                if "后天" in q:
                    offset = 2
                elif "明天" in q:
                    offset = 1
                try:
                    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
                        r = await c.get(
                            "https://api.open-meteo.com/v1/forecast",
                            params={
                                "latitude": coords[0], "longitude": coords[1],
                                "current": "temperature_2m,weather_code,wind_speed_10m,relative_humidity_2m",
                                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                                "timezone": "auto", "forecast_days": days,
                            },
                        )
                        r.raise_for_status()
                except Exception:
                    try:
                        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
                            r = await c.get(f"https://wttr.in/{city}?lang=zh&format=j1")
                            r.raise_for_status()
                            data = r.json()
                            cur = data.get("current_condition", [{}])[0]
                            desc_en = cur.get("weatherDesc", [{}])[0].get("value", "")
                            temp = cur.get("temp_C", "?")
                            feels = cur.get("FeelsLikeC", "?")
                            humid = cur.get("humidity", "?")
                            wind = cur.get("windspeedKmph", "?")
                            result = f"## {city} 当前天气\n"
                            result += f"🌡️ 温度: {temp}°C (体感 {feels}°C)\n"
                            result += f"☁️ 状况: {desc_en}\n💧 湿度: {humid}%\n🌬️ 风速: {wind} km/h\n"
                            for i, day in enumerate(data.get("weather", [])[1:offset+2]):
                                date = day.get("date", f"+{i+1}天")
                                maxt = day.get("maxtempC", "?")
                                mint = day.get("mintempC", "?")
                                result += f"\n📅 {date}: {mint}°C ~ {maxt}°C"
                            return result
                    except Exception:
                        return None

                data = r.json()
                cur = data.get("current", {})
                daily = data.get("daily", {})
                WMO_CODES = {
                    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
                    45: "雾", 48: "冻雾", 51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
                    61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪",
                    80: "阵雨", 81: "强阵雨", 82: "暴阵雨", 95: "雷暴", 96: "雷暴伴冰雹", 99: "强雷暴",
                }
                cur_code = cur.get("weather_code", 0)
                cur_desc = WMO_CODES.get(cur_code, f"code={cur_code}")
                result = f"## {city}当前天气\n"
                result += f"🌡️ 温度: {cur.get('temperature_2m', '?')}°C\n"
                result += f"☁️ 天气: {cur_desc}\n💧 湿度: {cur.get('relative_humidity_2m', '?')}%\n"
                result += f"🌬️ 风速: {cur.get('wind_speed_10m', '?')} km/h\n"

                daily_times = daily.get("time", [])
                daily_code = daily.get("weather_code", [])
                daily_max = daily.get("temperature_2m_max", [])
                daily_min = daily.get("temperature_2m_min", [])
                daily_precip = daily.get("precipitation_probability_max", [])
                for i in range(offset, min(offset + 3, len(daily_times))):
                    d = daily_times[i] if i < len(daily_times) else f"+{i+1}天"
                    code = daily_code[i] if i < len(daily_code) else 0
                    tmax = daily_max[i] if i < len(daily_max) else "?"
                    tmin = daily_min[i] if i < len(daily_min) else "?"
                    precip = daily_precip[i] if i < len(daily_precip) else 0
                    desc = WMO_CODES.get(code, f"code={code}")
                    result += f"\n📅 {d}: {desc}, {tmin}~{tmax}°C, 降水概率{precip}%"
                return result

            if _is_weather_query(query):
                city = _extract_city(query)
                if city:
                    weather_result = await _weather_api(city, query)
                    if weather_result:
                        return ok(text=weather_result, data={"type": "weather", "city": city, "result": weather_result})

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

            norm = _normalize_search_query(query)
            if norm:
                cached = _web_search_cache.get(norm)
                if cached and (time.monotonic() - cached[0]) < _WEB_SEARCH_CACHE_TTL:
                    stats["queries"].append(query[:60])
                    return cached[1]
            stats["queries"].append(query[:60])

            try:
                results = await _bing(query)
                if not results:
                    results = await _ddg(query)
            except httpx.HTTPError:
                try:
                    results = await _ddg(query)
                except httpx.HTTPError as exc2:
                    return fail(
                        error=f"web_search: 所有可用搜索引擎均无法连通 ({exc2})。请稍后重试或检查网络。",
                        text=f"web_search: 所有可用搜索引擎均无法连通 ({exc2})。请稍后重试或检查网络。",
                    )
            except Exception as exc:
                return fail(error=f"web_search: {exc!r}", text=f"web_search: {exc!r}")

            results = results[:max_results]
            if not results:
                res = ok(
                    text=(
                        f"web_search: 未找到与「{query}」相关的有效公开数据。"
                        "该方向可能缺乏公开信息，请停止重复换词搜索，基于已有素材作答，不要编造数据。"
                    ),
                    data={"query": query, "results": []},
                )
                if norm:
                    _web_search_cache[norm] = (time.monotonic(), res)
                return res
            lines = [f"### 搜索结果（{query}）\n"]
            for i, r in enumerate(results, 1):
                lines.append(f"{i}. **{r.get('title') or '(无标题)'}**")
                if r.get("snippet"):
                    lines.append(f"   {r['snippet']}")
                if r.get("url"):
                    lines.append(f"   {r['url']}")
                lines.append("")
            res = ok(text="\n".join(lines), data={"query": query, "results": results})
            if norm:
                _web_search_cache[norm] = (time.monotonic(), res)
            return res

        tools.append(_make_lc_tool(web_search))

    return tools