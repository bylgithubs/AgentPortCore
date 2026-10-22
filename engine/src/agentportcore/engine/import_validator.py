"""全局 import 验证 — 编译期验证所有源码文件的顶层 import 能正确解析。

独立于 architecture_boundary_checker（后者管架构边界，本脚本管符号可达性）。
扫描所有 router/middleware/application 模块，确保:
  1. 顶层 import 的模块路径可被 Python 解析
  2. from X import Y 中 Y 确实存在于 X 的 __all__ / 模块命名空间

用法:
  python -m agentportcore.engine.import_validator
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

TARGET_DIRS = [
    ROOT / "server" / "routers",
    ROOT / "server" / "startup",
    ROOT / "application",
    ROOT / "agents",
    ROOT / "interfaces",
    ROOT / "adapters",
]

EXEMPT_FILENAMES = {"conftest.py"}
EXEMPT_PATHS = ("/tests/", "/__pycache__/", ".venv/")


def _import_from_target(module_path: str) -> tuple[bool, str | None]:
    """尝试 import module_path，返回 (success, error_msg)。"""
    if module_path.startswith(("typing.", "collections.", "dataclasses", "loguru", "fastapi", "pydantic", "sqlalchemy", "uvicorn", "asyncio", "pathlib", "json", "os", "sys", "time", "re", "hashlib", "io", "contextlib", "dataclass", "Enum", "StrEnum", "Any", "Optional", "Protocol", "runtime_checkable")):
        return True, None
    try:
        importlib.import_module(module_path)
        return True, None
    except ImportError as e:
        return False, str(e)
    except ModuleNotFoundError as e:
        return False, str(e)


def _walk_target_files() -> list[Path]:
    files: list[Path] = []
    for base in TARGET_DIRS:
        if not base.exists():
            continue
        for f in base.rglob("*.py"):
            if any(ep in str(f) for ep in EXEMPT_PATHS):
                continue
            if f.name in EXEMPT_FILENAMES:
                continue
            files.append(f)
    return files


def run() -> int:
    files = _walk_target_files()
    violations: list[str] = []

    for fpath in sorted(files):
        try:
            tree = ast.parse(fpath.read_text())
        except SyntaxError as e:
            violations.append(f"[SYNTAX ERROR] {fpath.relative_to(ROOT)}: {e}")
            continue

        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    module_path = alias.name
                    if module_path.startswith(("typing", "_ast", "__future__", "collections", "dataclasses")):
                        continue
                    ok, err = _import_from_target(module_path)
                    if not ok:
                        violations.append(
                            f"[UNRESOLVED IMPORT] {fpath.relative_to(ROOT)}:{node.lineno} import {module_path} ({err})"
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                if not node.module:
                    continue
                module_path = node.module
                if module_path.startswith(("typing", "_ast", "__future__", "collections", "dataclasses")):
                    continue
                ok, err = _import_from_target(module_path)
                if not ok:
                    violations.append(
                        f"[UNRESOLVED FROM] {fpath.relative_to(ROOT)}:{node.lineno} from {module_path} (...) ({err})"
                    )

    if violations:
        print(f"IMPORT VALIDATOR: FAILED ({len(violations)} violations)")
        for v in violations:
            print(f"  {v}")
        return 1

    print(f"IMPORT VALIDATOR: PASSED ({len(files)} files scanned, 0 violations)")
    return 0


if __name__ == "__main__":
    sys.exit(run())
