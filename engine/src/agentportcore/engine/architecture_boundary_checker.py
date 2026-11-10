"""硬边界静态检查工具 — 契约优先的双核心六边形架构铁律的编译期验证。

架构命名说明：
  本架构短名「双核心六边形架构」（Dual-Core Hexagonal Architecture, DCHA），
  别名「双核心端口-适配器架构」（Dual-Core Ports and Adapters Architecture），
  全名「契约优先的双核心六边形架构」（Contract-First Dual-Core Hexagonal Architecture, CFDCHA）。

  「六边形」与「端口-适配器」是 Alistair Cockburn 同一篇论文提出的同一个模式的两个名字：
  - 从实现视角叫 Ports and Adapters Architecture（端口-适配器架构）
  - 从几何视角叫 Hexagonal Architecture（六边形架构）
  本项目 Domain Core 按变化速率拆分为 stable + dynamic 双核心，是对经典六边形架构的核心增强。

层编号约定（数字越小越基础/越被依赖，Layer 0 = 地基）：
  Layer 4 产品消费层 (apps/ frontend/)
  Layer 3 适配器层 (server/ agents/ interfaces/ infrastructure/ protocol/ adapters/ orchestrator/ planning/)
  Layer 2 应用门面层 (EngineOrchestrator + deps.py + use_cases/)
  Layer 1 领域核心层 (domain/stable/ + domain/dynamic/ + domain/ports/ + domain/entities/)
  Layer 0 跨包契约层 (contracts/ + shared/)


十条铁律（1.0 → 2.0 迭代后）：

  Adapter ↔ Core
  ──────────────────────────────────────────
  Rule 1  adapter_no_domain_services
  Rule 2  adapter_no_dynamic_service_reexport   [2.0 新增]
  Rule 3  adapter_no_stable_service_reexport    [2.0 新增]

  Application ↔ Domain
  ──────────────────────────────────────────
  Rule 4  application_no_domain_services
  Rule 5  application_no_dynamic_service_reexport
  Rule 6  application_no_stable_service_reexport

  Core 内部 stable/dynamic 隔离
  ──────────────────────────────────────────
  Rule 7  stable_no_dynamic
  Rule 8  dynamic_no_stable_internal
  Rule 9  core_no_domain_services_top

  Core ↔ Contracts
  ──────────────────────────────────────────
  Rule 10 core_no_contracts_infra

合理豁免：
  - startup/ 目录：Service 注册 bootstrap（set_logger 等）
  - deps.py：DI 工厂延迟 import infrastructure 实现（Application 层唯一允许的 domain.service 访问入口）
  - contracts.observability：shared 横切关注点（Prometheus 指标），全层允许
  - TYPE_CHECKING 块 / __init__.py / tests/ / conftest.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

EXEMPT_PATHS = (
    "conftest.py",
    "/tests/",
    "/startup/",
    "/deps.py",
)

ALLOWED_ADAPTER_STABLE_REEXPORTS = {
    "get_core_facade",
    "get_core_facade_with_clock",
    "get_default_governance",
    "CoreFacade",
    "set_logger",
    "CoreFacadePort",
    "ConsistencyPort", "DataModelPort", "EngineServicePort",
    "PermissionPort", "QuotaPort",
    "AAIFGovernanceDefault",
    "AgentMarketCandidate",
    "Fingerprint",
    "PARAM_THRESHOLD_RULES",
    "governance",
    "RiskLevel",
    "RiskAssessment",
    "TokenBudget",
    "Verdict",
    "run_verifier",
    "agent_market",
    "tenant_resolver",
}

ALLOWED_ADAPTER_DYNAMIC_REEXPORTS = {
    "CollaborationPort", "InterventionPort", "PlanningPort", "SemanticPort",
    "CollaborationPortImpl", "InterventionPortImpl", "PlanningPortImpl", "SemanticPortImpl",
    "DynamicPortBundle",
    "get_dynamic_bundle", "get_circuit_breaker_store",
    "EvaluationSuite", "HumanReviewQueue",
    "BlackboardEntry", "execution_blackboard",
    "CircuitBreakerStateStore",
    "BuildPlanInput", "CollaborationState",
    "ComplexityLevel", "ComplexityAssessment",
    "BoundedCollaborationConfig", "BoundedCollaborationResult", "BoundedCollaborator",
    "EngineEndpoint",
}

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
    "CoreFacadePort",
    "get_core_facade",
    "get_core_facade_with_clock",
    "get_default_governance",
    "PermissionPort",
    "QuotaPort",
    "ConsistencyPort",
    "DataModelPort",
    "EngineServicePort",
}

ALLOWED_APP_DOMAIN_TOP = (
    "agentportcore.engine.domain.ports.",
    "agentportcore.engine.domain.entities.",
    "agentportcore.engine.domain.value_objects.",
    "agentportcore.engine.domain.stable.ports.",
    "agentportcore.engine.domain.dynamic.ports.",
)


RULES: list[dict] = [
    {
        "name": "adapter_no_domain_services",
        "description": "Adapter/Agents 层不能直接 import domain.services 内部实现 — 必须通过 Port 协议 / deps 工厂访问",
        "violates_paths": [
            "agentportcore.engine.server.",
            "agentportcore.engine.interfaces.",
            "agentportcore.engine.protocol.",
            "agentportcore.engine.adapters.",
            "agentportcore.engine.agents.",
        ],
        "forbidden_imports": [
            "agentportcore.engine.domain.services.",
            "agentportcore.engine.domain.stable.services.",
            "agentportcore.engine.domain.dynamic.services.",
        ],
    },
    {
        "name": "application_no_domain_services",
        "description": "Application 层不能直接 import domain.services 内部实现 — 必须通过 Port 协议 / deps 工厂访问",
        "violates_paths": [
            "agentportcore.engine.application.",
        ],
        "forbidden_imports": [
            "agentportcore.engine.domain.services.",
            "agentportcore.engine.domain.stable.services.",
            "agentportcore.engine.domain.dynamic.services.",
        ],
    },
    {
        "name": "application_no_dynamic_service_reexport",
        "description": "Application 层不能从 domain.dynamic 顶层 import 非 Port 协议的 Service (DagPlanBuilder, ComplexityEstimator, Replanner, FederationRouter, BoundedCollaborationOrchestrator, BuildPlanInput 等)",
        "violates_paths": [
            "agentportcore.engine.application.",
        ],
        "forbidden_module": "agentportcore.engine.domain.dynamic",
        "allowed_names": ALLOWED_APP_DYNAMIC_REEXPORTS,
    },
    {
        "name": "application_no_stable_service_reexport",
        "description": "Application 层不能从 domain.stable 顶层 import 非 Port 协议的 Service (GovernanceEngine, TokenGovernor, AgentMarket, UnifiedReconciler 等) — 必须通过 CoreFacadePort 访问",
        "violates_paths": [
            "agentportcore.engine.application.",
        ],
        "forbidden_module": "agentportcore.engine.domain.stable",
        "allowed_names": ALLOWED_APP_STABLE_REEXPORTS,
    },
    {
        "name": "adapter_no_dynamic_service_reexport",
        "description": "Adapter/Agents 层不能从 domain.dynamic 顶层 import Service 类 (DagPlanBuilder, BoundedCollaborationOrchestrator, ComplexityEstimator, FederationRouter, Replanner) — 必须通过 Port 协议 / deps 工厂访问；Port、工厂函数、数据容器(DTO/Enum)允许",
        "violates_paths": [
            "agentportcore.engine.server.",
            "agentportcore.engine.adapters.",
            "agentportcore.engine.interfaces.",
            "agentportcore.engine.agents.",
        ],
        "forbidden_module": "agentportcore.engine.domain.dynamic",
        "allowed_names": ALLOWED_ADAPTER_DYNAMIC_REEXPORTS,
    },
    {
        "name": "adapter_no_stable_service_reexport",
        "description": "Adapter/Agents 层不能从 domain.stable 顶层 import Service 类 (GovernanceEngine, TokenGovernor, AgentMarket, UnifiedReconciler 等) — 必须通过 CoreFacadePort 访问；CoreFacadePort 相关符号允许",
        "violates_paths": [
            "agentportcore.engine.server.",
            "agentportcore.engine.adapters.",
            "agentportcore.engine.interfaces.",
            "agentportcore.engine.agents.",
        ],
        "forbidden_module": "agentportcore.engine.domain.stable",
        "allowed_names": ALLOWED_ADAPTER_STABLE_REEXPORTS,
    },
    {
        "name": "stable_no_dynamic",
        "description": "稳定域不能 import 动态域",
        "violates_paths": [
            "agentportcore.engine.domain.stable.",
        ],
        "forbidden_imports": [
            "agentportcore.engine.domain.dynamic.",
        ],
    },
    {
        "name": "dynamic_no_stable_internal",
        "description": "动态域不能 import 稳定域内部 services 实现 — 必须通过 CoreFacadePort Port 协议访问",
        "violates_paths": [
            "agentportcore.engine.domain.dynamic.",
        ],
        "forbidden_imports": [
            "agentportcore.engine.domain.stable.services.",
        ],
    },
    {
        "name": "core_no_domain_services_top",
        "description": "Core 内部所有代码都不能 import domain.services 顶层老路径 — 必须分流到 stable.services 或 dynamic.services",
        "violates_paths": [
            "agentportcore.engine.domain.stable.services.",
            "agentportcore.engine.domain.dynamic.services.",
        ],
        "forbidden_imports": [
            "agentportcore.engine.domain.services.",
        ],
    },
    {
        "name": "core_no_contracts_infra",
        "description": "Core 层不能 import contracts.llm / contracts.storage / contracts.auth / contracts.knowledge — 这些是基础设施层（contracts.observability 是 shared 横切，允许）",
        "violates_paths": [
            "agentportcore.engine.domain.",
        ],
        "forbidden_imports": [
            "agentportcore.contracts.llm.",
            "agentportcore.contracts.storage.",
            "agentportcore.contracts.auth.",
            "agentportcore.contracts.knowledge.",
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
    return not any(sub in module for sub in TYPE_CHECKING_FORBIDDEN_SUBSTRINGS)


def _all_imports(tree: ast.AST) -> list[ast.stmt]:
    """递归返回所有 Import / ImportFrom 节点 — 包括函数/类体内的延迟 import。"""
    imports: list[ast.stmt] = []
    for node in ast.walk(tree):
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
    all_imports = _all_imports(tree)

    for rule in RULES:
        if not any(module_path.startswith(vp) for vp in rule["violates_paths"]):
            continue

        if "forbidden_imports" in rule:
            _FORBIDDEN_CACHE = [(fi, fi.rstrip(".")) for fi in rule["forbidden_imports"]]

            def _matches(name: str, _cache: list = _FORBIDDEN_CACHE) -> str | None:
                for fi_raw, fi_clean in _cache:
                    if name == fi_clean or name.startswith(fi_raw) or name.startswith(fi_clean + "."):
                        return fi_raw
                return None

            for node in all_imports:
                if isinstance(node, ast.ImportFrom) and node.module:
                    hit = _matches(node.module)
                    if hit and not (node.module in typing_checking and _is_typing_checking_safe(node.module)):
                        violations.append((rule["name"], f"from {node.module} import ...", node.lineno))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        hit = _matches(alias.name)
                        if hit and not (alias.name in typing_checking and _is_typing_checking_safe(alias.name)):
                            violations.append((rule["name"], f"import {alias.name}", node.lineno))

        elif "forbidden_module" in rule:
            fm = rule["forbidden_module"]
            allowed = rule.get("allowed_names", set())
            for node in all_imports:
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


def run(project_root: Path, return_details: bool = False) -> int | list[tuple[str, str, str, int]]:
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
        return all_violations if return_details else 0

    print(f"BOUNDARY CHECK: FAILED ({total_violations} violations)")
    for filepath, rule_name, import_stmt, lineno in all_violations:
        print(f"  [{rule_name}] {filepath}:{lineno} -> {import_stmt}")
    return all_violations if return_details else 1


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    sys.exit(run(root))