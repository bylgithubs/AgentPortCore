from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PYTHON = str(PROJECT_ROOT / ".venv" / "bin" / "python")
FRONTEND_DIR = PROJECT_ROOT / "frontend"
PNPM = shutil.which("pnpm") or "pnpm"

# (name, port, app, factory) — authz-service 必须先于引擎就绪:
# 其 /healthz 返回前会完成 SpiceDB schema 写入、OPA policy 推送与 PG→SpiceDB 全量同步,
# 引擎的 ReBAC 授权链路依赖这些数据, 故作为前置依赖先拉起并轮询健康.
PREREQ_SERVICES = [
    ("Authz Service ", 5052, "authz_service.app:create_app", True),
]

BACKEND_SERVICES = [
    ("Engine API    ", 5050, "agentportcore.engine.server.main:app", False),
    ("Engine Worker ", 5051, "agentportcore.engine.worker.main:app", False),
    ("Product A     ", 5060, "agentportcore.apps.product_a.server.main:app", False),
]

FRONTEND_SERVICES = [
    ("Frontend GW   ", 5180, [PNPM, "dev:gateway"], str(FRONTEND_DIR)),
]

processes: list[subprocess.Popen] = []


def _start_uvicorn(name: str, port: int, app: str, factory: bool, env: dict[str, str]) -> subprocess.Popen:
    cmd = [PYTHON, "-m", "uvicorn", app, "--host", "0.0.0.0", "--port", str(port), "--reload"]
    if factory:
        cmd.append("--factory")
    p = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), env=env)
    processes.append(p)
    print(f"  [{port}] {name}  pid={p.pid}", flush=True)
    return p


def _wait_healthy(port: int, timeout: float = 60.0, interval: float = 1.0) -> bool:
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}/healthz"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(interval)
    return False


def stop_all() -> None:
    print("\n=== Stopping all services ===", flush=True)
    for p in processes:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            print(f"  sent SIGTERM pid={p.pid}", flush=True)
    for p in processes:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    print("All stopped.", flush=True)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="AgentPortCore 本地一键开发编排")
    parser.add_argument(
        "--backend-only", action="store_true",
        help="仅启动后端服务 (含 authz-service 前置健康等待), 不启动前端网关",
    )
    args = parser.parse_args()

    signal.signal(signal.SIGINT, lambda *_: (stop_all(), sys.exit(0)))
    signal.signal(signal.SIGTERM, lambda *_: (stop_all(), sys.exit(0)))

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    print("=" * 48, flush=True)
    print("  AgentPortCore — Dev All", flush=True)
    print("=" * 48, flush=True)
    print("", flush=True)

    for name, port, app, factory in PREREQ_SERVICES:
        _start_uvicorn(name, port, app, factory, env)
        if not _wait_healthy(port):
            print(f"  !! [{port}] {name} 健康检查超时 (60s), 继续启动其余服务 (DEV_FAIL_OPEN 可兜底)", flush=True)

    for name, port, app, factory in BACKEND_SERVICES:
        _start_uvicorn(name, port, app, factory, env)

    if not args.backend_only:
        for name, port, cmd, cwd in FRONTEND_SERVICES:
            p = subprocess.Popen(cmd, cwd=cwd, env=env, shell=False)
            processes.append(p)
            print(f"  [{port}] {name}  pid={p.pid}", flush=True)

    print("", flush=True)
    print("=" * 48, flush=True)
    print("  All services started.", flush=True)
    if not args.backend_only:
        print("  Frontend: http://localhost:5180", flush=True)
    print("  Press Ctrl+C to stop all.", flush=True)
    print("=" * 48, flush=True)
    print("", flush=True)

    try:
        for p in processes:
            p.wait()
    except KeyboardInterrupt:
        stop_all()

    return 0


if __name__ == "__main__":
    sys.exit(main())