"""从 AgentHexCore FastAPI Adapter 导出 openapi.json。

用法: python frontend/scripts/export_openapi.py <output_path>
无论 cwd 在 AgentHexCore 根还是 frontend/ 下均可用。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _parent in (_HERE.parent, _HERE.parent.parent):
    _engine_src = _parent / "engine" / "src"
    if (_engine_src / "agenthexcore").is_dir():
        sys.path.insert(0, str(_engine_src))
        break

from agenthexcore.engine.adapters.fastapi_adapter import create_app


def main() -> None:
    out_path = sys.argv[1] if len(sys.argv) > 1 else "openapi.json"
    app = create_app()
    spec = app.openapi()
    with open(out_path, "w") as f:
        json.dump(spec, f, indent=2, ensure_ascii=False)
    print(f"Exported OpenAPI {spec.get('openapi')} to {out_path}")
    print(f"  paths: {len(spec.get('paths', {}))}")
    print(f"  schemas: {len(spec.get('components', {}).get('schemas', {}))}")


if __name__ == "__main__":
    main()
