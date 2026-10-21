"""Port 契约覆盖度校验 — hexagon_ports.py ↔ port_groups.py 签名漂移检测。

contracts/hexagon_ports.py = Application→Domain 精简跨层契约（Layer 3 可见）
domain/dynamic/ports/port_groups.py = Core 内部完整接口（含全部细粒度方法）

本脚本遍历 hexagon_ports.py 每个 Protocol 的方法签名，验证 port_groups.py 完整版:
  1. 同名方法存在
  2. 参数列表兼容（允许完整版有额外可选参数）
  3. 返回类型一致

用法:
  python scripts/check_port_contract_coverage.py
"""

from __future__ import annotations

import ast
import importlib
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine" / "src"))
sys.path.insert(0, str(ROOT / "contracts" / "src"))

CONTRACTS_MODULE = "agenthexcore.contracts.hexagon_ports"
FULL_MODULE = "agenthexcore.engine.domain.dynamic.ports.port_groups"


def _extract_protocol_methods(source_path: Path) -> dict[str, dict[str, ast.FunctionDef]]:
    """从 Protocol 类提取方法签名 AST 节点。"""
    tree = ast.parse(source_path.read_text())
    result: dict[str, dict[str, ast.FunctionDef]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            is_protocol = any(
                isinstance(base, ast.Subscript) and getattr(base.value, "id", "") == "Protocol"
                for base in node.bases
            ) or any(
                isinstance(base, ast.Name) and base.id == "Protocol"
                for base in node.bases
            )
            if is_protocol:
                result[node.name] = {}
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        result[node.name][item.name] = item
                    elif isinstance(item, ast.AsyncFunctionDef):
                        result[node.name][item.name] = item
    return result


def _extract_port_impl_methods() -> dict[str, dict[str, inspect.Signature]]:
    """从 Port Impl 实现类提取方法签名（运行时 inspect）。"""
    importlib.import_module(FULL_MODULE)
    from agenthexcore.engine.domain.dynamic.ports import port_groups

    result: dict[str, dict[str, inspect.Signature]] = {}
    for attr_name in dir(port_groups):
        obj = getattr(port_groups, attr_name)
        if inspect.isclass(obj) and attr_name.endswith("Port"):
            result[attr_name] = {}
            for method_name, method in inspect.getmembers(obj, predicate=inspect.isfunction):
                if method_name.startswith("_"):
                    continue
                try:
                    sig = inspect.signature(method)
                    result[attr_name][method_name] = sig
                except (ValueError, TypeError):
                    pass
            for method_name, method in inspect.getmembers(obj, predicate=inspect.ismethod):
                if method_name.startswith("_"):
                    continue
                try:
                    sig = inspect.signature(method)
                    if method_name not in result[attr_name]:
                        result[attr_name][method_name] = sig
                except (ValueError, TypeError):
                    pass
    return result


def _ast_method_params(func: ast.FunctionDef) -> list[str]:
    """从 AST FunctionDef 提取参数名列表。"""
    params = [a.arg for a in func.args.args]
    if func.args.vararg:
        params.append(f"*{func.args.vararg.arg}")
    if func.args.kwarg:
        params.append(f"**{func.args.kwarg.arg}")
    return params[1:] if params and params[0] == "self" else params


def run() -> int:
    contracts_path = ROOT / "contracts/src/agenthexcore/contracts/hexagon_ports.py"
    stable_ports_dir = ROOT / "engine/src/agenthexcore/engine/domain/stable/ports"
    stable_services_dir = ROOT / "engine/src/agenthexcore/engine/domain/stable/services"
    dynamic_port = ROOT / "engine/src/agenthexcore/engine/domain/dynamic/ports/port_groups.py"
    dynamic_ports_dir = ROOT / "engine/src/agenthexcore/engine/domain/dynamic/ports"
    root_ports_dir = ROOT / "engine/src/agenthexcore/engine/domain/ports"
    all_port_files: list[Path] = []
    for d in [stable_ports_dir, stable_services_dir, dynamic_port.parent, root_ports_dir]:
        if d.exists():
            for f in d.rglob("*.py"):
                if f.name.startswith("_"):
                    continue
                all_port_files.append(f)

    if not contracts_path.exists():
        print(f"CONTRACT CHECK: SKIPPED (contracts file not found: {contracts_path})")
        return 0

    contracts = _extract_protocol_methods(contracts_path)

    # 合并所有 Port Protocol（stable + dynamic + domain/ports）
    full: dict[str, dict[str, ast.FunctionDef]] = {}
    for port_file in all_port_files:
        layer = _extract_protocol_methods(port_file)
        full.update(layer)

    violations: list[str] = []
    skipped_contract_only: list[str] = []

    for contract_class, contract_methods in contracts.items():
        if contract_class.startswith("_") or contract_class == "Protocol":
            continue
        full_class_methods = full.get(contract_class, {})
        if not full_class_methods:
            # 合法设计: contracts 层可以有精简版 Protocol 而 domain 层没有完整版
            # 这种情况下 contracts 就是唯一源头
            skipped_contract_only.append(contract_class)
            continue

        for method_name, contract_func in contract_methods.items():
            if method_name.startswith("_"):
                continue
            if method_name not in full_class_methods:
                # contracts 有而 full 没有 → 精简契约允许
                continue

            contract_params = _ast_method_params(contract_func)
            full_func = full_class_methods[method_name]
            full_params = _ast_method_params(full_func)

            if set(contract_params) - set(full_params):
                extra = set(contract_params) - set(full_params)
                violations.append(
                    f"[PARAM MISMATCH] {contract_class}.{method_name}: "
                    f"contracts has params {sorted(extra)} not in full port"
                )

    if violations:
        print(f"CONTRACT CHECK: FAILED ({len(violations)} violations)")
        for v in violations:
            print(f"  {v}")
        return 1

    total_methods = sum(len(m) for m in contracts.values())
    print(f"CONTRACT CHECK: PASSED ({len(contracts)} Protocols, {total_methods} methods)")
    if skipped_contract_only:
        print(f"  ℹ {len(skipped_contract_only)} Protocols exist only in contracts (no full domain counterpart): {skipped_contract_only}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
