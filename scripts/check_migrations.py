"""Alembic Migration 质量门禁脚本

SOP — 所有 migration 开发必须遵守：

  ✅ op.execute(sa.text("...DDL..."))          — DDL / 无返回 SQL
  ✅ conn.execute(sa.text("...")).fetchone()   — 需要读取结果的查询 + sa.text 包裹
  ❌ conn.commit() / conn.rollback()            — Alembic 管理事务，禁止手动提交回滚
  ❌ conn.execute("raw SQL string")             — 必须用 sa.text 包裹防 SQL 注入

  智能多行检测：conn.execute 后 4 行内出现 sa.text → 自动视为安全封装，不报错。

用法：
  python scripts/check_migrations.py              # 仅静态 AST 扫描（毫秒级）
  python scripts/check_migrations.py --live       # + 真实数据库 live upgrade/downgrade
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from pathlib import Path

try:
    import fcntl
    _HAS_FCNTL = True
except ImportError:
    _HAS_FCNTL = False
    try:
        import msvcrt
        _HAS_MSVCRT = True
    except ImportError:
        _HAS_MSVCRT = False

DEFAULT_DSN = "postgresql://postgres:ahex@localhost:5432/ahex"
DEFAULT_SUPER_DSN = "postgresql://postgres:ahex@localhost:5432/postgres"

CRITICAL_TABLES_AFTER_UPGRADE = [
    "sessions",
    "tenants",
    "plans",
    "plan_steps",
    "knowledge_ingest_tasks",
    "alembic_version",
]



def _detect_schema(dsn: str) -> str:
    """从 PostgreSQL search_path 动态解析实际业务 schema (psycopg 同步版)。"""
    import psycopg as _psycopg
    try:
        with _psycopg.connect(dsn) as _conn, _conn.cursor() as _cur:
            _cur.execute("SELECT current_setting('search_path')")
            _sp = _cur.fetchone()[0]
            for _s in [x.strip().strip('"') for x in _sp.split(',')]:
                if _s in ('pg_catalog', 'information_schema'):
                    continue
                if _s.startswith('$'):
                    _cur.execute("SELECT current_user")
                    _val = _cur.fetchone()[0]
                    _s = _val
                _cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (_s,))
                if _cur.fetchone():
                    return _s
    except Exception:
        pass
    return "public"


def static_check(mig_dir: Path) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    errors: list[str] = []
    if not mig_dir.exists():
        return warnings, errors
    for f in sorted(mig_dir.glob("*.py")):
        if f.name.startswith("_"):
            continue
        src = f.read_text()
        lines = src.splitlines()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("upgrade", "downgrade"):
                body_src = ast.get_source_segment(src, node) or ""
                func_lineno = node.lineno
                has_real_sql = any(
                    kw in body_src for kw in ("ALTER", "CREATE", "DROP", "INSERT", "op.", "sa.text", "execut")
                )
                is_noop_pass = "pass" in body_src and not has_real_sql
                if is_noop_pass:
                    mod_doc = ast.get_docstring(tree) or ""
                    has_noop_explanation = "no-op" in mod_doc.lower() or "noop" in mod_doc.lower()
                    if has_noop_explanation:
                        continue
                    warnings.append(f"{f.name}::{node.name}:{func_lineno} (no-op pass, add docstring explanation)")
                for lineno, line in enumerate(lines[func_lineno - 1 :], start=func_lineno):
                    if "conn.commit()" in line or "conn.rollback()" in line:
                        errors.append(f"{f.name}::{node.name}:{lineno} (conn.commit/rollback forbidden)")
                    elif "conn.execute" in line:
                        idx = lineno - 1
                        window = "\n".join(lines[idx : idx + 4])
                        safe = ("sa.text" in window) or ("text(" in window)
                        if not safe:
                            errors.append(
                                f"{f.name}::{node.name}:{lineno} (raw conn.execute → use op.execute or wrap sa.text)"
                            )
    return warnings, errors


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged_env = {**os.environ, **(env or {})}
    return subprocess.run(cmd, cwd=str(cwd), env=merged_env, capture_output=True, text=True)


def live_check(dsn: str, super_dsn: str, cwd: Path) -> tuple[bool, list[str]]:
    import time as _time

    _lock_path = cwd / ".check_migrations.lock"
    if _lock_path.exists():
        _age = _time.time() - _lock_path.stat().st_mtime
        if _age > 1800:  # 30 min stale — 进程崩溃残留的 lock 文件自动清理
            print(f"[LIVE] stale lock detected ({_age:.0f}s old), removing...")
            _lock_path.unlink(missing_ok=True)
    _lock_fd = open(_lock_path, "w")
    try:
        if _HAS_FCNTL:
            fcntl.flock(_lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        elif _HAS_MSVCRT:
            msvcrt.locking(_lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            _lock_fd.write(str(os.getpid()))
            _lock_fd.flush()
    except (BlockingIOError, OSError):
        _lock_fd.close()
        return False, [f"Another check_migrations --live is running (lock={_lock_path})"]
    import psycopg

    issues: list[str] = []
    db_name = dsn.rsplit("/", 1)[-1].split("?")[0]

    print(f"[LIVE] target db={db_name}, cwd={cwd}")

    try:
        import psycopg
    except ImportError:
        return False, ["psycopg not installed — `pip install psycopg[binary]`"]

    _sync_dsn = dsn.replace("+asyncpg", "+psycopg")
    _psycopg_dsn = dsn.replace("+asyncpg://", "://").replace("+psycopg://", "://")

    # 1. Terminate + drop + recreate
    print("[LIVE] resetting database ...")
    try:
        admin = psycopg.connect(super_dsn)
        admin.autocommit = True
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        admin.execute(f"DROP DATABASE IF EXISTS {db_name}")
        admin.execute(f"CREATE DATABASE {db_name}")
        admin.close()

        # Re-create agentportcore schema (schema created by prod-init-db.py _ensure_business_schema)
        _init_conn = psycopg.connect(_psycopg_dsn)
        _init_conn.autocommit = True
        _init_cur = _init_conn.cursor()
        _init_cur.execute("SELECT current_user")
        _cur_user = _init_cur.fetchone()[0]
        _init_cur.execute("CREATE SCHEMA IF NOT EXISTS agentportcore")
        _init_cur.execute(f"GRANT ALL ON SCHEMA agentportcore TO {_cur_user}")
        for _ext in ("vector", "pg_search", "pg_bm25"):
            try:
                _init_cur.execute(f"CREATE EXTENSION IF NOT EXISTS {_ext}")
            except Exception:
                pass
        _init_conn.close()
    except Exception as exc:
        return False, [f"DB reset failed: {exc}"]

    # 2. alembic upgrade head
    print("[LIVE] alembic upgrade head ...")

    env = {"DATABASE_URL": _sync_dsn}
    _alembic_cwd = cwd / "engine"
    res = _run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "-x", f"sqlalchemy.url={_sync_dsn}", "upgrade", "head"],
        _alembic_cwd,
        env=env,
    )
    if res.returncode != 0:
        issues.append(f"upgrade head FAILED:\n{res.stderr[-1500:]}")
        return False, issues
    print("[LIVE] upgrade head OK")

    # 3. verify critical tables exist
    print("[LIVE] verifying critical tables ...")
    try:
        conn = psycopg.connect(_psycopg_dsn)
        conn.autocommit = True
        cur = conn.cursor()
        _schema = _detect_schema(_psycopg_dsn)
        print(f"[LIVE] target schema: {_schema}")
        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = %s AND table_name = ANY(%s)",
            (_schema, CRITICAL_TABLES_AFTER_UPGRADE),
        )
        found = {r[0] for r in cur.fetchall()}
        missing = set(CRITICAL_TABLES_AFTER_UPGRADE) - found
        if missing:
            issues.append(f"Missing tables after upgrade: {missing}")
        else:
            print(f"[LIVE] all {len(CRITICAL_TABLES_AFTER_UPGRADE)} critical tables present")

        # 4. verify pg_search / pgvector status
        cur.execute("SELECT extname FROM pg_extension WHERE extname IN ('pg_search', 'pg_bm25', 'vector')")
        exts = [r[0] for r in cur.fetchall()]
        print(f"[LIVE] extensions: {exts}")

        # 5. verify alembic_version has single row
        versions = []
        for _sch in ("agentportcore", "public"):
            try:
                cur.execute(f"SELECT version_num FROM {_sch}.alembic_version")
                versions.extend([r[0] for r in cur.fetchall()])
            except Exception:
                pass
        if len(versions) != 1:
            issues.append(f"alembic_version has {len(versions)} rows (expected 1): {versions}")
        else:
            print(f"[LIVE] alembic_version = {versions[0]}")

        # 6. plan insert smoke test
        cur.execute(
            "INSERT INTO plans (plan_id, tenant_id, status) VALUES ('smoke-test', 'default', 'pending') ON CONFLICT (plan_id) DO NOTHING"
        )
        cur.execute(
            "INSERT INTO plan_steps (step_id, plan_id, tenant_id, agent, status) VALUES ('smoke-step', 'smoke-test', 'default', 'smoke', 'pending') ON CONFLICT (plan_id, step_id) DO NOTHING"
        )
        cur.execute("SELECT COUNT(*) FROM plan_steps WHERE plan_id='smoke-test'")
        if cur.fetchone()[0] != 1:
            issues.append("plan_steps insert smoke test FAILED")
        cur.execute("DELETE FROM plan_steps WHERE plan_id='smoke-test'; DELETE FROM plans WHERE plan_id='smoke-test'")
        print("[LIVE] insert smoke test OK")
        conn.close()
    except Exception as exc:
        issues.append(f"runtime verification FAILED: {exc}")
        return False, issues

    # 7. alembic downgrade base
    print("[LIVE] alembic downgrade base ...")
    res = _run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "alembic.ini",
            "-x",
            f"sqlalchemy.url={_sync_dsn}",
            "downgrade",
            "base",
        ],
        _alembic_cwd,
        env=env,
    )
    if res.returncode != 0:
        issues.append(f"downgrade base FAILED:\n{res.stderr[-1000:]}")
    else:
        print("[LIVE] downgrade base OK")

    return len(issues) == 0, issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Migration integrity checker")
    parser.add_argument("--live", action="store_true", help="Run real DB upgrade/downgrade against DSN")
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DSN))
    parser.add_argument("--super-dsn", default=os.environ.get("SUPER_DATABASE_URL", DEFAULT_SUPER_DSN))
    parser.add_argument("--cwd", default=str(Path(__file__).resolve().parent.parent))
    args = parser.parse_args()

    cwd = Path(args.cwd)
    mig_dir = cwd / "engine" / "alembic" / "versions"

    exit_code = 0

    print("═══ STATIC CHECK ═══")
    static_warnings, static_errors = static_check(mig_dir)
    n_files = len([f for f in mig_dir.glob("*.py") if not f.name.startswith("_")])
    if static_errors:
        print(f"[FAIL] {len(static_errors)} static error(s):")
        for s in static_errors:
            print(f"  ❌ {s}")
        exit_code = 1
    else:
        print(f"[OK] static check — {n_files} migration files, no errors")
    for w in static_warnings:
        print(f"  ⚠️  {w}")

    if args.live:
        print("\n═══ LIVE DB CHECK ═══")
        ok, issues = live_check(args.dsn, args.super_dsn, cwd)
        if ok:
            print("[OK] live upgrade+downgrade all passed")
        else:
            print(f"[FAIL] live check has {len(issues)} issue(s):")
            for i in issues:
                print(f"  ❌ {i}")
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())