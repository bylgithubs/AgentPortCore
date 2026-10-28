from __future__ import annotations

import logging

_log = logging.getLogger(__name__)


class UnifiedReconciler:
    def __init__(self, run_repository=None, lease_manager=None, checkpoint_store=None, event_bus=None):
        self._run_repo = run_repository
        self._lease_mgr = lease_manager
        self._checkpoint = checkpoint_store
        self._event_bus = event_bus

    async def run(self, lease_limit: int = 100, interrupted_limit: int = 50) -> dict:
        lease_expired = 0
        checkpoint_interrupted = 0
        errors: list[str] = []

        try:
            if self._run_repo and hasattr(self._run_repo, "list_expired_leases"):
                expired = await self._run_repo.list_expired_leases(limit=lease_limit)
                for run in expired:
                    run_id = run.get("id") if isinstance(run, dict) else str(run.id)
                    try:
                        await self._run_repo.mark_terminal(
                            run_id,
                            status="failed",
                            error_type="lease_expired",
                            error_message="CAS lease expired, reconciler force-terminated",
                        )
                        lease_expired += 1
                        _log.warning("Reconciler: lease expired -> force-terminated run=%s", run_id)
                    except Exception as e:
                        errors.append(f"lease:{run_id}:{e}")

            if self._run_repo and hasattr(self._run_repo, "list_interrupted_runs"):
                interrupted = await self._run_repo.list_interrupted_runs(limit=interrupted_limit)
                for run in interrupted:
                    run_id = run.get("id") if isinstance(run, dict) else str(run.id)
                    try:
                        if self._lease_mgr and hasattr(self._lease_mgr, "release_lease"):
                            await self._lease_mgr.release_lease(run_id, worker_id="reconciler")
                        checkpoint_interrupted += 1
                        _log.warning("Reconciler: checkpoint interrupted -> run=%s", run_id)
                    except Exception as e:
                        errors.append(f"checkpoint:{run_id}:{e}")

        except Exception as top:
            errors.append(f"top-level:{top}")
            _log.error("Reconciler run error: %s", top)

        _log.info(
            "UnifiedReconciler done: lease_expired=%d checkpoint_interrupted=%d errors=%d",
            lease_expired,
            checkpoint_interrupted,
            len(errors),
        )
        return {"lease_expired": lease_expired, "checkpoint_interrupted": checkpoint_interrupted, "errors": errors}
