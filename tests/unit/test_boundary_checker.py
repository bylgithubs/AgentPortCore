"""架构边界检查器规则测试 — 九条铁律的正/反例验证。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "engine" / "src"))


def _make_temp_project(layout: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp(prefix="boundary_test_"))
    for rel_path, content in layout.items():
        fpath = root / rel_path
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content)
    return root


def _run_checker(root: Path) -> list[tuple[str, str, str, int]]:
    from agentportcore.engine.architecture_boundary_checker import run

    return run(root, return_details=True)


def _add_engine_src(root: Path) -> None:
    markers = [
        "engine/src/agentportcore/engine/__init__.py",
        "engine/src/agentportcore/engine/interfaces/__init__.py",
        "engine/src/agentportcore/engine/application/__init__.py",
        "engine/src/agentportcore/engine/application/deps.py",
        "engine/src/agentportcore/engine/domain/__init__.py",
        "engine/src/agentportcore/engine/domain/stable/__init__.py",
        "engine/src/agentportcore/engine/domain/stable/services/__init__.py",
        "engine/src/agentportcore/engine/domain/dynamic/__init__.py",
        "engine/src/agentportcore/engine/domain/dynamic/services/__init__.py",
        "engine/src/agentportcore/engine/contracts/__init__.py",
        "contracts/src/agentportcore/__init__.py",
        "contracts/src/agentportcore/contracts/__init__.py",
    ]
    for m in markers:
        f = root / m
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("")


class TestAdapterNoDomainServices:
    """Rule 1-3: Adapter 层不能碰 domain.services 内部实现。"""

    def test_adapter_imports_domain_service_impl(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/interfaces/router.py"
        f.write_text(
            "from agentportcore.engine.domain.stable.services.governance_engine import GovernanceEngine\n"
        )
        violations = _run_checker(root)
        adapter_violations = [v for v in violations if "adapter" in v[1] and "domain" in v[1]]
        assert len(adapter_violations) >= 1, f"Expected adapter violation, got: {violations}"

    def test_adapter_imports_via_module(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/interfaces/router.py"
        f.write_text("import agentportcore.engine.domain.dynamic.services.dag_plan_builder\n")
        violations = _run_checker(root)
        adapter_violations = [v for v in violations if "adapter" in v[1] and "domain" in v[1]]
        assert len(adapter_violations) >= 1, f"Expected adapter violation, got: {violations}"


class TestApplicationNoDomainServices:
    """Rule 4-6: Application 层不能直接 import domain.services（deps.py 豁免）。"""

    def test_application_direct_import_triggers_violation(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/application/use_case.py"
        f.write_text(
            "from agentportcore.engine.domain.dynamic.services.replanner import Replanner\n"
        )
        violations = _run_checker(root)
        app_violations = [v for v in violations if "application" in v[1]]
        assert len(app_violations) >= 1, f"Expected application violation, got: {violations}"

    def test_application_deps_py_is_exempt(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/application/deps.py"
        f.write_text(
            "from agentportcore.engine.domain.dynamic.services.replanner import Replanner\n"
        )
        violations = _run_checker(root)
        deps_violations = [v for v in violations if "application/deps.py" in v[0] and "replanner" in v[2]]
        assert len(deps_violations) == 0, f"deps.py should be exempt: {violations}"


class TestStableNoDynamic:
    """Rule 7: stable 层不能 import dynamic 层。"""

    def test_stable_leaks_into_dynamic(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/domain/stable/services/leaky.py"
        f.write_text(
            "from agentportcore.engine.domain.dynamic.services.dag_plan_builder import DagPlanBuilder\n"
        )
        violations = _run_checker(root)
        stable_violations = [v for v in violations if "stable_no_dynamic" in v[1]]
        assert len(stable_violations) >= 1, f"Expected stable_no_dynamic violation, got: {violations}"


class TestCoreNoContractsInfra:
    """Rule 9: Core 不能 import contracts.llm/storage/auth/knowledge（observability 豁免）。"""

    def test_core_leaks_contracts_infra(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/domain/stable/services/leaky2.py"
        f.write_text("from agentportcore.contracts.llm import LLMClient\n")
        violations = _run_checker(root)
        infra_violations = [v for v in violations if "core_no_contracts_infra" in v[1]]
        assert len(infra_violations) >= 1, f"Expected core_no_contracts_infra, got: {violations}"

    def test_core_imports_observability_is_allowed(self):
        root = _make_temp_project({})
        _add_engine_src(root)
        f = root / "engine/src/agentportcore/engine/domain/stable/services/ok.py"
        f.write_text("from agentportcore.engine.contracts.observability import get_metrics\n")
        violations = _run_checker(root)
        obs_violations = [v for v in violations if "observability" in v[0] and "infra" in v[1]]
        assert len(obs_violations) == 0, f"observability should be exempt: {violations}"


class TestRealProjectBaseline:
    """真实项目边界检查基线 — 必须 0 violations。"""

    def test_real_project_boundary_clean(self):
        project_root = Path(__file__).resolve().parent.parent.parent.parent
        violations = _run_checker(project_root)
        assert len(violations) == 0, (
            f"Real project has {len(violations)} boundary violations:\n"
            + "\n".join(f"  [{r}] {p}:{ln} → {imp}" for p, r, imp, ln in violations[:10])
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])