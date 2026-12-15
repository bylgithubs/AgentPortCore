from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class QueryRoutingResult:
    intent: str
    confidence: float
    recommended_tools: list[str]
    disabled_tools: list[str]
    scene_hint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


ALL_SANDBOX_TOOLS = {
    "sandbox_execute", "sandbox_python", "sandbox_ls",
    "sandbox_read_file", "sandbox_write_file", "sandbox_rm",
}
ALL_MULTIMODAL_TOOLS = {"multimodal_ocr", "multimodal_table_extract"}

_WEATHER_CITIES = {
    "北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京",
    "重庆", "西安", "天津", "苏州", "长沙", "郑州", "青岛", "大连",
    "厦门", "福州", "济南", "沈阳", "哈尔滨", "昆明", "贵阳", "南宁",
    "太原", "石家庄", "合肥", "南昌", "长春", "呼和浩特", "兰州",
    "银川", "西宁", "拉萨", "乌鲁木齐", "三亚", "香港", "澳门", "台北",
}
_WEATHER_KW = (
    "天气", "气温", "温度", "降水", "下雨", "下雪", "风速", "风向",
    "晴天", "阴天", "雨天", "多云", "阵雨", "雷暴", "预报",
    "多少度", "几度", "降温", "升温",
)
_TIME_KW = (
    "日期", "今天", "明天", "后天", "几点", "时间", "星期", "几号",
    "哪一天", "现在", "当前", "此刻",
)
_CODE_KW = (
    "写代码", "写python", "写 python", "运行代码", "执行代码",
    "计算", "脚本", "python代码", "shell脚本", "bash脚本",
    "编程", "函数", "算法", "数据处理", "数据分析",
    "格式化", "转换格式", "转格式", "excel处理", "csv处理",
    "写一个", "帮我写个", "写段",
)
_KB_KW = (
    "根据文档", "从知识", "知识库", "上传", "文档里", "文档中",
    "文件里", "文件中", "查文档", "检索文档",
)
_NEWS_KW = (
    "新闻", "最新消息", "今日快讯", "快讯", "头条",
    "股价", "汇率", "市值", "油价",
)

_INTENT_TABLE: list[tuple[tuple[str, ...], tuple[str, ...], str, float]] = [
    (_WEATHER_KW, (), "weather_query", 0.85),
    (_TIME_KW, ("天气",), "weather_query", 0.9),
    (_TIME_KW, (), "time_query", 0.9),
    (_CODE_KW, ("python",), "code_task", 0.95),
    (_CODE_KW, ("shell",), "code_task", 0.95),
    (_CODE_KW, ("代码",), "code_task", 0.9),
    (_CODE_KW, ("脚本",), "code_task", 0.9),
    (_KB_KW, (), "knowledge_query", 0.85),
    (_NEWS_KW, (), "news_query", 0.8),
]

_INTENT_TO_DISABLED: dict[str, list[str]] = {
    "weather_query":  [*ALL_SANDBOX_TOOLS, *ALL_MULTIMODAL_TOOLS],
    "time_query":      [*ALL_SANDBOX_TOOLS, *ALL_MULTIMODAL_TOOLS, "kb_search", "web_search"],
    "code_task":       [*ALL_MULTIMODAL_TOOLS, "web_search"],
    "knowledge_query": [*ALL_SANDBOX_TOOLS, *ALL_MULTIMODAL_TOOLS],
    "news_query":      [*ALL_SANDBOX_TOOLS, *ALL_MULTIMODAL_TOOLS, "kb_search"],
    "multimodal_query": [*ALL_SANDBOX_TOOLS],
    "default":         [],
}

_INTENT_TO_HINT: dict[str, str] = {
    "weather_query":   "[本轮意图: 天气/温度查询] web_search 已内置精准天气 API 路由，请直接用。严禁用 sandbox 系列工具查天气。",
    "time_query":      "[本轮意图: 时间/日期查询] 系统已注入当前时间(见 [当前时间])，「现在几点/今天几号/星期几」直接据此回答，无需调用任何工具；仅节假日等事实性日期问题才需联网。",
    "code_task":       "[本轮意图: 代码/计算任务] 直接用 sandbox_python 或 sandbox_execute，不需要联网搜索。",
    "knowledge_query": "[本轮意图: 知识库查询] 请先尝试 kb_search 从内部知识库检索。",
    "news_query":      "[本轮意图: 新闻/实时信息] 请用 web_search 联网检索。",
    "multimodal_query": "[本轮意图: 多模态处理] 请用 multimodal 系列工具处理图片。",
    "default":         "",
}


def _has_any(q: str, kws: tuple[str, ...]) -> bool:
    return any(kw.lower() in q.lower() for kw in kws)


def _has_city(q: str) -> bool:
    return any(c in q for c in _WEATHER_CITIES)


def classify_intent(query: str) -> tuple[str, float]:
    q = query.strip()
    has_city = _has_city(q)

    for kws, must_have, intent, conf in _INTENT_TABLE:
        if _has_any(q, kws):
            if must_have and not _has_any(q, must_have):
                continue
            if intent == "weather_query" and has_city:
                conf = min(1.0, conf + 0.1)
            return (intent, conf)

    return ("default", 0.5)


def route(query: str) -> QueryRoutingResult:
    intent, confidence = classify_intent(query)
    return QueryRoutingResult(
        intent=intent,
        confidence=confidence,
        disabled_tools=list(_INTENT_TO_DISABLED.get(intent, [])),
        scene_hint=_INTENT_TO_HINT.get(intent, ""),
        recommended_tools=[],
        metadata={"query_length": len(query)},
    )


if __name__ == "__main__":
    tests = [
        "明天杭州天气怎么样",
        "北京今天多少度",
        "今天几号",
        "帮我写Python脚本算CSV",
        "根据文档回答",
        "最近A股行情",
        "你好啊",
        "今天日期",
    ]
    for q in tests:
        r = route(q)
        truncated = (
            f"[{','.join(r.disabled_tools[:3])}...]"
            if len(r.disabled_tools) > 3
            else f"{r.disabled_tools}"
        )
        print(f"  '{q}' → {r.intent:16s} conf={r.confidence:.2f} disabled={truncated}")