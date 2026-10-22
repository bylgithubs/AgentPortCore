from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from agentportcore.engine.server.main import app


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate AgentPortCore OpenAPI spec")
    parser.add_argument("--output", "-o", type=Path, default=Path("docs/openapi.json"))
    parser.add_argument("--check", action="store_true", help="Exit 1 if spec changed")
    args = parser.parse_args()

    spec = app.openapi()
    new_json = json.dumps(spec, indent=2, ensure_ascii=False) + "\n"

    if args.check and args.output.exists():
        old = args.output.read_text()
        if old != new_json:
            print(f"[FAIL] OpenAPI spec changed — regenerate with: uv run python {sys.argv[0]} -o {args.output}")
            return 1
        print(f"[OK] OpenAPI spec unchanged ({len(spec['paths'])} paths, v{spec['info']['version']})")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(new_json)
    print(f"[OK] Wrote {len(spec['paths'])} paths to {args.output} (v{spec['info']['version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
