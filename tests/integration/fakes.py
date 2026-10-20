"""Integration 层共享 fakes — 内存版 Port Adapter 替身

参考 AgentOrch tests/integration/fakes.py DictRunRepository 模式。
用于集成测试时替换 Postgres/Redis 等外部依赖。
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from typing import Any

from agenthexcore.contracts.collaboration import CollaborationPort
from agenthexcore.contracts.dag_session import DagSessionPort
from agenthexcore.contracts.token_governor import TokenGovernorPort


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class DictRunRepository:
    """EnginePort 运行时替身 — 内存 Run 存储 + CAS 租约抢占"""

    def __init__(self) -> None:
        self._runs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    async def save(self, run: dict) -> None:
        with self._lock:
            rid = run.get("id") or str(uuid.uuid4())
            data = copy.deepcopy(run)
            data.setdefault("id", rid)
            data.setdefault("status", "queued")
            data.setdefault("created_at", _now())
            self._runs[str(rid)] = data

    async def acquire_lease(self, run_id: str, worker_id: str, lease_timeout_s: int = 60) -> bool:
        with self._lock:
            data = self._runs.get(run_id)
            if data is None:
                return False
            if data["status"] == "queued":
                data["status"] = "running"
                data["owner_worker_id"] = worker_id
                data["lease_expires_at"] = time.time() + lease_timeout_s
                data["started_at"] = _now()
                return True
            if data["status"] == "running":
                expires = data.get("lease_expires_at", 0)
                if expires < time.time():
                    data["owner_worker_id"] = worker_id
                    data["lease_expires_at"] = time.time() + lease_timeout_s
                    data["stale_reclaimed"] = True
                    return True
                return False
            return False

    async def find_by_id(self, run_id: str) -> dict | None:
        with self._lock:
            data = self._runs.get(run_id)
            return dict(data) if data else None

    async def list_by_tenant(self, tenant_id: str, limit: int = 100) -> list[dict]:
        with self._lock:
            all_runs = [dict(r) for r in self._runs.values() if r.get("tenant_id") == tenant_id]
            return all_runs[:limit]

    def _force_stale_lease(self, run_id: str) -> None:
        with self._lock:
            data = self._runs.get(run_id)
            if data:
                data["lease_expires_at"] = 0

    async def release_lease(self, run_id: str, worker_id: str) -> None:
        with self._lock:
            data = self._runs.get(run_id)
            if data and data.get("owner_worker_id") == worker_id:
                data["owner_worker_id"] = None

    async def update_status(self, run_id: str, status: str, **fields: Any) -> None:
        with self._lock:
            data = self._runs.get(run_id)
            if data:
                data["status"] = status
                data.update(fields)

    async def cancel_run(self, run_id: str) -> bool:
        with self._lock:
            data = self._runs.get(run_id)
            if data is None or data["status"] in ("completed", "failed", "cancelled"):
                return False
            data["status"] = "cancelled"
            return True

    async def find_queued(self, limit: int = 10) -> list[dict]:
        with self._lock:
            queued = [dict(d) for d in self._runs.values() if d["status"] == "queued"]
            return queued[:limit]


class DictDagSessionStore(DagSessionPort):
    """DagSessionPort 替身"""

    def __init__(self) -> None:
        self._sessions: dict[str, Any] = {}
        self._lock = threading.Lock()

    async def create_session(self, dag_thread_id: str, dag_plan: Any) -> Any:
        from agenthexcore.engine.application.orchestrator import DagSession

        session = DagSession(dag_thread_id=dag_thread_id, dag_plan=dag_plan)
        with self._lock:
            self._sessions[dag_thread_id] = session
        return session

    async def get_session(self, dag_thread_id: str) -> Any | None:
        with self._lock:
            return self._sessions.get(dag_thread_id)

    async def update_node_result(self, dag_thread_id: str, node_id: str, result: dict) -> None:
        with self._lock:
            sess = self._sessions.get(dag_thread_id)
            if sess:
                for n in sess.dag_plan.nodes:
                    if n.node_id == node_id:
                        n.result = result
                        break

    async def mark_node_failed(self, dag_thread_id: str, node_id: str, error: str) -> None:
        with self._lock:
            sess = self._sessions.get(dag_thread_id)
            if sess:
                for n in sess.dag_plan.nodes:
                    if n.node_id == node_id:
                        n.status = "failed"
                        n.error = error
                        break

    async def mark_complete(self, dag_thread_id: str, final_output: str | None = None) -> None:
        with self._lock:
            sess = self._sessions.get(dag_thread_id)
            if sess:
                sess.status = "dag_completed"
                sess.final_output = final_output

    async def list_by_thread(self, thread_id: str) -> list[Any]:
        return [s for tid, s in self._sessions.items() if tid.startswith(thread_id)]


class FakeTokenGovernor(TokenGovernorPort):
    def __init__(self, budget: int = 100_000) -> None:
        self._budget = budget
        self._consumed: dict[str, int] = {}

    def check_and_consume(self, session_id: str, tokens: int) -> bool:
        used = self._consumed.get(session_id, 0)
        if used + tokens > self._budget:
            return False
        self._consumed[session_id] = used + tokens
        return True

    def create_budget(self, session_id: str, total: int) -> None:
        self._consumed[session_id] = 0
        self._budget = max(self._budget, total)

    def release(self, session_id: str) -> None:
        self._consumed.pop(session_id, None)


class FakeCollaboration(CollaborationPort):
    def __init__(self, consensus: bool = True) -> None:
        self._consensus = consensus
        self._best = "proposal-a"
        self._proposals: list[dict] = []

    def init(self, collaborator_slugs, roles=None):
        self._proposals = []

    async def propose(self, proposals):
        self._proposals.extend(proposals)

    async def debate(self):
        pass

    async def vote(self, votes):
        return 1.0 if self._consensus else 0.4

    def has_consensus(self):
        return self._consensus

    def best_proposal(self):
        return self._best
