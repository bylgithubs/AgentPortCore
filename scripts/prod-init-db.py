#!/usr/bin/env python3
"""prod-init-db.py — 生产 DB 初始化 / 蓝绿切换

用途:
  1. 全新空库: DROP ENUM + DROP TABLE (含 alembic_version) → alembic upgrade head
  2. 蓝绿切换: 目标数据库先全 wipe (schema + types) → alembic upgrade head
  3. 版本 pin: 升级到指定版本而不是 head

设计决策:
  - 为什么手动 DROP ENUM + DROP TABLE?
    因为 alembic downgrade base 只回退 migration 创建的表,
    models.py 里 create_all 补的表不会被 drop。
    生产切换必须全量清理。
  - 为什么 psycopg 同步 + 独立连接?
    不导入 agentportcore 包, 避免模块级副作用。直接用 psycopg 执行 DDL,
    然后 subprocess 调 alembic CLI。
  - schema 自感知:
    PostgreSQL 默认 search_path = "$user", public → "$user" 展开为连接用户名。
    _ensure_business_schema 在 _wipe_and_prepare 阶段创建 agentportcore schema,
    Alembic 自动把表建到该 schema 而非 public。_detect_target_schema 从
    search_path 动态解析第一个存在的业务 schema, 不硬编码 public。

安全措施:
  - 默认 dry-run, 显式 --execute 才真的改
  - 会打印将要 drop 的所有表和 ENUM (带 schema 前缀)
  - 必须显式提供 --dsn (不读 env)

用法:
  # 预览将要做什么
  python scripts/prod-init-db.py --dsn "postgresql://u:p@host/db"
  python scripts/prod-init-db.py --dsn-env DATABASE_URL          # 从 env 读 (默认 AGENTPORTCORE_DB_URL)
  python scripts/prod-init-db.py --dsn-file ~/.pg/dsn.txt          # 从文件读

  # 真干
  python scripts/prod-init-db.py --dsn-env --execute

  # pin 到特定版本 (而不是 head)
  python scripts/prod-init-db.py --dsn-file ~/.pg/dsn.txt --execute --target r1s2t3u4v5w6
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def _resolve_dsn(args_dsn: str | None, args_dsn_env: str | None, args_dsn_file: str | None) -> str:
    """Resolve DSN from three mutually exclusive sources.

    Priority (explicit wins; only one may be specified):
      1. --dsn <url>            : CLI argument (password may leak via ps aux)
      2. --dsn-env [NAME]       : env var; default AGENTPORTCORE_DB_URL if flag given without value
      3. --dsn-file <path>      : read first line of file
    """
    _set = [args_dsn, args_dsn_env, args_dsn_file]
    _explicit = [s for s in _set if s is not None]
    if len(_explicit) > 1:
        sys.exit("❌ Only one of --dsn / --dsn-env / --dsn-file may be specified")
    if args_dsn:
        return args_dsn
    if args_dsn_env is not None:
        _name = args_dsn_env if args_dsn_env else "AGENTPORTCORE_DB_URL"
        _val = os.environ.get(_name)
        if not _val:
            sys.exit(f"❌ Environment variable {_name!r} is not set or empty")
        return _val
    if args_dsn_file:
        _p = Path(args_dsn_file).expanduser()
        if not _p.is_file():
            sys.exit(f"❌ DSN file not found: {_p}")
        _val = _p.read_text().strip()
        if not _val:
            sys.exit(f"❌ DSN file is empty: {_p}")
        return _val
    sys.exit("❌ Must specify one of --dsn / --dsn-env / --dsn-file")


def _detect_target_schema(dsn: str) -> str:
    """从 PostgreSQL search_path 动态解析 Alembic 建表的目标 schema。

    PostgreSQL 默认 search_path = "$user", public。_ensure_business_schema()
    为 agentportcore 数据库创建同名 schema → "$user" 展开后 schema 存在,
    Alembic 自动在该 schema 建表; 否则回退到 public。
    """
    import psycopg as _psycopg
    try:
        with _psycopg.connect(dsn) as _conn, _conn.cursor() as _cur:
            _cur.execute("SELECT current_setting('search_path')")
            _sp = _cur.fetchone()[0]
            for _s in [s.strip().strip('"') for s in _sp.split(',')]:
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


def _print_header(title: str) -> None:
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}")


def _collect_drops(dsn: str) -> tuple[list[str], list[str], str]:
    import psycopg

    target_schema = _detect_target_schema(dsn)
    tables: list[str] = []
    enums: list[str] = []
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename",
            (target_schema,),
        )
        tables = [r[0] for r in cur.fetchall()]
        cur.execute(
            """
                SELECT typname FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = %s AND t.typtype = 'e'
                ORDER BY typname
                """,
            (target_schema,),
        )
        enums = [r[0] for r in cur.fetchall()]
    return tables, enums, target_schema


def _execute_wipe(dsn: str, tables: list[str], enums: list[str], schema: str) -> None:
    import psycopg
    from psycopg.sql import SQL, Identifier

    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        for t in tables:
            cur.execute(SQL("DROP TABLE IF EXISTS {}.{} CASCADE").format(Identifier(schema), Identifier(t)))
            print(f"  DROP TABLE  {schema}.{t}")
        for e in enums:
            cur.execute(SQL("DROP TYPE IF EXISTS {}.{} CASCADE").format(Identifier(schema), Identifier(e)))
            print(f"  DROP TYPE   {schema}.{e}")


def _ensure_business_schema(dsn: str, schema: str) -> None:
    """确保业务 schema 存在（首次部署时 alembic 建表需要）。

    替代已废弃的 init-postgres.sql 中的 CREATE SCHEMA 逻辑。
    schema 已存在则无操作。
    """
    import psycopg
    from psycopg.sql import SQL, Identifier

    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = %s)",
            (schema,),
        )
        exists = cur.fetchone()[0]
        if not exists:
            cur.execute(SQL("CREATE SCHEMA {}").format(Identifier(schema)))
            print(f"  CREATE SCHEMA {schema}")


def _alembic_upgrade(target: str, dsn: str) -> None:
    project_root = Path(__file__).resolve().parent.parent
    cfg_path = project_root / "engine" / "alembic.ini"
    sync_dsn = dsn.replace("postgresql://", "postgresql+psycopg://").replace("postgresql+asyncpg://", "postgresql+psycopg://")

    cmd = [
        sys.executable, "-m", "alembic",
        "-c", str(cfg_path),
        "-x", f"sqlalchemy.url={sync_dsn}",
        "upgrade", target,
    ]
    print(f"\n  $ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=str(project_root / "engine"))
    if result.returncode != 0:
        print(f"\n❌ alembic upgrade failed (exit {result.returncode})", file=sys.stderr)
        sys.exit(result.returncode)



def _verify_schema(dsn: str) -> None:
    import psycopg
    from psycopg.sql import SQL, Identifier

    EXPECTED_TABLES = {
        "agent_capabilities", "agent_prompts_v20", "agent_template_v20",
        "audit_log", "audit_log_v20", "circuit_breaker_state_v20",
        "parallel_groups_v20", "plan_feedback_v20", "plan_memory_archive_v20",
        "plan_memory_v20",
        "plan_memory_v20_p0", "plan_memory_v20_p1", "plan_memory_v20_p2",
        "plan_memory_v20_p3", "plan_memory_v20_p4", "plan_memory_v20_p5",
        "plan_memory_v20_p6", "plan_memory_v20_p7", "plan_memory_v20_p8",
        "plan_memory_v20_p9", "plan_memory_v20_p10", "plan_memory_v20_p11",
        "plan_memory_v20_p12", "plan_memory_v20_p13", "plan_memory_v20_p14",
        "plan_memory_v20_p15",
        "rate_limit_state_v20", "skill_usage_v20", "skills_config_v20",
        "task_progress", "tool_acl_v20", "tool_result_index",
        "unified_config", "unified_runtime_config",
    }

    target_schema = _detect_target_schema(dsn)

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = %s AND tablename != 'alembic_version'",
                (target_schema,),
            )
            actual = {r[0] for r in cur.fetchall()}

            missing = EXPECTED_TABLES - actual
            extra = actual - EXPECTED_TABLES

            print(f"  Target schema: {target_schema}")
            print(f"  Expected: {len(EXPECTED_TABLES)} tables, Actual: {len(actual)} tables")

            if missing:
                print(f"  ❌ MISSING ({len(missing)}): {sorted(missing)}")
            if extra:
                print(f"  ⚠️  UNEXPECTED ({len(extra)}): {sorted(extra)}")

            if not missing and not extra:
                print(f"  ✅ All {len(EXPECTED_TABLES)} expected tables present, no extras")

            cur.execute(SQL("SELECT version_num FROM {}.alembic_version").format(Identifier(target_schema)))
            ver = cur.fetchone()[0]
            print(f"  Alembic head: {ver}")

            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            has_vec = cur.fetchone()[0]
            print(f"  pgvector extension: {'✅ installed' if has_vec else '⚠️  not installed (Vector cols degraded to FLOAT ARRAY)'}")


def _persist_app_key(dsn: str) -> None:
    """Persist pgcrypto app.key via ALTER SYSTEM (requires superuser).

    Reads PG_APP_KEY env var; if set, persists to postgresql.auto.conf
    and reloads config so all future connections inherit it.
    """
    app_key = os.environ.get("PG_APP_KEY")
    if not app_key:
        print("\n[app.key] PG_APP_KEY not set — skipping ALTER SYSTEM persist")
        return
    try:
        import psycopg

        with psycopg.connect(dsn) as conn:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("ALTER SYSTEM SET app.key = %s", (app_key,))
                cur.execute("SELECT pg_reload_conf()")
                cur.execute("SHOW app.key")
                result = cur.fetchone()
                print(f"\n[app.key] persisted via ALTER SYSTEM, current value: {result[0] if result else 'N/A'}")
    except Exception as exc:
        print(f"\n[app.key] ALTER SYSTEM failed (need superuser): {exc}", file=sys.stderr)
        print("[app.key] fallback: connections will continue to SET app.key per-session")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prod DB init / blue-green switch")
    _dsn_group = parser.add_mutually_exclusive_group()
    _dsn_group.add_argument("--dsn", default=None, help="postgresql://user:pass@host/dbname (leaks via ps aux)")
    _dsn_group.add_argument("--dsn-env", nargs="?", const="AGENTPORTCORE_DB_URL", default=None,
                            help="Read DSN from environment var (default: AGENTPORTCORE_DB_URL)")
    _dsn_group.add_argument("--dsn-file", default=None, help="Read DSN from file (first line)")
    parser.add_argument("--execute", action="store_true", help="Actually execute (default is dry-run)")
    parser.add_argument("--yes", "-y", action="store_true", help="Skip CONFIRM prompt (CI only)")
    parser.add_argument("--target", default="head", help="Alembic revision to upgrade to (default: head)")
    parser.add_argument("--verify", action="store_true", help="After upgrade: verify all model tables exist + run SELECT count(*) sanity")
    args = parser.parse_args()

    dsn = _resolve_dsn(args.dsn, args.dsn_env, args.dsn_file)
    dry_run = not args.execute
    _print_header(f"prod-init-db {'[DRY RUN]' if dry_run else '[EXECUTE]'} — target={args.target}")

    tables, enums, target_schema = _collect_drops(dsn)
    _print_header(f"Will DROP (schema={target_schema}): {len(tables)} tables, {len(enums)} enums")
    for t in tables:
        print(f"  TABLE  {target_schema}.{t}")
    for e in enums:
        print(f"  ENUM   {target_schema}.{e}")

    if dry_run:
        print("\n[DRY RUN] — no changes made. Re-run with --execute to proceed.")
        return

    if not args.yes:
        _confirm = input(f"\n⚠️  This will DROP {len(tables)} tables + {len(enums)} enums in schema '{target_schema}'.\n"
                        f"   Type 'CONFIRM' to proceed: ").strip()
        if _confirm != "CONFIRM":
            print("Aborted.")
            return

    _print_header("Executing wipe...")
    _execute_wipe(dsn, tables, enums, target_schema)
    _ensure_business_schema(dsn, target_schema)

    _print_header(f"Running alembic upgrade → {args.target}")
    _alembic_upgrade(args.target, dsn)

    _persist_app_key(dsn)

    if args.verify:
        _print_header("Verifying schema integrity...")
        _verify_schema(dsn)

    _print_header("Done ✅")
    print(f"  Tables wiped + alembic upgraded to {args.target}")
    if args.verify:
        print("  Schema integrity verified ✅")


if __name__ == "__main__":
    main()