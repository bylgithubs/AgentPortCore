from __future__ import annotations

import ast
import sys
from pathlib import Path


def main() -> int:
    mig_dir = Path("engine/src/agenthexcore/engine/infrastructure/postgres/migrations/versions")
    if not mig_dir.exists():
        print(f"[SKIP] No migrations dir at {mig_dir}")
        return 0

    empty: list[tuple[str, str]] = []
    for f in sorted(mig_dir.glob("*.py")):
        if f.name.startswith("_"):
            continue
        src = f.read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("upgrade", "downgrade"):
                body_src = ast.get_source_segment(src, node) or ""
                has_real_sql = any(
                    kw in body_src for kw in ("ALTER", "CREATE", "DROP", "INSERT", "op.", "sa.text", "execut")
                )
                if "pass" in body_src and not has_real_sql:
                    empty.append((f.name, node.name))

    if empty:
        print(f"[FAIL] {len(empty)} empty migration function(s):")
        for fname, fn in empty:
            print(f"  {fname} :: {fn}()")
        print("All migration upgrade/downgrade must contain real DDL/SQL — no bare `pass` allowed.")
        return 1

    print(f"[OK] All migrations in {mig_dir} have real DDL ({len(list(mig_dir.glob('*.py'))) - 1} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
