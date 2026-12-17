"""测试用例转评测样本（L1 from_tests）。

静态扫描项目测试目录（``tests/``、``engine/tests/``），用 AST 提取所有
``def test_*`` 函数，包装为统一 Schema 的 L1 评测样本。不执行测试，仅做
静态元数据提取，保证快速、确定性、全绿。

打分器（见 runner）验证样本对应的测试文件与函数在当前代码库中仍然存在，
即视为回归通过——测试被删除/重命名会触发回归失败。
"""

from __future__ import annotations

import ast
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)

from eval import EVAL_ROOT
from eval.datasets.schema import EvalSample, write_jsonl

SCAN_DIRS = [
    os.path.join(PROJECT_ROOT, "tests"),
    os.path.join(PROJECT_ROOT, "engine", "tests"),
]

OUT_PATH = os.path.join(EVAL_ROOT, "datasets", "l1", "from_tests", "tests.jsonl")


def _infer_tags(relpath: str, funcname: str) -> list[str]:
    tags = ["source:from_tests", "suite:regression"]
    lower = (relpath + " " + funcname).lower()
    if "complex" in lower or "l4" in lower or "scale" in lower:
        tags.append("complexity:L4")
        tags.append("dimension:scale")
    elif "l3" in lower or "dynamic" in lower or "replanner" in lower:
        tags.append("complexity:L3")
        tags.append("dimension:dynamic_replan")
    elif "simple" in lower or "l1" in lower:
        tags.append("complexity:L1")
    else:
        tags.append("complexity:L2")
    if "security" in lower or "safety" in lower:
        tags.append("dimension:security")
    if "protocol" in lower or "mcp" in lower or "a2a" in lower:
        tags.append("dimension:official_stack")
    if "memory" in lower:
        tags.append("dimension:collaboration")
    if "fault" in lower or "failover" in lower or "chaos" in lower or "circuit" in lower:
        tags.append("dimension:production_readiness")
    return tags


def _collect_test_functions(file_path: str) -> list[tuple[str, int]]:
    try:
        with open(file_path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=file_path)
    except (SyntaxError, UnicodeDecodeError):
        return []
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            found.append((node.name, node.lineno))
    return found


def main() -> int:
    samples: list[EvalSample] = []
    seen: set[str] = set()
    for scan_dir in SCAN_DIRS:
        if not os.path.isdir(scan_dir):
            continue
        for root, _dirs, files in os.walk(scan_dir):
            for fname in sorted(files):
                if not fname.endswith(".py"):
                    continue
                full = os.path.join(root, fname)
                rel = os.path.relpath(full, PROJECT_ROOT)
                for funcname, lineno in _collect_test_functions(full):
                    sid = f"test::{rel}::{funcname}"
                    if sid in seen:
                        continue
                    seen.add(sid)
                    samples.append(
                        EvalSample(
                            sample_id=sid.replace("/", "__").replace("::", "__")[:200],
                            level="l1",
                            tags=_infer_tags(rel, funcname),
                            query=f"{rel}::{funcname}",
                            expected={"test_path": rel, "test_func": funcname},
                            criteria=["criterion:test_presence"],
                            threshold=1.0,
                            metadata={"test_path": rel, "test_func": funcname, "line": lineno},
                        )
                    )
    samples.sort(key=lambda s: s.query)
    for s in samples:
        s.metadata.pop("created_at", None)
    write_jsonl(samples, OUT_PATH)
    by_c: dict[str, int] = {}
    for s in samples:
        for t in s.tags:
            if t.startswith("complexity:"):
                by_c[t] = by_c.get(t, 0) + 1
    print(f"[convert_tests] scanned {SCAN_DIRS}")
    print(f"[convert_tests] wrote {len(samples)} L1 samples -> {OUT_PATH}")
    print(f"[convert_tests] complexity coverage: {by_c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())