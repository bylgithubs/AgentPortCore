from __future__ import annotations

from agentportcore.evaluation import HumanReviewQueue


class TestHumanReviewQueue:
    def test_submit(self):
        q = HumanReviewQueue()
        ticket = q.submit("run1", "s1", "h1", "description", {"out": "test"})
        assert ticket.ticket_id
        assert ticket.status == "pending"
        assert not ticket.is_resolved

    def test_list_pending(self):
        q = HumanReviewQueue()
        q.submit("run1", "s1", "h1", "d1", {})
        q.submit("run2", "s1", "h2", "d2", {})
        tickets = q.list_pending()
        assert len(tickets) == 2

    def test_assign(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.assign(t.ticket_id, "reviewer_a") is True
        loaded = q.get(t.ticket_id)
        assert loaded.assigned_to == "reviewer_a"

    def test_resolve(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.resolve(t.ticket_id, 0.85, "looks good", "reviewer_a") is True
        loaded = q.get(t.ticket_id)
        assert loaded.status == "resolved"
        assert loaded.score == 0.85
        assert loaded.is_resolved

    def test_reject(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        assert q.reject(t.ticket_id, "bad quality") is True
        loaded = q.get(t.ticket_id)
        assert loaded.status == "rejected"
        assert loaded.is_resolved

    def test_resolve_nonexistent(self):
        q = HumanReviewQueue()
        assert q.resolve("nope", 1.0) is False

    def test_reject_nonexistent(self):
        q = HumanReviewQueue()
        assert q.reject("nope") is False

    def test_assign_resolved_fails(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        q.resolve(t.ticket_id, 0.9)
        assert q.assign(t.ticket_id, "someone") is False

    def test_score_clamped(self):
        q = HumanReviewQueue()
        t = q.submit("r1", "s1", "h1", "d", {})
        q.resolve(t.ticket_id, 1.5)
        assert q.get(t.ticket_id).score == 1.0
        q.resolve(t.ticket_id, -0.5)
        assert q.get(t.ticket_id).score == 0.0

    def test_stats(self):
        q = HumanReviewQueue()
        q.submit("r1", "s1", "h1", "d", {})
        t2 = q.submit("r2", "s1", "h2", "d", {})
        q.resolve(t2.ticket_id, 0.9)
        assert q.stats() == {"pending": 1, "resolved": 1, "rejected": 0, "total": 2}
