from __future__ import annotations

import logging
import re
from typing import Any

from loguru import logger

logger = logging.getLogger(__name__)


_WRITE_VERBS = (
    "insert", "update", "delete", "drop", "create", "alter", "truncate",
    "write", "save", "store", "modify", "set", "replace", "append",
    "写入", "更新", "删除", "创建", "修改", "保存", "新增", "插入", "清空",
)

_READ_VERBS = (
    "select", "query", "fetch", "read", "get", "list", "find", "search",
    "查询", "读取", "获取", "列表", "搜索", "查找",
)

_RESOURCE_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:from|into|update|table)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE), "table"),
    (re.compile(r"\b(?:from|into|update|table)\s+[\"']?([a-z_][a-z0-9_]*)[\"']?", re.IGNORECASE), "table"),
    (re.compile(r"/(api|v\d+)/([a-z_][a-z0-9_/]*)", re.IGNORECASE), "api"),
    (re.compile(r"(?:文件|file|路径|path)[:\s]+([a-zA-Z0-9_./\-]+\.[a-z]{1,5})", re.IGNORECASE), "file"),
    (re.compile(r"(?:表|table)[:\s]+([a-z_][a-z0-9_]*)", re.IGNORECASE), "table"),
    (re.compile(r"(?:redis|cache|key)[:\s]+([a-z_][a-z0-9_:]*)", re.IGNORECASE), "cache"),
]


def _extract_resources(description: str) -> tuple[set[str], set[str]]:
    """从任务描述中提取 (写资源集合, 读资源集合)."""
    desc = description or ""
    lower = desc.lower()

    is_write = any(verb in lower for verb in _WRITE_VERBS)
    is_read = any(verb in lower for verb in _READ_VERBS)

    write_resources: set[str] = set()
    read_resources: set[str] = set()

    for pattern, rtype in _RESOURCE_PATTERNS:
        for match in pattern.finditer(desc):
            resource = f"{rtype}:{match.group(1) if match.lastindex else match.group(0)}"
            if is_write:
                write_resources.add(resource)
            else:
                read_resources.add(resource)

    if not write_resources and not read_resources:
        keywords = re.findall(r"[a-z_][a-z0-9_]{2,}", lower)
        if keywords:
            resource = f"inferred:{keywords[0]}"
            if is_write:
                write_resources.add(resource)
            elif is_read:
                read_resources.add(resource)

    return write_resources, read_resources


def detect_resource_conflicts(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """检测资源冲突 — 可并行任务间的读写/写写冲突 (实施方案 4).

    冲突类型:
      - write-write: 两个并行任务写同一资源
      - write-read: 一个并行任务写, 另一个读同一资源

    Args:
        plan: {"tasks": [TaskSpec, ...], ...}

    Returns:
        [{"task_a": "...", "task_b": "...", "resource": "...", "type": "write-write"|"write-read"}]
    """
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    if not tasks:
        return []

    task_map: dict[str, dict[str, Any]] = {}
    for t in tasks:
        if isinstance(t, dict) and t.get("task_id"):
            task_map[t["task_id"]] = t

    task_ids = list(task_map.keys())
    depends: dict[str, set[str]] = {
        tid: set(task_map[tid].get("depends_on", [])) for tid in task_ids
    }

    def _has_dependency(a: str, b: str) -> bool:
        visited: set[str] = set()
        stack = list(depends.get(a, set()))
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            if node == b:
                return True
            stack.extend(depends.get(node, set()))
        return False

    conflicts: list[dict[str, Any]] = []
    for i in range(len(task_ids)):
        for j in range(i + 1, len(task_ids)):
            a, b = task_ids[i], task_ids[j]
            if _has_dependency(a, b) or _has_dependency(b, a):
                continue

            ta = task_map[a]
            tb = task_map[b]

            wa, ra = _extract_resources(ta.get("description", ""))
            wb, rb = _extract_resources(tb.get("description", ""))

            ww = wa & wb
            if ww:
                for r in ww:
                    conflicts.append({
                        "task_a": a,
                        "task_b": b,
                        "resource": r,
                        "type": "write-write",
                    })

            wr_ab = wa & rb
            for r in wr_ab:
                conflicts.append({
                    "task_a": a,
                    "task_b": b,
                    "resource": r,
                    "type": "write-read",
                })

            wr_ba = wb & ra
            for r in wr_ba:
                conflicts.append({
                    "task_a": b,
                    "task_b": a,
                    "resource": r,
                    "type": "write-read",
                })

    if conflicts:
        logger.warning(f"[resource_conflicts] detected {len(conflicts)} conflicts")
    return conflicts


__all__ = ["detect_resource_conflicts"]
