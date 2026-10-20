"""硬边界静态检查工具 — 方案2架构铁律的编译期验证。

三条硬边界：
1. Adapter ↔ Core: Adapter 层 (engine/server, engine/interfaces, engine/protocol) 不能直接 import domain 内部模块
2. Application ↔ Domain: Application 层 只能 import domain.stable / domain.dynamic / domain.entities / domain.value_objects
3. Core 内部: stable 不能 import dynamic
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


RULES: list[dict] = [
    {
        "name": "adapter_no_direct_domain_import",
        "description": "Adapter 层不能直接 import domain.services 具体实现（允许 domain.ports  Port 契约）",
        "violates_paths": [
            "agenthexcore.engine.server.",
            "agenthexcore.engine.interfaces.",
            "agenthexcore.engine.protocol.",
            "agenthexcore.engine.adapters.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.services.",
            "agenthexcore.engine.domain.stable.services.",
            "agenthexcore.engine.domain.dynamic.services.",
        ],
    },
    {
        "name": "adapter_no_infrastructure_import",
        "description": "Adapter 层不能直接 import infrastructure 内部实现，必须通过 EngineOrchestrator",
        "violates_paths": [
            "agenthexcore.engine.adapters.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.infrastructure.",
        ],
    },
    {
        "name": "application_indirect_domain_services",
        "description": "Application 层不能直接 import domain.services，需通过 domain.stable / domain.dynamic",
        "violates_paths": [
            "agenthexcore.engine.application.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.services.",
        ],
    },
    {
        "name": "stable_no_dynamic",
        "description": "稳定域不能 import 动态域",
        "violates_paths": [
            "agenthexcore.engine.domain.stable.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.dynamic.",
        ],
    },
]


def check_file(filepath: Path) -> list[tuple[str, str, int]]:
    """检查单个 Python 文件的边界违规，返回 [(rule_name, import_stmt, lineno), ...]。"""
    violations: list[tuple[str, str, int]] = []
    try:
        tree = ast.parse(filepath.read_text())
    except (SyntaxError, UnicodeDecodeError):
        return violations

    module_path = _derive_module_path(filepath)

    if module_path is None:
        return violations

    for rule in RULES:
        if not any(module_path.startswith(vp) for vp in rule["violates_paths"]):
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for forbidden in rule["forbidden_imports"]:
                    if node.module.startswith(forbidden):
                        violations.append((rule["name"], f"from {node.module} import ...", node.lineno))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    for forbidden in rule["forbidden_imports"]:
                        if alias.name.startswith(forbidden):
                            violations.append((rule["name"], f"import {alias.name}", node.lineno))

    return violations


def _derive_module_path(filepath: Path) -> str | None:
    """从文件路径推导 Python 模块路径。"""
    src_markers = ["src/"]
    for marker in src_markers:
        if marker in str(filepath):
            idx = str(filepath).index(marker) + len(marker)
            rel = str(filepath)[idx:]
            if rel.endswith(".py"):
                rel = rel[:-3]
            mod = rel.replace("/", ".")
            if mod.endswith(".__init__"):
                mod = mod[: -len(".__init__")]
            return mod
    return None


def run(project_root: Path) -> int:
    """全量扫描项目，返回违规数量（0 = 全部通过）。"""
    src_dirs = [
        project_root / "engine" / "src",
        project_root / "contracts" / "src",
    ]

    total_violations = 0
    all_violations: list[tuple[str, str, str, int]] = []

    for src_dir in src_dirs:
        if not src_dir.exists():
            continue
        for pyfile in src_dir.rglob("*.py"):
            if "__pycache__" in str(pyfile):
                continue
            violations = check_file(pyfile)
            for rule_name, import_stmt, lineno in violations:
                all_violations.append((str(pyfile), rule_name, import_stmt, lineno))
                total_violations += 1

    if total_violations == 0:
        print("BOUNDARY CHECK: PASSED (0 violations)")
        return 0

    print(f"BOUNDARY CHECK: FAILED ({total_violations} violations)")
    for filepath, rule_name, import_stmt, lineno in all_violations:
        print(f"  [{rule_name}] {filepath}:{lineno} -> {import_stmt}")
    return 1


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    sys.exit(run(root))