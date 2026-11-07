from __future__ import annotations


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
    from langchain_core.tools import tool as lc_tool

    skipped = skip or set()

    tools: list = []

    if "kb_search" not in skipped:
        @lc_tool
        async def kb_search(
            query: str,
            kb_id: str | None = None,
            kb_ids: list[str] | str | None = None,
            top_k: int = 8,
            retrieval_strategy: str = "hybrid_rerank",
            max_tokens: int = 3000,
        ) -> str:
            """从知识库检索相关内容（内置语义去重 + token 预算压缩）。
            kb_ids 可传列表或逗号分隔字符串，kb_id 为单库简写；
            retrieval_strategy 可选: vector / bm25 / hybrid / hybrid_rerank / graph / hybrid_graph。"""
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
                    if default_kb_ids:
                        resolved_kb_ids = list(default_kb_ids)
                    else:
                        try:
                            all_kbs = await knowledge_base.list_kbs(uid=uid)
                            if all_kbs:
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
                    return f"(kb_ids={resolved_kb_ids}) 无匹配内容"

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
                    for i, c in enumerate(compressed):
                        parts = [f"[{i + 1}] (score={c.score:.4f}"]
                        if c.kb_id:
                            parts.append(f"kb={c.kb_id}")
                        if c.file_id:
                            parts.append(f"file={c.file_id}")
                        if c.original_count > 1:
                            parts.append(f"merged_from={c.original_count}chunks")
                        parts.append(f"src={c.source or 'unknown'})")
                        content_preview = (c.content or "")[:1000]
                        parts.append(content_preview)
                        lines.append(" ".join(parts))

                    meta = f"\n\n[压缩报告: {report.input_chunks}→{report.output_chunks} chunks, {report.input_tokens}→{report.output_tokens} tokens, 压缩率 {report.compression_ratio:.1%}, 合并 {report.merged_groups} 组]"
                    return "\n---\n".join(lines) + meta

                except Exception:
                    lines = []
                    for i, r in enumerate(results[:top_k]):
                        parts = [
                            f"[{i + 1}] (score={r.final_score or r.rrf_score or r.dense_score or 0:.4f}, src={r.source})"
                        ]
                        if r.kb_id:
                            parts.append(f"kb={r.kb_id}")
                        if r.file_id:
                            parts.append(f"file={r.file_id}")
                        content_preview = (r.content or "")[:800]
                        parts.append(content_preview)
                        lines.append(" ".join(parts))
                    return "\n---\n".join(lines)
            except Exception as exc:
                return f"kb_search error: {exc!r}"

        tools.append(kb_search)

    if "kb_list" not in skipped:
        @lc_tool
        async def kb_list() -> str:
            """列出当前用户可访问的所有知识库及其基本信息（名称、ID、chunks 数量、文件数量）。"""
            from agentportcore.engine.application.deps import knowledge_base

            try:
                kbs = await knowledge_base.list_kbs(uid=uid)
                if not kbs:
                    return "(当前无可用知识库)"
                lines = []
                for kb in kbs:
                    lines.append(
                        f"- id={kb.id} | name={kb.name} | chunks={getattr(kb, 'chunk_count', '?')} | files={getattr(kb, 'file_count', '?')}"
                    )
                return "\n".join(lines)
            except Exception as exc:
                return f"kb_list error: {exc!r}"

        tools.append(kb_list)

    if "kb_sources" not in skipped:
        @lc_tool
        async def kb_add_url_source(kb_id: str, url: str, chunking_strategy: str | None = None) -> str:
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
                return f"URL 源已提交: task_id={task.id} status={task.status}"
            except Exception as exc:
                return f"kb_add_url_source error: {exc!r}"

        tools.append(kb_add_url_source)

    return tools


def get_multimodal_tools(*, uid: str = "tool-multimodal", skip: set[str] | None = None) -> list:
    from langchain_core.tools import tool as lc_tool

    skipped = skip or set()
    tools: list = []

    if "multimodal_ocr" not in skipped:

        @lc_tool
        async def multimodal_ocr(image_url: str) -> str:
            """对图片执行 OCR 识别，提取图片中的文字内容。支持 HTTP/HTTPS URL、MinIO 对象路径、data: URL。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().ocr(image_url) or "(OCR 未检测到文字)"
            except Exception as exc:
                return f"multimodal_ocr error: {exc!r}"

        tools.append(multimodal_ocr)

    if "multimodal_vision_analyze" not in skipped:

        @lc_tool
        async def multimodal_vision_analyze(image_url: str, prompt: str) -> str:
            """调用多模态视觉模型分析图片，返回对图片的视觉理解结果（描述、问答、内容提取等）。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().vision_analyze(image_url, prompt)
            except Exception as exc:
                return f"multimodal_vision_analyze error: {exc!r}"

        tools.append(multimodal_vision_analyze)

    if "multimodal_audio_transcribe" not in skipped:

        @lc_tool
        async def multimodal_audio_transcribe(audio_url: str) -> str:
            """对音频文件执行语音转写（ASR），返回文本 transcript。支持 wav/mp3/m4a 等格式。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().transcribe(audio_url) or "(ASR 转写失败)"
            except Exception as exc:
                return f"multimodal_audio_transcribe error: {exc!r}"

        tools.append(multimodal_audio_transcribe)

    if "multimodal_generate_image" not in skipped:

        @lc_tool
        async def multimodal_generate_image(prompt: str, size: str = "square_hd") -> str:
            """根据文本 prompt 生成图片并返回图片 URL。size 可选: square_hd / square / portrait_4_3 / portrait_16_9 / landscape_4_3 / landscape_16_9。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().generate_image(prompt, size) or "(图片生成失败)"
            except Exception as exc:
                return f"multimodal_generate_image error: {exc!r}"

        tools.append(multimodal_generate_image)

    if "multimodal_table_extract" not in skipped:

        @lc_tool
        async def multimodal_table_extract(image_url: str) -> str:
            """从图片中提取结构化表格，返回 Markdown / CSV。使用 PaddleX 做表格结构化识别，PaddleX 不可用时 fallback 到 OCR 原始文本。"""
            from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

            try:
                return await get_multimodal_provider().table_extract(image_url) or "(表格提取失败)"
            except Exception as exc:
                return f"multimodal_table_extract error: {exc!r}"

        tools.append(multimodal_table_extract)

    return tools


def inject_domain_tools(
    tools: list | None,
    *,
    uid: str = "default-user",
    include_knowledge: bool = True,
    include_multimodal: bool = True,
    skip: set[str] | None = None,
) -> list:
    merged: list = list(tools or [])
    if include_knowledge:
        merged.extend(get_knowledge_tools(uid=uid, skip=skip))
    if include_multimodal:
        merged.extend(get_multimodal_tools(uid=uid, skip=skip))
    return merged