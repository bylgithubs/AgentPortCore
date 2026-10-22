from __future__ import annotations

from agentportcore.engine.infrastructure.audit.audit_logger import AuditLogger


def _fresh_logger() -> AuditLogger:
    AuditLogger._instance = None
    logger = AuditLogger()
    logger._entries = []
    return logger


class TestAuditLoggerBasics:
    def test_singleton(self):
        AuditLogger._instance = None
        a = AuditLogger()
        b = AuditLogger()
        assert a is b

    def test_log_creates_entry(self):
        al = _fresh_logger()
        entry = al.log(
            action="CREATE",
            resource_type="run",
            resource_id="run-123",
            actor_id="user-1",
        )
        assert entry.entry_id
        assert entry.action == "CREATE"
        assert entry.resource_type == "run"
        assert entry.resource_id == "run-123"
        assert entry.actor_id == "user-1"
        assert entry.timestamp > 0
        assert len(al._entries) == 1

    def test_log_with_before_after(self):
        al = _fresh_logger()
        entry = al.log(
            action="UPDATE",
            resource_type="tool",
            resource_id="tool-1",
            before={"enabled": True},
            after={"enabled": False},
            metadata={"reason": "policy"},
            is_security_event=True,
        )
        assert entry.before_json == {"enabled": True}
        assert entry.after_json == {"enabled": False}
        assert entry.metadata == {"reason": "policy"}
        assert entry.is_security_event is True

    def test_default_actor_is_system(self):
        al = _fresh_logger()
        entry = al.log(action="PING", resource_type="health", resource_id="h1")
        assert entry.actor_id == "system"

    def test_to_dict(self):
        al = _fresh_logger()
        entry = al.log(action="X", resource_type="t", resource_id="r", client_ip="10.0.0.1")
        d = entry.to_dict()
        assert d["entry_id"] == entry.entry_id
        assert d["client_ip"] == "10.0.0.1"
        assert "timestamp" in d


class TestAuditLoggerList:
    def test_list_all(self):
        al = _fresh_logger()
        al.log("A", "r", "1")
        al.log("B", "r", "2")
        al.log("C", "q", "3")
        assert len(al.list()) == 3

    def test_filter_by_action(self):
        al = _fresh_logger()
        al.log("CREATE", "r", "1")
        al.log("DELETE", "r", "2")
        al.log("CREATE", "q", "3")
        results = al.list(action="CREATE")
        assert len(results) == 2

    def test_filter_by_actor(self):
        al = _fresh_logger()
        al.log("A", "r", "1", actor_id="alice")
        al.log("A", "r", "2", actor_id="bob")
        al.log("A", "r", "3", actor_id="alice")
        results = al.list(actor_id="alice")
        assert len(results) == 2

    def test_filter_by_resource_type(self):
        al = _fresh_logger()
        al.log("A", "run", "1")
        al.log("A", "tool", "2")
        al.log("A", "run", "3")
        results = al.list(resource_type="run")
        assert len(results) == 2

    def test_filter_by_security_event(self):
        al = _fresh_logger()
        al.log("A", "r", "1", is_security_event=True)
        al.log("A", "r", "2", is_security_event=False)
        results = al.list(is_security_event=True)
        assert len(results) == 1

    def test_limit(self):
        al = _fresh_logger()
        for i in range(20):
            al.log("A", "r", str(i))
        results = al.list(limit=5)
        assert len(results) == 5
        assert results[0].resource_id == "15"

    def test_security_events(self):
        al = _fresh_logger()
        al.log("A", "r", "1", is_security_event=True)
        al.log("A", "r", "2", is_security_event=False)
        al.log("A", "r", "3", is_security_event=True)
        results = al.security_events(limit=10)
        assert len(results) == 2
        assert all(e.is_security_event for e in results)
