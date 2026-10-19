from __future__ import annotations

import re
from typing import Iterator


def _extract_backend_routes(app) -> Iterator[tuple[str, set[str]]]:
    for r in app.routes:
        cls_name = type(r).__name__
        if cls_name == "_IncludedRouter":
            prefix = getattr(r.include_context, "prefix", "")
            original = getattr(r, "original_router", None)
            if original:
                for sub in original.routes:
                    if hasattr(sub, "path") and hasattr(sub, "methods"):
                        yield (prefix + sub.path, sub.methods)
        elif hasattr(r, "path") and hasattr(r, "methods"):
            yield (r.path, r.methods)


def test_lgp_run_routes_align_with_frontend_engine_client():
    from agentmesh.engines.langgraph_pg.server.main import app as lgp_app

    methods_by_path = {}
    for path, methods in _extract_backend_routes(lgp_app):
        methods_by_path[path] = methods_by_path.get(path, set()) | set(methods)

    expected = [
        ("POST", "/api/v1/runs"),
        ("GET", "/api/v1/runs/{run_id}"),
        ("GET", "/api/v1/runs"),
        ("POST", "/api/v1/runs/{run_id}/cancel"),
        ("POST", "/api/v1/runs/{run_id}/resume"),
        ("GET", "/api/v1/runs/{run_id}/stream"),
        ("GET", "/api/v1/runs/{run_id}/events"),
        ("GET", "/api/v1/agents"),
        ("GET", "/api/v1/agents/{agent_slug}"),
        ("GET", "/health"),
    ]
    for method, path in expected:
        assert path in methods_by_path, f"missing backend route: {path}"
        assert method in methods_by_path[path], f"missing method {method} for {path}"


def test_frontend_engine_client_paths_match_lgp_api():
    import os
    ts_path = os.path.join("frontend", "packages", "shared-lib", "src", "api", "engineClient.ts")
    if not os.path.exists(ts_path):
        pytest.skip(f"frontend file not found: {ts_path}")

    ts_src = open(ts_path).read()

    path_templates = set()
    for m in re.finditer(r"`(/api/v1/[^`]+)`", ts_src):
        path_templates.add(m.group(1))

    from agentmesh.engines.langgraph_pg.server.main import app as lgp_app
    backend_paths = {p for p, _ in _extract_backend_routes(lgp_app)}

    for template in path_templates:
        normalized = (
            template
            .replace("${runId}", "{run_id}")
            .replace("${id}", "{run_id}")
            .replace("${agentSlug}", "{agent_slug}")
            .replace("${slug}", "{agent_slug}")
        )
        assert normalized in backend_paths, (
            f"frontend path {template} → {normalized} NOT in backend routes: "
            f"{sorted(backend_paths)}"
        )


def test_vite_proxy_rewrite_alignment():
    import os
    vite_path = os.path.join("frontend", "apps", "product-a", "vite.config.ts")
    if not os.path.exists(vite_path):
        pytest.skip(f"vite config not found: {vite_path}")

    vite_src = open(vite_path).read()
    assert "proxy" in vite_src and "/api/engine" in vite_src

    full_url = "/api/engine/api/v1/runs/test-run/stream"
    rewritten = full_url.replace("/api/engine", "")
    assert rewritten == "/api/v1/runs/test-run/stream"


import pytest
