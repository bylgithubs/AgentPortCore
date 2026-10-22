from __future__ import annotations

import os
import tempfile

import pytest
from agentportcore.engine.workspaces.local_sandbox.workspace import (
    LocalWorkspace,
    WorkspaceSecurityError,
    async_list_files,
    async_read_file,
    async_write_file,
)


@pytest.fixture
def tmp_base():
    with tempfile.TemporaryDirectory() as d:
        yield d


def test_workspace_init(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="sess-001")
    assert ws.session_id == "sess-001"
    assert ws.workspace_dir.exists()
    assert ws.workspace_dir.name == "sess-001"


def test_workspace_auto_session_id(tmp_base):
    ws = LocalWorkspace(tmp_base)
    assert len(ws.session_id) == 16
    assert ws.workspace_dir.exists()


def test_resolve_path_normal(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s1")
    resolved = ws.resolve_path("foo/bar.txt")
    assert resolved.name == "bar.txt"
    assert "s1" in str(resolved)


def test_resolve_path_traversal_detected(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s2")
    with pytest.raises(WorkspaceSecurityError, match="traversal"):
        ws.resolve_path("../escape.txt")


def test_resolve_path_absolute_blocked(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s3")
    with pytest.raises(WorkspaceSecurityError):
        ws.resolve_path("/etc/passwd")


def test_ensure_dir(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s4")
    d = ws.ensure_dir("sub/nested")
    assert d.is_dir()
    assert d.exists()


def test_write_read_file(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s5")
    p = ws.write_file("hello.txt", "hello world")
    assert p.exists()
    content = ws.read_file("hello.txt")
    assert content == "hello world"


def test_write_bytes(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s6")
    data = b"\x00\x01\x02\xff"
    ws.write_file("binary.bin", data)
    assert ws.read_file("binary.bin", as_bytes=True) == data


def test_delete_path_file(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s7")
    ws.write_file("del.txt", "bye")
    assert ws.file_exists("del.txt")
    ws.delete_path("del.txt")
    assert not ws.file_exists("del.txt")


def test_delete_path_dir(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s8")
    ws.ensure_dir("trash/sub")
    ws.write_file("trash/file.txt", "x")
    ws.delete_path("trash")
    assert not ws.file_exists("trash/file.txt")
    assert not ws.resolve_path("trash").exists()


def test_list_files(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s9")
    ws.write_file("a.txt", "a")
    ws.write_file("b.txt", "b")
    ws.ensure_dir("sub")
    entries = ws.list_files()
    names = {e["name"] for e in entries}
    assert {"a.txt", "b.txt", "sub"}.issubset(names)


def test_list_files_recursive(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s10")
    ws.write_file("x.txt", "x")
    ws.write_file("nested/deep/y.txt", "y")
    entries = ws.list_files(recursive=True)
    paths = {e["path"] for e in entries}
    assert "x.txt" in paths
    assert "nested/deep/y.txt" in paths


def test_tree(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s11")
    ws.write_file("root.txt", "r")
    ws.ensure_dir("branch")
    ws.write_file("branch/leaf.txt", "l")
    tree = ws.tree()
    assert tree["is_dir"] is True
    children_names = {c["name"] for c in tree["children"]}
    assert "root.txt" in children_names
    assert "branch" in children_names


def test_disk_usage(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s12")
    ws.write_file("big.dat", "x" * 1024)
    usage = ws.disk_usage()
    assert usage >= 1024


def test_cleanup(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s13")
    ws.write_file("x.txt", "x")
    assert ws.workspace_dir.exists()
    ws.cleanup()
    assert not ws.workspace_dir.exists()


def test_copy_into(tmp_base):
    src = os.path.join(tmp_base, "source.txt")
    with open(src, "w") as f:
        f.write("original")
    ws = LocalWorkspace(tmp_base, session_id="s14")
    dest = ws.copy_into(src, "imported.txt")
    assert dest.exists()
    assert ws.read_file("imported.txt") == "original"


def test_temp_dir(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s15")
    td = ws.temp_dir()
    assert td.is_dir()


@pytest.mark.asyncio
async def test_async_helpers(tmp_base):
    ws = LocalWorkspace(tmp_base, session_id="s16")
    p = await async_write_file(ws, "async.txt", "async content")
    assert p.exists()
    content = await async_read_file(ws, "async.txt")
    assert content == "async content"
    entries = await async_list_files(ws)
    assert any(e["name"] == "async.txt" for e in entries)
