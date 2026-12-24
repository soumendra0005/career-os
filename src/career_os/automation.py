"""Local persistence only. No dispatch, handler loading or external capabilities."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from sqlite3 import Row
import time
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from career_os.db.automation import Repository, write
from career_os.db.automation_schema import TERMINAL
from career_os.db.connection import open_connection, transaction
from career_os.db.migrations import require_current_schema


class ClockFault(ValueError):
    """The wall clock moved behind the owner's durable heartbeat."""


class ClaimStopped(Exception):
    """Roll back the entire in-flight claim, including any consumed grant."""


@dataclass(frozen=True)
class Policy:
    """Trusted, code-defined metadata for empty-config local read-only actions."""

    consent: bool
    version: int = 1
    replay_safe: bool = False


_EDGES = {
    "queued": {"running", "awaiting_approval", "failed", "cancelled", "expired"},
    "retry_wait": {"running", "awaiting_approval", "failed", "cancelled", "expired"},
    "awaiting_approval": {"queued", "denied", "cancelled", "expired"},
    "running": {"succeeded", "retry_wait", "failed", "cancelled", "timed_out", "needs_review"},
    "needs_review": {"succeeded", "failed", "cancelled"},
}


def _require(condition: object) -> None:
    if not condition:
        raise ValueError("Invalid automation request or state.")


def _uuid(value: str) -> str:
    _require(isinstance(value, str) and str(UUID(value)) == value)
    return value


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def _approval_digest(scope: str, approval: Row) -> str:
    return _digest(scope, approval["id"], approval["requested_utc"], approval["expires_utc"])


def _disabled_recurring(schedule: Row | None) -> bool:
    # A one-shot also clears its cursor on successful enqueue. A pause retains it.
    return (schedule is not None and schedule["kind"] != "once"
            and not schedule["enabled"] and schedule["next_due_utc"] is None)


def _input_digest(flow: Row, ref: str | None, policy: Policy) -> str:
    """Pin the reviewed contract at enqueue, including across approval-free retry gaps."""
    return _digest(flow["id"], flow["handler_key"], flow["revision"], ref,
                   policy.version, policy.consent, policy.replay_safe)


def _move(db: Repository, run: Row, state: str, now: int, **changes: object) -> None:
    _require(state in _EDGES.get(run["state"], ()))
    if state in TERMINAL:
        changes["finished_utc"] = now
        grant = db.approval(run["id"])
        if grant:
            db.update("approvals", grant, state="expired" if state == "expired" else "revoked")
    db.update("executions", run, state=state, **changes)


