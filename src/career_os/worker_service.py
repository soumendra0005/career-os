"""Worker operations over the existing automation ledger."""

import os
from datetime import datetime
from collections.abc import Callable
from pathlib import Path
from sqlite3 import Row
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from career_os.automation import (
    Automation, ClockFault, Policy, _approval_digest, _disabled_recurring, _move, _require, _uuid,
)
from career_os.db.automation import Repository, write
from career_os.db.connection import open_connection, transaction
from career_os.handlers import HANDLERS
from career_os.scheduling import BATCH_LIMIT, due_slot, first_daily, resolve_once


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
    def __init__(self, path: Path, clock=time.time, monotonic=time.monotonic):
        super().__init__(path, {name: h.policy for name, h in HANDLERS.items()}, clock)
        self.monotonic = monotonic

    def _binding(self, workflow: Row, run: Row) -> tuple[Policy, str]:
        _require(workflow["revision"] == 1 and run["input_ref"] is None)
        if run["schedule_id"] is not None:
            schedule = _uuid(run["schedule_id"])
            _require(run["request_key"] == f"{schedule}:{run['occurrence_utc']}")
        else:
            _uuid(run["request_key"])
        return super()._binding(workflow, run)

    def _revision(self, db: Repository, handler: str) -> str:
        _require(handler in HANDLERS)
        row = db.revision(handler)
        if row is not None:
            _require(row["validated_config_json"] == "{}")
            return row["id"]
        _require(not db.outstanding(handler))
        workflow = str(uuid4())
        db.insert("workflows", id=workflow, handler_key=handler, revision=1,
                  enabled=1, validated_config_json="{}", max_attempts=3, timeout_s=60)
        return workflow

    def submit(self, handler: str, request: str, lifetime: int = 900) -> str:
        with write(self.path) as db:
            workflow = self._revision(db, handler)
            return self._enqueue(db, workflow, _uuid(request), None, lifetime, self._now())

    def create_schedule(self, handler: str, kind: str, zone: str, *,
                        at: str | None = None, seconds: int | None = None,
                        fold: int | None = None, grace: int = 300) -> str:
        now = self._now()
        wall = None
        _require(isinstance(zone, str) and 0 < len(zone) <= 128)
        _require(at is None or isinstance(at, str) and 0 < len(at) <= 32)
        if kind == "daily":
            _require(at and seconds is None and fold is None)
            wall = at
            due = first_daily(now, wall, zone)
        elif kind == "once":
            _require(at and seconds is None)
            due = resolve_once(datetime.fromisoformat(at), zone, fold)
        else:
            _require(kind == "interval" and type(seconds) is int and seconds >= 60)
            _require(at is not None or fold is None)
            due = resolve_once(datetime.fromisoformat(at), zone, fold) if at else now + seconds
            _require(due + seconds <= 2**63 - 1)
        _require(type(grace) is int and 0 <= grace <= 300)
        with write(self.path) as db:
            return self._schedule(db, self._revision(db, handler), kind, zone,
                                  due, wall, seconds, grace)

    def schedules(self) -> list[Row]:
        with open_connection(self.path, read_only=True) as conn:
            return Repository(conn).schedules()

    def control(self, schedule: str, action: str) -> None:
        with write(self.path) as db:
            row = db.get("schedules", _uuid(schedule))
            _require(action in ("resume", "pause", "disable"))
            _require(row["next_due_utc"] is not None)
            if action == "resume":
                _require(not row["enabled"] and db.get("workflows", row["workflow_id"])["enabled"])
                ZoneInfo(row["zone"])
                db.update("schedules", row, enabled=True)
            elif action == "pause":
                _require(row["enabled"])
                db.update("schedules", row, enabled=False)
            else:
                db.update("schedules", row, enabled=False, next_due_utc=None)
                run = db.open_slot(schedule)
                if run and run["state"] in ("queued", "retry_wait", "awaiting_approval"):
                    _move(db, run, "cancelled", self._now())

    def advance(self, owner: str, stopping: Callable[[], bool]) -> int:
        """Bound one worker pass. Re-read all cursors under the same write lock."""
        with write(self.path) as db:
            worker = db.get("worker_status", 1)
            _require(worker["owner"] == _uuid(owner) and worker["state"] == "idle")
            now = self._now()
            if now < worker["heartbeat_utc"]:
                raise ClockFault
            rows = db.due_schedules(now, BATCH_LIMIT)
            for row in rows:
                if stopping():
                    break
                flow = db.get("workflows", row["workflow_id"])
                if (not flow["enabled"] or flow["handler_key"] not in HANDLERS
                        or flow["revision"] != 1 or flow["validated_config_json"] != "{}"):
                    db.update("schedules", row, enabled=False)
                    continue
                try:
                    slot = due_slot(row, now)
                except ZoneInfoNotFoundError:
                    db.update("schedules", row, enabled=False, last_disposition="invalid_zone")
                    continue
                except (ValueError, OverflowError, OSError):
                    db.update("schedules", row, enabled=False)
                    continue
                self._record_slot(db, row, row["next_due_utc"], slot.occurrence,
                                  slot.successor, slot.skipped, now)
            return len(rows)

    def wake_delay(self) -> float:
        with open_connection(self.path, read_only=True) as conn:
            due = Repository(conn).next_wake()
        return 5.0 if due is None else min(5.0, max(1.0, due - self._clock()))

    def preview(self, execution: str) -> tuple[str, str, str, int]:
        """Issue or re-display a pending local preview without granting authority."""
        with open_connection(self.path, read_only=True) as conn:
            current = Repository(conn).approval(_uuid(execution))
        if current is None:
            self.request_approval(execution)
        with open_connection(self.path, read_only=True) as conn, transaction(conn):
            db = Repository(conn)
            run = db.get("executions", execution)
            flow = db.get("workflows", run["workflow_id"])
            policy, scope = self._binding(flow, run)
            approval = db.approval(execution)
            _require(policy.consent and approval and approval["state"] == "pending")
            _require(approval["requested_utc"] <= self._now() < approval["expires_utc"])
            _require(approval["action_digest"] == _approval_digest(scope, approval))
            return flow["handler_key"], approval["id"], approval["action_digest"], approval["expires_utc"]

    def _recover_locked(self) -> str:
        """Called only inside the OS lock. Reconcile and replace ownership atomically."""
        with write(self.path) as db:
            db.check_integrity()
            for zone in db.zones():
                try:
                    ZoneInfo(zone)
                except (ValueError, ZoneInfoNotFoundError):
                    db.pause_zone(zone)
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
                elif (run["cancel_requested_utc"] is not None or not flow["enabled"]
                      or (run["schedule_id"] is not None
                          and _disabled_recurring(db.get("schedules", run["schedule_id"])))):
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
