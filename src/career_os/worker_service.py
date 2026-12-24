"""Manual-only worker operations over the existing automation ledger."""

import os
from pathlib import Path
from sqlite3 import Row
import time
from uuid import uuid4

from career_os.automation import Automation, Policy, _approval_digest, _move, _require, _uuid
from career_os.db.automation import Repository, write
from career_os.db.connection import open_connection, transaction
from career_os.handlers import HANDLERS


HEARTBEAT = 15
STALE_AFTER = 45


def health(worker: Row | None, now: int) -> str:
    if worker is None:
        return "never_started"
    if worker["state"] in ("stopped", "faulted"):
        return worker["state"]
    age = now - worker["heartbeat_utc"]
    if age < 0:
        return "clock_anomaly"
    return "stale" if age > STALE_AFTER else "healthy"


class ManualService(Automation):
    def __init__(self, path: Path, clock=time.time):
        super().__init__(path, {name: h.policy for name, h in HANDLERS.items()}, clock)

    def _binding(self, workflow: Row, run: Row) -> tuple[Policy, str]:
        _require(workflow["revision"] == 1 and run["input_ref"] is None)
        _require(run["schedule_id"] is None)
        return super()._binding(workflow, run)

    def submit(self, handler: str, request: str, lifetime: int = 900) -> str:
        _require(handler in HANDLERS)
        with write(self.path) as db:
            row = db.revision(handler)
            if row is None:
                _require(not db.outstanding(handler))
                workflow = str(uuid4())
                db.insert("workflows", id=workflow, handler_key=handler, revision=1,
                          enabled=1, validated_config_json="{}", max_attempts=3, timeout_s=60)
            else:
                workflow = row["id"]
            return self._enqueue(db, workflow, _uuid(request), None, lifetime, self._now())

    def _recover_locked(self) -> str:
        """Called only inside the OS lock. Reconcile and replace ownership atomically."""
        with write(self.path) as db:
            db.check_integrity()
            old = db.worker()
            now = self._now()
            if old and now < old["heartbeat_utc"]:
                self._invalidate_grants(db, now)
                db.update("worker_status", old, state="faulted", error_code="CLOCK_ANOMALY")
                return ""
            attempt = db.active_attempt()
            _require(db.running_ids() == ([attempt["execution_id"]] if attempt else []))
            if attempt:
                _require(old and attempt["owner"] == old["owner"])
                run = db.get("executions", attempt["execution_id"])
                flow = db.get("workflows", run["workflow_id"])
                _require(db.attempts(run["id"]) == attempt["ordinal"])
                try:
                    policy, _ = self._binding(flow, run)
                    safe = policy.replay_safe
                except ValueError:
                    safe = False
                changes = {}
                code = "INTERRUPTED"
                if not safe:
                    target, code = "needs_review", "OUTCOME_UNKNOWN"
                elif run["cancel_requested_utc"] is not None or not flow["enabled"]:
                    target = "cancelled"
                elif now >= run["deadline_utc"]:
                    target = "timed_out"
                else:
                    due = now + 5 * 2 ** (attempt["ordinal"] - 1)
                    if attempt["ordinal"] < flow["max_attempts"] and due < run["deadline_utc"]:
                        target = "retry_wait"
                        changes["available_utc"] = due
                    else:
                        target = "failed"
                db.update("attempts", attempt, state="interrupted", finished_utc=now,
                          error_code=code)
                _move(db, run, target, now, result_code=code, **changes)
            if old:
                db.update("worker_status", old, state="stopped")
            return self._register(db, os.getpid())

    def inspect_attempt(self, owner: str, attempt: str) -> tuple[str, int, int, bool]:
        """Check authorization and cancellation in one fresh read snapshot."""
        with open_connection(self.path, read_only=True) as conn, transaction(conn):
            db = Repository(conn)
            worker = db.get("worker_status", 1)
            row = db.get("attempts", attempt)
            _require(worker["owner"] == row["owner"] == owner)
            _require(worker["state"] == "busy" and row["state"] == "running")
            run = db.get("executions", row["execution_id"])
            flow = db.get("workflows", run["workflow_id"])
            _require(run["state"] == "running" and flow["enabled"])
            policy, scope = self._binding(flow, run)
            if policy.consent:
                grant = db.consumed(run["id"], row["ordinal"])
                _require(grant and grant["action_digest"] == _approval_digest(scope, grant))
                _require(grant["consumed_utc"] == row["started_utc"]
                         and grant["decision_actor"] == "local_user"
                         and grant["policy_version"] == policy.version
                         and self._now() < grant["expires_utc"])
            limit = min(run["deadline_utc"], row["started_utc"] + flow["timeout_s"])
            return flow["handler_key"], limit, worker["heartbeat_utc"], run["cancel_requested_utc"] is not None

    def fault(self, owner: str, *, clock: bool = False) -> None:
        """Preserve the last heartbeat and any interrupted attempt for locked recovery."""
        with write(self.path) as db:
            worker = db.get("worker_status", 1)
            _require(worker["owner"] == owner)
            if clock:
                self._invalidate_grants(db, self._now())
            db.update("worker_status", worker, state="faulted",
                      error_code="CLOCK_ANOMALY" if clock else "STORAGE_FAILURE")