class Automation:
    """Construct with trusted contracts only. No production actions enabled by default."""

    def __init__(self, path: Path, policies: Mapping[str, Policy], clock: Callable[[], float] = time.time):
        self.path = path
        self._clock = clock
        self._policies = dict(policies)
        for key, policy in self._policies.items():
            _require(re.fullmatch("[a-z][a-z0-9_]{0,63}", key))
            _require(type(policy.consent) is bool and type(policy.replay_safe) is bool)
            _require(type(policy.version) is int and policy.version > 0)

    def _now(self) -> int:
        return int(self._clock())

    def status(self, limit: int = 50) -> tuple[Row | None, list[Row]]:
        """Read worker status and recent execution summaries in one snapshot."""
        _require(type(limit) is int and 1 <= limit <= 50)
        with open_connection(self.path, read_only=True) as conn, transaction(conn):
            require_current_schema(conn)
            db = Repository(conn)
            return db.worker(), db.history(limit)

    def workflow(self, handler: str, revision: int = 1, *, max_attempts: int = 3,
                 timeout_s: int = 60, enabled: bool = True) -> str:
        _require(handler in self._policies and type(enabled) is bool)
        _require(all(type(n) is int for n in (revision, max_attempts, timeout_s)))
        key = str(uuid4())
        with write(self.path) as db:
            _require(not enabled or not db.outstanding(handler))
            db.insert("workflows", id=key, handler_key=handler, revision=revision,
                      enabled=enabled, validated_config_json="{}", max_attempts=max_attempts,
                      timeout_s=timeout_s)
        return key

    def set_enabled(self, workflow: str, enabled: bool) -> None:
        with write(self.path) as db:
            row = db.get("workflows", _uuid(workflow))
            _require(type(enabled) is bool and not db.outstanding(row["handler_key"]))
            _require(not enabled or row["handler_key"] in self._policies)
            db.update("workflows", row, enabled=enabled)

    def schedule(self, workflow: str, kind: str, zone: str, due: int, *,
                 local_time: str | None = None, interval_s: int | None = None,
                 grace_s: int = 300) -> str:
        with write(self.path) as db:
            return self._schedule(db, workflow, kind, zone, due, local_time, interval_s, grace_s)

    def _schedule(self, db: Repository, workflow: str, kind: str, zone: str, due: int,
                  local_time: str | None, interval_s: int | None, grace_s: int) -> str:
        _require(0 < len(zone) <= 128 and type(due) is int and type(grace_s) is int)
        ZoneInfo(zone)
        _require(interval_s is None or type(interval_s) is int)
        if local_time is not None:
            _require(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", local_time))
        key = str(uuid4())
        _require(db.get("workflows", _uuid(workflow))["enabled"])
        db.insert("schedules", id=key, workflow_id=workflow, enabled=1, kind=kind,
                  zone=zone, next_due_utc=due, anchor_utc=None if kind == "daily" else due,
                  interval_s=interval_s, local_time=local_time, grace_s=grace_s)
        return key

    def _binding(self, workflow: Row, run: Row) -> tuple[Policy, str]:
        key = workflow["handler_key"]
        _require(key in self._policies and workflow["validated_config_json"] == "{}")
        policy = self._policies[key]
        ref = run["input_ref"]
        if ref is not None:
            _uuid(ref)
        _require(run["input_digest"] == _input_digest(workflow, ref, policy))
        return policy, _digest(run["id"], workflow["id"], key, workflow["revision"],
                               "{}", run["input_digest"], "local", 0, policy.version,
                               run["request_key"], run["schedule_id"], run["occurrence_utc"],
                               run["deadline_utc"])

    def enqueue(self, workflow: str, request: str, *, input_ref: str | None = None,
                lifetime: int = 900) -> str:
        with write(self.path) as db:
            return self._enqueue(db, _uuid(workflow), _uuid(request), input_ref, lifetime, self._now())

    def record_slot(self, schedule: str, expected_due: int, occurrence: int,
                    next_due: int | None, skipped: int = 0) -> str | None:
        """Commit a caller-resolved slot and its successor together."""
        with write(self.path) as db:
            row = db.get("schedules", _uuid(schedule))
            now = self._now()
            return self._record_slot(db, row, expected_due, occurrence, next_due, skipped, now)

    def _record_slot(self, db: Repository, row: Row, expected_due: int, occurrence: int,
                     next_due: int | None, skipped: int, now: int) -> str | None:
        schedule = row["id"]
        _require(row["enabled"] and row["next_due_utc"] == expected_due)
        _require(expected_due <= occurrence <= now and skipped >= 0)
        _require((row["kind"] == "once") == (next_due is None))
        _require(next_due is None or next_due > now)
        _require(row["kind"] != "once" or occurrence == expected_due)
        flow = db.get("workflows", row["workflow_id"])
        _require(flow["enabled"])
        result = None
        if now - occurrence > row["grace_s"]:
            disposition = "missed"
        elif db.outstanding(flow["handler_key"]):
            disposition = "suppressed"
        else:
            result = self._enqueue(db, flow["id"], f"{schedule}:{occurrence}", None,
                                   900, now, schedule, occurrence)
            disposition = "enqueued"
        db.update("schedules", row, enabled=next_due is not None, next_due_utc=next_due,
                  missed_count=row["missed_count"] + skipped + int(result is None),
                  last_disposition=disposition)
        return result

    def _enqueue(self, db: Repository, workflow: str, request: str, ref: str | None,
                 lifetime: int, now: int, schedule: str | None = None,
                 occurrence: int | None = None) -> str:
        if ref is not None:
            _uuid(ref)
        _require(type(lifetime) is int and lifetime > 0)
        existing = db.request(request)
        if existing:
            _require(existing["workflow_id"] == workflow and existing["input_ref"] == ref)
            return existing["id"]
        flow = db.get("workflows", workflow)
        handler = flow["handler_key"]
        _require(flow["enabled"] and handler in self._policies and not db.outstanding(handler))
        _require(flow["validated_config_json"] == "{}")
        key = str(uuid4())
        state = "awaiting_approval" if self._policies[handler].consent else "queued"
        db.insert("executions", id=key, workflow_id=workflow, schedule_id=schedule,
                  occurrence_utc=now if occurrence is None else occurrence, created_utc=now,
                  request_key=request, input_ref=ref,
                  input_digest=_input_digest(flow, ref, self._policies[handler]), state=state,
                  available_utc=now, deadline_utc=now + lifetime)
        return key

    def request_approval(self, execution: str, lifetime: int = 900) -> tuple[str, str]:
        _require(type(lifetime) is int and 1 <= lifetime <= 900)
        with write(self.path) as db:
            run = db.get("executions", _uuid(execution))
            policy, scope = self._binding(db.get("workflows", run["workflow_id"]), run)
            now = self._now()
            worker = db.worker()
            _require(not worker or worker["heartbeat_utc"] <= now)
            _require(policy.consent and run["state"] == "awaiting_approval")
            _require(run["created_utc"] <= now < run["deadline_utc"] and not db.approval(execution))
            key = str(uuid4())
            expires = min(now + lifetime, run["deadline_utc"])
            digest = _digest(scope, key, now, expires)
            db.insert("approvals", id=key, execution_id=execution, action_digest=digest,
                      policy_version=policy.version, state="pending", requested_utc=now,
                      expires_utc=expires)
            return key, digest

    @staticmethod
    def _expire(db: Repository, run: Row, grant: Row | None, now: int) -> bool:
        worker = db.worker()
        if grant and worker and worker["heartbeat_utc"] > now:
            Automation._invalidate_grants(db, now)
            return True
        if now >= run["deadline_utc"]:
            _move(db, run, "expired", now)
            return True
        if grant and (now >= grant["expires_utc"] or now < grant["requested_utc"]
                      or (grant["decided_utc"] is not None and now < grant["decided_utc"])):
            db.update("approvals", grant, state="expired")
            target = "awaiting_approval" if grant["state"] == "granted" else "expired"
            _move(db, run, target, now)
            return True
        return False

    @staticmethod
    def _invalidate_grants(db: Repository, now: int) -> None:
        """A future heartbeat means the wall clock cannot establish consent age."""
        for grant in db.live_approvals():
            run = db.get("executions", grant["execution_id"])
            db.update("approvals", grant, state="expired")
            refresh = grant["state"] == "granted" and now < run["deadline_utc"]
            _move(db, run, "awaiting_approval" if refresh else "expired", now)

    def expire(self, execution: str) -> bool:
        with write(self.path) as db:
            run = db.get("executions", _uuid(execution))
            if run["state"] not in ("queued", "retry_wait", "awaiting_approval"):
                return False
            return self._expire(db, run, db.approval(execution), self._now())

    def revoke(self, approval: str) -> bool:
        """Withdraw exactly one live request or grant before it is consumed."""
        with write(self.path) as db:
            row = db.get("approvals", _uuid(approval))
            _require(row["state"] in ("pending", "granted"))
            run = db.get("executions", row["execution_id"])
            _require(run["state"] in ("awaiting_approval", "queued"))
            now = self._now()
            if self._expire(db, run, row, now):
                return False
            _move(db, run, "cancelled", now, cancel_requested_utc=now)
            return True

    def decide(self, approval: str, digest: str, *, grant: bool) -> bool:
        with write(self.path) as db:
            row = db.get("approvals", _uuid(approval))
            run = db.get("executions", row["execution_id"])
            _require(row["state"] == "pending" and run["state"] == "awaiting_approval")
            policy, scope = self._binding(db.get("workflows", run["workflow_id"]), run)
            expected = _approval_digest(scope, row)
            _require(type(grant) is bool and digest == expected == row["action_digest"])
            _require(policy.consent and row["policy_version"] == policy.version)
            now = self._now()
            if self._expire(db, run, row, now):
                return False
            db.update("approvals", row, state="granted" if grant else "denied",
                      decision_actor="local_user", decided_utc=now)
            _move(db, run, "queued" if grant else "denied", now)
            return True

    def register(self, pid: int) -> str:
        """Persist identity only. The caller must hold the process lock."""
        _require(type(pid) is int and pid > 0)
        with write(self.path) as db:
            return self._register(db, pid)

    def _register(self, db: Repository, pid: int) -> str:
        row = db.worker()
        now = self._now()
        owner = str(uuid4())
        if row:
            _require(row["state"] in ("stopped", "faulted") and not db.running())
            db.update("worker_status", row, owner=owner, pid=pid, state="idle",
                      started_utc=now, heartbeat_utc=now, working_set_bytes=None,
                      cpu_ms=None, sample_utc=None, error_code=None)
        else:
            db.insert("worker_status", id=1, owner=owner, pid=pid, state="idle",
                      started_utc=now, heartbeat_utc=now)
        return owner

    def heartbeat(self, owner: str, *, memory: int | None = None,
                  cpu_ms: int | None = None, stop: bool = False) -> None:
        _require(type(stop) is bool)
        _require(all(n is None or type(n) is int for n in (memory, cpu_ms)))
        with write(self.path) as db:
            worker = db.get("worker_status", 1)
            _require(worker["owner"] == _uuid(owner) and worker["state"] in ("idle", "busy"))
            _require(not stop or not db.running())
            now = self._now()
            if now < worker["heartbeat_utc"]:
                raise ClockFault
            _require((memory is None) == (cpu_ms is None))
            db.update("worker_status", worker, heartbeat_utc=now, working_set_bytes=memory,
                      cpu_ms=cpu_ms, sample_utc=now if memory is not None else None,
                      state="stopped" if stop else worker["state"])

    def claim(self, owner: str, *, manual: bool = False,
              stopping: Callable[[], bool] | None = None) -> str | None:
        """Return an attempt ID only after consuming consent and committing ownership."""
        with write(self.path) as db:
            worker = db.get("worker_status", 1)
            _require(worker["owner"] == _uuid(owner))
            if worker["state"] != "idle" or db.running() or (stopping and stopping()):
                return None
            ready_at = self._now()
            if ready_at < worker["heartbeat_utc"]:
                if manual or stopping is not None:
                    raise ClockFault
                self._invalidate_grants(db, ready_at)
                return None
            if stopping is not None:
                for waiting in db.expired_waits(ready_at):
                    self._expire(db, waiting, db.approval(waiting["id"]), ready_at)
            run = db.ready(ready_at, manual=manual)
            if run is None:
                return None
            flow = db.get("workflows", run["workflow_id"])
            grant = db.approval(run["id"])
            count = db.attempts(run["id"])
            try:
                policy, scope = self._binding(flow, run)
            except ValueError:
                _move(db, run, "failed", self._now(), result_code="INVALID_INPUT")
                return None
            schedule = db.get("schedules", run["schedule_id"]) if run["schedule_id"] else None
            if stopping and stopping():
                return None
            now = self._now()
            if (manual or stopping is not None) and now < ready_at:
                raise ClockFault
            if self._expire(db, run, grant, now):
                return None
            if (not flow["enabled"] or run["cancel_requested_utc"] is not None
                    or _disabled_recurring(schedule)):
                _move(db, run, "cancelled", now)
                return None
            if schedule and not count and now > run["occurrence_utc"] + schedule["grace_s"]:
                _move(db, run, "expired", now)
                return None
            if count >= flow["max_attempts"] or now < run["available_utc"]:
                _move(db, run, "failed", now)
                return None
            if grant:
                if not (policy.consent and grant["state"] == "granted"
                        and grant["execution_id"] == run["id"]
                        and grant["action_digest"] == _approval_digest(scope, grant)
                        and grant["policy_version"] == policy.version
                        and grant["decision_actor"] == "local_user"):
                    _move(db, run, "failed", now, result_code="INVALID_APPROVAL")
                    return None
                db.update("approvals", grant, state="consumed", consumed_utc=now)
            elif policy.consent:
                _move(db, run, "awaiting_approval", now)
                return None
            _move(db, run, "running", now)
            key = str(uuid4())
            db.insert("attempts", id=key, execution_id=run["id"], ordinal=count + 1,
                      owner=owner, state="running", started_utc=now)
            db.update("worker_status", worker, state="busy", heartbeat_utc=now)
            if stopping and stopping():
                raise ClaimStopped
            return key

    def cancel(self, execution: str) -> None:
        with write(self.path) as db:
            run = db.get("executions", _uuid(execution))
            now = self._now()
            if run["state"] == "running":
                if run["cancel_requested_utc"] is None:
                    db.update("executions", run, cancel_requested_utc=now)
            else:
                _require(run["state"] in ("queued", "retry_wait", "awaiting_approval"))
                _move(db, run, "cancelled", now, cancel_requested_utc=now)

    def finish(self, owner: str, attempt: str, outcome: str) -> None:
        """Record confirmed local outcomes. Uncertain effects always require review."""
        _require(outcome in ("succeeded", "failed", "cancelled", "transient", "uncertain", "timed_out"))
        with write(self.path) as db:
            worker = db.get("worker_status", 1)
            row = db.get("attempts", _uuid(attempt))
            _require(worker["owner"] == row["owner"] == _uuid(owner))
            _require(row["state"] == "running" and worker["state"] == "busy")
            run = db.get("executions", row["execution_id"])
            flow = db.get("workflows", run["workflow_id"])
            now = self._now()
            if now < worker["heartbeat_utc"]:
                raise ClockFault
            limit = min(run["deadline_utc"], row["started_utc"] + flow["timeout_s"])
            changes = {}
            code = None
            if outcome == "uncertain":
                state, closed, code = "needs_review", "interrupted", "OUTCOME_UNKNOWN"
            elif now >= limit or outcome == "timed_out":
                state = closed = "timed_out"
            elif run["cancel_requested_utc"] is not None or outcome == "cancelled":
                state = closed = "cancelled"
            elif (outcome == "transient" and run["schedule_id"] is not None
                  and _disabled_recurring(db.get("schedules", run["schedule_id"]))):
                state, closed, code = "cancelled", "failed", "TRANSIENT"
            elif outcome == "transient":
                due = now + 5 * 2 ** (row["ordinal"] - 1)
                state = closed = "failed"
                try:
                    policy, _ = self._binding(flow, run)
                except ValueError:
                    code = "INVALID_INPUT"
                else:
                    code = "TRANSIENT"
                    if (policy.replay_safe and row["ordinal"] < flow["max_attempts"]
                            and due < run["deadline_utc"]):
                        state = "retry_wait"
                        changes["available_utc"] = due
            else:
                _require(outcome in ("failed", "succeeded"))
                state = closed = outcome
                if state == "failed":
                    code = "INTERNAL_ERROR"
            db.update("attempts", row, state=closed, finished_utc=now, error_code=code)
            _move(db, run, state, now, result_code=code, **changes)
            db.update("worker_status", worker, state="idle", heartbeat_utc=now)

    def reconcile(self, execution: str, verified_state: str) -> None:
        """Only for a human-confirmed reconciliation, never automatic recovery."""
        with write(self.path) as db:
            run = db.get("executions", _uuid(execution))
            _require(run["state"] == "needs_review")
            _move(db, run, verified_state, self._now())
