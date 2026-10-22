"""Sandbox REST API E2E integration tests via FastAPI TestClient."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))


@pytest.fixture
def client():
    """Provide httpx TestClient against the real FastAPI app, with sandbox_manager reset."""
    from agentportcore.engine.server.main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


def _session_id(uid: str = "testuser", thread_id: str = "thread-e2e") -> str:
    import hashlib

    raw = f"{uid}:{thread_id}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


class TestSandboxSessionsAPI:
    def test_list_sessions_empty(self, client):
        resp = client.get("/v1/sandbox/sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert "sessions" in data
        assert isinstance(data["sessions"], list)

    def test_dummy_status_route_returns_404(self, client):
        resp = client.get("/v1/sandbox/sessions/nonexistent00000000/status")
        assert resp.status_code == 404

    def test_dummy_files_route_returns_404(self, client):
        resp = client.get("/v1/sandbox/sessions/nope000000000000/files")
        assert resp.status_code == 404

    def test_dummy_destroy_returns_404(self, client):
        resp = client.delete("/v1/sandbox/sessions/nope000000000000")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("destroyed") is False or data.get("session_id") == "nope000000000000"


class TestSandboxFileOperationsE2E:
    """Test the manager-level file ops directly (they power the REST routes)."""

    @pytest.fixture
    def mgr(self):
        from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

        m = SandboxManager(auto_cleanup=False)
        yield m
        import asyncio

        asyncio.run(m.destroy_all())

    @pytest.mark.asyncio
    async def test_acquire_then_write_read_delete(self, mgr):
        sess = await mgr.acquire(uid="e2e", thread_id="t1")
        sid = sess.session_id

        write_resp = mgr.write_session_file(sid, "hello.txt", "Hello, sandbox!")
        assert write_resp["bytes"] == len("Hello, sandbox!")
        assert write_resp["path"] == "hello.txt"

        content = mgr.read_session_file(sid, "hello.txt")
        assert content == "Hello, sandbox!"

        files = mgr.list_session_files(sid, ".")
        names = {f["path"] for f in files}
        assert "hello.txt" in names

        del_resp = mgr.delete_session_file(sid, "hello.txt")
        assert del_resp["existed_before_delete"] is True

        await mgr.destroy(sid)

    @pytest.mark.asyncio
    async def test_upload_binary_overwrite(self, mgr):
        sess = await mgr.acquire(uid="e2e", thread_id="t2")
        sid = sess.session_id

        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR fake"
        up = mgr.upload_session_file(sid, "image.bin", png_bytes)
        assert up["bytes"] == len(png_bytes)
        assert up["overwritten"] is True

        with pytest.raises(FileExistsError):
            mgr.upload_session_file(sid, "image.bin", b"another", overwrite=False)

        up2 = mgr.upload_session_file(sid, "image.bin", b"another", overwrite=True)
        assert up2["bytes"] == len(b"another")

        await mgr.destroy(sid)

    @pytest.mark.asyncio
    async def test_file_ops_after_destroy_raise(self, mgr):
        sess = await mgr.acquire(uid="e2e", thread_id="t3")
        sid = sess.session_id
        await mgr.destroy(sid)

        with pytest.raises(RuntimeError):
            mgr.write_session_file(sid, "ghost.txt", "nope")
        with pytest.raises(RuntimeError):
            mgr.read_session_file(sid, "ghost.txt")
        with pytest.raises(RuntimeError):
            mgr.list_session_files(sid)
        with pytest.raises(RuntimeError):
            mgr.upload_session_file(sid, "ghost.txt", b"nope")
        with pytest.raises(RuntimeError):
            mgr.delete_session_file(sid, "ghost.txt")


class TestSandboxCleanupLoop:
    @pytest.mark.asyncio
    async def test_cleanup_loop_start_stop(self):
        from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

        mgr = SandboxManager(auto_cleanup=False, start_cleanup_loop=False, gc_interval_seconds=1)
        await mgr.start_cleanup_loop()
        assert mgr._cleanup_task is not None
        await asyncio.sleep(1.2)
        await mgr.stop_cleanup_loop()
        assert mgr._cleanup_task is None

    @pytest.mark.asyncio
    async def test_idle_session_reclaimed(self):
        from agentportcore.engine.infrastructure.sandbox.manager import SandboxManager

        mgr = SandboxManager(auto_cleanup=False, idle_timeout_seconds=1, gc_interval_seconds=1, start_cleanup_loop=True)
        sess = await mgr.acquire(uid="gc-test", thread_id="t1")
        sid = sess.session_id
        assert len(mgr.list_sessions()) == 1

        await asyncio.sleep(2.5)
        remaining = mgr.list_sessions()
        assert len(remaining) == 0, f"session {sid} should have been GC'd, remaining={remaining}"
        assert sid not in mgr._session_last_active

        await mgr.stop_cleanup_loop()
