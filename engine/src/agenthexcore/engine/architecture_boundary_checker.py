"""硬边界静态检查工具 — 方案2架构铁律的编译期验证。

三条硬边界 + 一条铁律：
1. Adapter ↔ Core: Adapter 层不能直接 import domain 内部 services 实现
2. Application ↔ Domain: Application 层只能 import Port 协议 (domain.stable.ports / domain.dynamic.ports
   / domain.ports / contracts.hexagon_ports)，不能 import domain.stable.services / domain.dynamic.services
   内部实现，也不能从 domain.dynamic 顶层 import 其 re-export 的 Service 类
3. Core 内部: stable 不能 import dynamic；Core 不能 import contracts.observability 等基础设施层
4. EngineOrchestrator 专属: 允许延迟 import 稳定域/动态域内部实现（通过 Provider 工厂模式）

豁免规则 (EXEMPT_PATHS):
  - `*.pyi` stub 文件
  - `__init__.py` 的 re-export（作为公共 API 出口的 domain/__init__.py 等）
  - `conftest.py` 和 `tests/` 目录
  - TYPE_CHECKING 块内的 import（仅静态类型提示，不触发运行时依赖）
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

EXEMPT_PATHS = (
    "conftest.py",
    "/tests/",
)

ALLOWED_APP_DYNAMIC_REEXPORTS = {
    "DynamicPortBundle",
    "get_dynamic_bundle",
    "get_circuit_breaker_store",
    "PlanningPort",
    "CollaborationPort",
    "SemanticPort",
    "InterventionPort",
}

ALLOWED_APP_STABLE_REEXPORTS = {
    "CoreFacade",
    "get_core_facade",
    "get_core_facade_with_clock",
    "get_default_governance",
    "PermissionPort",
    "QuotaPort",
    "ConsistencyPort",
    "DataModelPort",
    "EngineServicePort",
    "ToolRiskPort",
}

ALLOWED_APP_DOMAIN_TOP = (
    "agenthexcore.engine.domain.ports.",
    "agenthexcore.engine.domain.entities.",
    "agenthexcore.engine.domain.value_objects.",
    "agenthexcore.engine.domain.stable.ports.",
    "agenthexcore.engine.domain.dynamic.ports.",
)


RULES: list[dict] = [
    {
        "name": "adapter_no_domain_services",
        "description": "Adapter/Agents 层不能直接 import domain.services / domain.stable.services / domain.dynamic.services",
        "violates_paths": [
            "agenthexcore.engine.server.",
            "agenthexcore.engine.interfaces.",
            "agenthexcore.engine.protocol.",
            "agenthexcore.engine.adapters.",
            "agenthexcore.engine.agents.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.services.",
            "agenthexcore.engine.domain.stable.services.",
            "agenthexcore.engine.domain.dynamic.services.",
        ],
    },
    {
        "name": "adapter_no_infrastructure",
        "description": "Adapter/Agents 层不能直接 import infrastructure 内部实现，必须通过 EngineOrchestrator 或 Port 协议",
        "violates_paths": [
            "agenthexcore.engine.adapters.",
            "agenthexcore.engine.agents.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.infrastructure.",
        ],
    },
    {
        "name": "application_no_domain_services",
        "description": "Application 层不能 import domain.stable.services / domain.dynamic.services / domain.services 顶层老路径",
        "violates_paths": [
            "agenthexcore.engine.application.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.stable.services.",
            "agenthexcore.engine.domain.dynamic.services.",
            "agenthexcore.engine.domain.services.",
        ],
    },
    {
        "name": "application_no_dynamic_service_reexport",
        "description": "Application 层不能从 domain.dynamic 顶层 import 非 Port 协议的 Service (DagPlanBuilder, ComplexityEstimator, Replanner, FederationRouter, BoundedCollaborationOrchestrator, BuildPlanInput 等)",
        "violates_paths": [
            "agenthexcore.engine.application.",
        ],
        "forbidden_module": "agenthexcore.engine.domain.dynamic",
        "allowed_names": ALLOWED_APP_DYNAMIC_REEXPORTS,
    },
    {
        "name": "application_no_stable_service_reexport",
        "description": "Application 层不能从 domain.stable 顶层 import 非 Port 协议的 Service (GovernanceEngine, TokenGovernor, AgentMarket, UnifiedReconciler 等) — 必须通过 CoreFacadePort 访问",
        "violates_paths": [
            "agenthexcore.engine.application.",
        ],
        "forbidden_module": "agenthexcore.engine.domain.stable",
        "allowed_names": ALLOWED_APP_STABLE_REEXPORTS,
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
    {
        "name": "dynamic_no_stable_internal",
        "description": "动态域不能 import 稳定域内部 services 实现 — 必须通过 CoreFacadePort Port 协议访问",
        "violates_paths": [
            "agenthexcore.engine.domain.dynamic.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.stable.services.",
        ],
    },
    {
        "name": "core_no_domain_services_top",
        "description": "Core 内部所有代码都不能 import domain.services 顶层老路径 — 必须分流到 stable.services 或 dynamic.services",
        "violates_paths": [
            "agenthexcore.engine.domain.stable.services.",
            "agenthexcore.engine.domain.dynamic.services.",
        ],
        "forbidden_imports": [
            "agenthexcore.engine.domain.services.",
        ],
    },
    {
        "name": "core_no_contracts_infra",
        "description": "Core 层不能 import contracts.observability / contracts.llm / contracts.storage 等基础设施层",
        "violates_paths": [
            "agenthexcore.engine.domain.",
        ],
        "forbidden_imports": [
            "agenthexcore.contracts.observability.",
            "agenthexcore.contracts.llm.",
            "agenthexcore.contracts.storage.",
            "agenthexcore.contracts.auth.",
            "agenthexcore.contracts.knowledge.",
        ],
    },
]


def _is_exempt(filepath: str) -> bool:
    return any(ep in filepath for ep in EXEMPT_PATHS)


TYPE_CHECKING_FORBIDDEN_SUBSTRINGS = (
    ".services.",
    ".services",
)


def _collect_typing_checking_nodes(tree: ast.AST) -> set[str]:
    typing_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for child in ast.walk(node):
                if isinstance(child, ast.ImportFrom) and child.module:
                    typing_modules.add(child.module)
                elif isinstance(child, ast.Import):
                    for alias in child.names:
                        typing_modules.add(alias.name)
    return typing_modules


def _is_typing_checking_safe(module: str) -> bool:
    """TYPE_CHECKING 块仅豁免 Port 协议 import — services 内部实现即使在 TYPE_CHECKING 也禁止。"""
    if any(sub in module for sub in TYPE_CHECKING_FORBIDDEN_SUBSTRINGS):
        return False
    return True


def _module_level_imports(tree: ast.AST) -> list[ast.stmt]:
    """只返回 module-level 的 Import / ImportFrom 节点（排除函数/类体内的延迟 import）。"""
    imports: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(node)
    return imports


def check_file(filepath: Path) -> list[tuple[str, str, int]]:
    violations: list[tuple[str, str, int]] = []
    try:
        tree = ast.parse(filepath.read_text())
    except (SyntaxError, UnicodeDecodeError):
        return violations

    if _is_exempt(str(filepath)):
        return violations

    module_path = _derive_module_path(filepath)
    if module_path is None:
        return violations

    typing_checking = _collect_typing_checking_nodes(tree)
    module_imports = _module_level_imports(tree)

    for rule in RULES:
        if not any(module_path.startswith(vp) for vp in rule["violates_paths"]):
            continue

        if "forbidden_imports" in rule:
            for node in module_imports:
                if isinstance(node, ast.ImportFrom) and node.module:
                    for forbidden in rule["forbidden_imports"]:
                        if node.module.startswith(forbidden):
                            if node.module in typing_checking and _is_typing_checking_safe(node.module):
                                continue
                            violations.append((rule["name"], f"from {node.module} import ...", node.lineno))
                            break
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        for forbidden in rule["forbidden_imports"]:
                            if alias.name.startswith(forbidden):
                                if alias.name in typing_checking and _is_typing_checking_safe(alias.name):
                                    continue
                                violations.append((rule["name"], f"import {alias.name}", node.lineno))
                                break

        elif "forbidden_module" in rule:
            fm = rule["forbidden_module"]
            allowed = rule.get("allowed_names", set())
            for node in module_imports:
                if isinstance(node, ast.ImportFrom) and node.module == fm:
                    for alias in node.names:
                        if alias.name not in allowed and not alias.name.startswith("_"):
                            if node.module in typing_checking and _is_typing_checking_safe(node.module):
                                continue
                            violations.append((rule["name"], f"from {fm} import {alias.name}", node.lineno))

    return violations


def _derive_module_path(filepath: Path) -> str | None:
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