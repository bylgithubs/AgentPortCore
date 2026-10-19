"""Watch agent manifest files for changes and auto-trigger reload.

Usage:
    python scripts/watch_reload_agents.py [watch_paths...]

Requires: pip install watchdog
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError as e:
    raise ImportError("watchdog not installed. Run: uv pip install watchdog") from e


AGENT_MARKER_FILES = {"manifest.py", "__init__.py"}


class AgentManifestHandler(FileSystemEventHandler):
    def __init__(self, on_change):
        super().__init__()
        self.on_change = on_change

    def _check(self, path: str):
        p = Path(path)
        if p.name in AGENT_MARKER_FILES or any(part == "agents" for part in p.parts):
            self.on_change(str(p))

    def on_created(self, event):
        if not event.is_directory:
            self._check(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._check(event.src_path)

    def on_deleted(self, event):
        if not event.is_directory:
            self._check(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self._check(event.dest_path)


def main():
    agents_paths = [
        Path(__file__).parent.parent / "apps" / "product_a" / "agents",
        Path(__file__).parent.parent / "engine" / "src" / "agentmesh" / "engine" / "agents",
    ]
    if len(sys.argv) > 1:
        agents_paths = [Path(p) for p in sys.argv[1:]]

    def reload(path: str):
        print(f"[watch] agent change detected — trigger: {path}")
        print("[watch] (reload hook — implement once agent registry wiring is in place)")

    observer = Observer()
    for p in agents_paths:
        if p.exists():
            observer.schedule(AgentManifestHandler(reload), str(p), recursive=True)
            print(f"[watch] watching {p}")
        else:
            print(f"[watch] skip (not found): {p}")

    observer.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()


if __name__ == "__main__":
    main()
