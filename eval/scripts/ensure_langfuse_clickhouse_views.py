"""幂等创建 Langfuse ClickHouse 兼容视图（修复 Scores 栏目 500）。

背景（有依据）：
  * Langfuse v4.88 采用 **events-only** 数据模型：根 trace 级属性存在
    ``events_core`` 表 ``is_app_root=1`` 的行里，**没有独立的 ``traces`` 表**。
  * 但 UI 的 ``scores.all`` tRPC 端点在 ClickHouse 侧 JOIN 了 ``traces`` 表
    （用于回填 ``traceName/traceUserId/traceTags`` 等展示字段），导致在
    events-only 模式下抛 ``Unknown table expression identifier 'traces'`` →
    HTTP 500，UI Scores 栏目恒空。
  * 本脚本创建一个 ``default.traces`` **视图**，把 ``events_core`` 中
    ``is_app_root=1`` 的根行映射为 trace 行（``trace_id → id``），列与官方
    traces schema 对齐，从而让 ``scores.all`` 的 JOIN 成立。视图是只读映射，
    不重复存储数据，随 ``events_core`` 实时更新。

幂等可重入：使用 ``CREATE OR REPLACE VIEW``，重跑不会报错、不会产生重复对象。

连接方式（按优先级，覆盖生产/开发/本地）：
  1. 环境变量 ``CLICKHOUSE_URL``（含 user/password，如
     ``http://langfuse:PASS@host:8123``）→ 走 HTTP 接口（生产/远程）。
  2. 环境变量 ``CLICKHOUSE_USER`` + ``CLICKHOUSE_PASSWORD`` + ``CLICKHOUSE_URL`` → HTTP。
  3. 未配置时回退 ``docker exec <容器> clickhouse-client``（本地开发免密），
     容器名由 ``--container`` / ``CLICKHOUSE_DOCKER_CONTAINER`` 指定，默认
     ``langfuse-clickhouse``。

用法：
  python eval/scripts/ensure_langfuse_clickhouse_views.py                 # 本地 docker exec
  CLICKHOUSE_URL=http://u:p@host:8123 python eval/scripts/ensure_langfuse_clickhouse_views.py
  python eval/scripts/ensure_langfuse_clickhouse_views.py --check-only   # 只校验不创建
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv

load_dotenv()


# 与 Langfuse 官方 traces schema 对齐的列集（来源：SHOW CREATE TABLE default.traces，
# 映射自 events_core 根行 is_app_root=1）。
CREATE_TRACES_VIEW_SQL = """\
CREATE OR REPLACE VIEW default.traces
(
    `id` String,
    `project_id` String,
    `name` String,
    `trace_name` String,
    `user_id` String,
    `session_id` String,
    `tags` Array(String),
    `environment` LowCardinality(String),
    `release` String,
    `version` String,
    `public` Bool,
    `bookmarked` Bool,
    `timestamp` DateTime64(6),
    `created_at` DateTime64(6),
    `updated_at` DateTime64(6),
    `event_ts` DateTime64(6),
    `is_deleted` UInt8,
    `input_cost` Decimal(18, 12),
    `output_cost` Decimal(18, 12),
    `total_cost` Decimal(18, 12),
    `input` String,
    `output` String,
    `input_length` UInt64,
    `output_length` UInt64,
    `metadata_names` Array(String),
    `metadata_values` Array(String),
    `metadata` Map(String, String)
)
AS SELECT
    trace_id AS id,
    project_id,
    name,
    trace_name,
    user_id,
    session_id,
    tags,
    environment,
    release,
    version,
    public,
    bookmarked,
    start_time AS timestamp,
    created_at,
    updated_at,
    event_ts,
    is_deleted,
    calculated_input_cost AS input_cost,
    calculated_output_cost AS output_cost,
    calculated_total_cost AS total_cost,
    input,
    output,
    input_length,
    output_length,
    metadata_names,
    metadata_values,
    mapFromArrays(metadata_names, metadata_values) AS metadata
FROM default.events_core
WHERE is_app_root = 1
"""


def _http_query(url: str, user: str, password: str, query: str) -> str:
    data = query.encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    if user:
        import base64

        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace").strip()


def _docker_exec_query(container: str, query: str) -> str:
    proc = subprocess.run(
        ["docker", "exec", container, "clickhouse-client", "--query", query],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"clickhouse-client exited {proc.returncode}")
    return proc.stdout.strip()


def _run_query(query: str, *, url: str | None, user: str, password: str, container: str) -> str:
    if url:
        return _http_query(url, user, password, query)
    return _docker_exec_query(container, query)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="幂等创建 Langfuse ClickHouse 兼容视图（修复 Scores 栏目）")
    parser.add_argument("--container", default=os.environ.get("CLICKHOUSE_DOCKER_CONTAINER", "langfuse-clickhouse"),
                        help="本地 docker 回退时的 clickhouse 容器名（默认 langfuse-clickhouse）")
    parser.add_argument("--check-only", action="store_true", help="只校验 default.traces 视图存在且有数据，不创建")
    args = parser.parse_args(argv)

    url = os.environ.get("CLICKHOUSE_URL") or os.environ.get("LANGFUSE_CLICKHOUSE_URL")
    user = os.environ.get("CLICKHOUSE_USER") or "default"
    password = os.environ.get("CLICKHOUSE_PASSWORD") or os.environ.get("LANGFUSE_CLICKHOUSE_PASSWORD") or ""
    if url and "://" in url and "@" in url:
        parsed = urllib.parse.urlparse(url)
        if parsed.username:
            user = parsed.username
        if parsed.password:
            password = parsed.password
        url = f"{parsed.scheme}://{parsed.hostname}:{parsed.port or 8123}"

    if not url and shutil.which("docker") is None:
        print("[error] 未配置 CLICKHOUSE_URL 且本机无 docker，无法连接 ClickHouse", file=sys.stderr)
        return 2

    transport = f"HTTP {url}" if url else f"docker exec {args.container}"
    print(f"[info] ClickHouse 传输方式：{transport}")

    try:
        exists = _run_query(
            "SELECT count() FROM system.tables WHERE database='default' AND name='traces'",
            url=url, user=user, password=password, container=args.container,
        )
        view_exists = exists.strip() == "1"
        if view_exists:
            cnt = _run_query("SELECT count() FROM default.traces",
                             url=url, user=user, password=password, container=args.container)
            print(f"[info] default.traces 视图已存在，根 trace 行数={cnt}")
        else:
            print("[info] default.traces 视图不存在")

        if args.check_only:
            return 0 if (view_exists and int(cnt) > 0) else 1

        print("[info] 执行 CREATE OR REPLACE VIEW default.traces ...")
        _run_query(CREATE_TRACES_VIEW_SQL, url=url, user=user, password=password, container=args.container)
        cnt = _run_query("SELECT count() FROM default.traces",
                         url=url, user=user, password=password, container=args.container)
        print(f"[done] default.traces 视图已创建/更新，根 trace 行数={cnt}")
        return 0
    except (HTTPError, URLError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"[error] ClickHouse 操作失败：{exc}", file=sys.stderr)
        return 1
    except ValueError:
        print("[error] 无法解析视图行数", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())