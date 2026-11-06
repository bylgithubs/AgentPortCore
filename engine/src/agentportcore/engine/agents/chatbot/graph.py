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

        @tool
        async def web_search(query: str, max_results: int = 5) -> str:
            """实时搜索工具。天气/日期/时间类 query 自动走精准 API，其他 query 走 Bing/DuckDuckGo。
            适合回答：城市天气、今天几号、新闻、事实查询、API文档等需要联网的问题。"""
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
                        return weather_result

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