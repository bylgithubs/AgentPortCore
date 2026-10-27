from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PYTHON = str(PROJECT_ROOT / ".venv" / "bin" / "python")
FRONTEND_DIR = PROJECT_ROOT / "frontend"
PNPM = shutil.which("pnpm") or "pnpm"

BACKEND_SERVICES = [
    ("Engine API    ", 5050, "agentportcore.engine.server.main:app"),
    ("Engine Worker ", 5051, "agentportcore.engine.worker.main:app"),
    ("Product A     ", 5060, "agentportcore.apps.product_a.server.main:app"),
]

FRONTEND_SERVICES = [
    ("Frontend GW   ", 5180, [PNPM, "dev:gateway"], str(FRONTEND_DIR)),
]

processes: list[subprocess.Popen] = []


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
    signal.signal(signal.SIGINT, lambda *_: (stop_all(), sys.exit(0)))
    signal.signal(signal.SIGTERM, lambda *_: (stop_all(), sys.exit(0)))

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    print("=" * 48, flush=True)
    print("  AgentPortCore — Dev All", flush=True)
    print("=" * 48, flush=True)
    print("", flush=True)

    for name, port, app in BACKEND_SERVICES:
        p = subprocess.Popen(
            [
                PYTHON, "-m", "uvicorn", app,
                "--host", "0.0.0.0",
                "--port", str(port),
                "--reload",
            ],
            cwd=str(PROJECT_ROOT),
            env=env,
        )
        processes.append(p)
        print(f"  [{port}] {name}  pid={p.pid}", flush=True)

    for name, port, cmd, cwd in FRONTEND_SERVICES:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, shell=False)
        processes.append(p)
        print(f"  [{port}] {name}  pid={p.pid}", flush=True)

    print("", flush=True)
    print("=" * 48, flush=True)
    print("  All services started.", flush=True)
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
