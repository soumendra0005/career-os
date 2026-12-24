"""Synthetic persistence tests. No handler, scheduler or worker process."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier
from uuid import uuid4

import pytest

from career_os.automation import Automation, Policy
from career_os.db import backup_database, initialize_database, open_connection
from career_os.db.automation import Repository
from career_os.db.automation_schema import TABLES


def key():
    return str(uuid4())


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "isolated.db"
    assert initialize_database(path) == 2
    clock = [1000]
    service = Automation(path, {"check": Policy(False, replay_safe=True),
                                "restricted": Policy(True, replay_safe=True)}, lambda: clock[0])
    return service, clock, service.register(42)


def read(service, table, identity):
    with open_connection(service.path, read_only=True) as conn:
        return Repository(conn).get(table, identity)


def state(service, run):
    return read(service, "executions", run)["state"]


def protected(service, lifetime=60, grant=True):
    run = service.enqueue(service.workflow("restricted"), key(), lifetime=lifetime)
    approval, digest = service.request_approval(run, 10)
    if grant:
        assert service.decide(approval, digest, grant=True)
    return run, approval, digest


def race(*calls):
    barrier = Barrier(len(calls))

    def execute(call):
        barrier.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(execute, calls, timeout=15))


def test_fresh_constraints(store):
    s, _, owner = store
    flow = s.workflow("check")
    with open_connection(s.path) as conn:
        assert len(TABLES) == 6
        for name in TABLES:
            conn.execute(f"SELECT * FROM {name} LIMIT 0")
        for sql in [
            "UPDATE automation_workflows SET revision=2",
            "UPDATE automation_worker_status SET pid=0",
            "UPDATE automation_worker_status SET id=2",
            "UPDATE automation_worker_status SET cpu_ms=-1",
            "INSERT INTO automation_workflows VALUES ('x','other',1,0,'[]',1,1)",
            "INSERT INTO automation_workflows VALUES ('x','other',1,0,'{}',4,1)",
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        s.workflow("check", 2)
    with pytest.raises(ValueError):
        s.workflow("not_registered")
    with pytest.raises(ValueError):
        s.enqueue(flow, key(), input_ref="secret sentinel")
    with pytest.raises(ValueError):
        s.heartbeat(key())
    s.heartbeat(owner, memory=120, cpu_ms=8)
    assert read(s, "worker_status", 1)["working_set_bytes"] == 120


@pytest.mark.parametrize("kind,params", [
    ("once", {"interval_s": 60}), ("interval", {}), ("interval", {"interval_s": 59}),
    ("daily", {}), ("daily", {"local_time": "24:00"}), ("daily", {"grace_s": 301}),
])
def test_bad_schedule(store, kind, params):
    s, _, _ = store
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        s.schedule(s.workflow("check"), kind, "UTC", 1000, **params)


def test_schedule_fk_slots_and_suppression(store):
    s, now, owner = store
    flow = s.workflow("check")
    other = s.workflow("restricted")
    schedule = s.schedule(flow, "interval", "UTC", 1000, interval_s=60)
    run = s.record_slot(schedule, 1000, 1000, 1060)
    with pytest.raises(ValueError):
        s.record_slot(schedule, 1000, 1000, 1060)
    now[0] = 1060
    assert s.record_slot(schedule, 1060, 1060, 1120) is None
    assert read(s, "schedules", schedule)["missed_count"] == 1
    with open_connection(s.path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE automation_executions SET workflow_id=?", (other,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM automation_workflows WHERE id=?", (flow,))
    now[0] = 1301
    assert s.claim(owner) is None
    assert state(s, run) == "expired"
    with open_connection(s.path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("""INSERT INTO automation_executions
                (id,workflow_id,schedule_id,occurrence_utc,created_utc,request_key,
                 input_digest,state,available_utc,deadline_utc)
                SELECT ?,workflow_id,schedule_id,occurrence_utc,created_utc,?,
                 input_digest,'queued',available_utc,deadline_utc FROM automation_executions""",
                         (key(), key()))


def test_duplicate_requests_and_concurrent_claims(store):
    s, _, owner = store
    flow, request = s.workflow("check"), key()
    submit = lambda: s.enqueue(flow, request)
    run, same = race(submit, submit)
    assert run == same
    with pytest.raises(ValueError):
        s.enqueue(flow, key())
    with pytest.raises(ValueError):
        s.set_enabled(flow, False)
    results = race(lambda: s.claim(owner), lambda: s.claim(owner))
    assert results.count(None) == 1
    attempt = next(filter(None, results))
    with pytest.raises(ValueError):
        s.finish(key(), attempt, "succeeded")
    s.finish(owner, attempt, "succeeded")
    assert state(s, run) == "succeeded"
    assert submit() == run
    for call in (lambda: s.finish(owner, attempt, "failed"), lambda: s.cancel(run),
                 lambda: s.reconcile(run, "failed"), lambda: s.request_approval(run)):
        with pytest.raises(ValueError):
            call()
    s.set_enabled(flow, False)
    s.workflow("check", 2)


@pytest.mark.parametrize("offset,lifetime,expected", [
    (9, 60, "running"), (10, 60, "awaiting_approval"), (11, 60, "awaiting_approval"),
    (10, 10, "expired"), (12, 10, "expired"),
])
def test_expiry_racing_claim(store, offset, lifetime, expected):
    s, now, owner = store
    run, approval, digest = protected(s, lifetime)
    now[0] += offset
    results = race(lambda: s.claim(owner), lambda: s.expire(run), lambda: s.claim(owner))
    assert state(s, run) == expected
    assert sum(isinstance(x, str) for x in results) == int(expected == "running")
    assert read(s, "approvals", approval)["state"] == (
        "consumed" if expected == "running" else "expired"
    )
    with pytest.raises(ValueError):
        s.decide(approval, digest, grant=True)
    if expected == "awaiting_approval":
        assert s.claim(owner) is None
        new, binding = s.request_approval(run)
        assert new != approval and s.decide(new, binding, grant=True)
        assert s.claim(owner)
        assert read(s, "approvals", approval)["state"] == "expired"


@pytest.mark.parametrize("result", ["denied", "revoked", "expired"])
def test_invalid_authorization(store, result):
    s, now, owner = store
    run, approval, digest = protected(s, grant=False)
    with pytest.raises(ValueError):
        s.decide(approval, "0" * 64, grant=True)
    if result == "denied":
        s.decide(approval, digest, grant=False)
    elif result == "revoked":
        s.cancel(run)
    else:
        now[0] += 10
        assert not s.decide(approval, digest, grant=True)
    assert read(s, "approvals", approval)["state"] == result
    with pytest.raises(ValueError):
        s.decide(approval, digest, grant=True)
    assert s.claim(owner) is None


@pytest.mark.parametrize("field,value", [
    ("action_digest", "0" * 64), ("decision_actor", "other"), ("policy_version", 2),
])
def test_changed_grant_fails_closed(store, field, value):
    s, _, owner = store
    run, approval, _ = protected(s)
    with open_connection(s.path) as conn:
        conn.execute(f"UPDATE automation_approvals SET {field}=?", (value,))
    assert s.claim(owner) is None
    assert state(s, run) == "failed"
    assert read(s, "approvals", approval)["state"] == "revoked"


def test_failure_after_consumption_rolls_back(store):
    s, _, owner = store
    run, approval, _ = protected(s)
    with open_connection(s.path) as conn:
        conn.execute("""CREATE TRIGGER refuse BEFORE INSERT ON automation_attempts
                        BEGIN SELECT RAISE(ABORT,'simulated'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        s.claim(owner)
    assert state(s, run) == "queued"
    assert read(s, "approvals", approval)["state"] == "granted"
    assert read(s, "worker_status", 1)["state"] == "idle"


def test_retry_requires_fresh_grant_and_uncertain_blocks(store):
    s, now, owner = store
    run, approval, _ = protected(s)
    s.finish(owner, s.claim(owner), "transient")
    assert state(s, run) == "retry_wait"
    assert s.claim(owner) is None
    now[0] += 5
    assert s.claim(owner) is None
    assert state(s, run) == "awaiting_approval"
    new, digest = s.request_approval(run)
    assert new != approval and s.decide(new, digest, grant=True)
    attempt = s.claim(owner)
    assert read(s, "attempts", attempt)["ordinal"] == 2
    s.finish(owner, attempt, "uncertain")
    assert state(s, run) == "needs_review" and s.claim(owner) is None
    with pytest.raises(ValueError):
        s.reconcile(run, "queued")
    s.reconcile(run, "failed")
    assert state(s, run) == "failed"


def test_cancel_timeout_and_backup_restore(store, tmp_path):
    s, now, owner = store
    flow = s.workflow("check", timeout_s=2)
    run = s.enqueue(flow, key())
    attempt = s.claim(owner)
    s.cancel(run)
    assert state(s, run) == "running"
    s.finish(owner, attempt, "cancelled")
    assert state(s, run) == "cancelled"
    second = s.enqueue(flow, key())
    attempt = s.claim(owner)
    now[0] += 2
    s.finish(owner, attempt, "timed_out")
    assert state(s, second) == "timed_out"
    protected(s)
    snapshot = backup_database(s.path, tmp_path / "backup")
    restored = backup_database(snapshot, tmp_path / "restore")
    with open_connection(s.path, read_only=True) as source:
        with open_connection(restored, read_only=True) as copy:
            assert not copy.execute("PRAGMA foreign_key_check").fetchall()
            assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            for table in TABLES:
                sql = f"SELECT * FROM {table} ORDER BY id"
                assert copy.execute(sql).fetchall() == source.execute(sql).fetchall()

def test_fresh_authorization_rejects_old_preview_and_replayed_decision(store):
    s, now, owner = store
    run, old, old_digest = protected(s)
    now[0] += 10
    assert s.expire(run)
    new, digest = s.request_approval(run)
    assert new != old and digest != old_digest
    with pytest.raises(ValueError):
        s.decide(new, old_digest, grant=True)

    def decide():
        try:
            return s.decide(new, digest, grant=True)
        except ValueError:
            return False

    assert sorted(race(decide, decide)) == [False, True]
    assert s.claim(owner)
    assert read(s, "approvals", new)["state"] == "consumed"


def test_retry_limit_and_disabled_revision(store):
    s, now, owner = store
    flow = s.workflow("check", max_attempts=2)
    run = s.enqueue(flow, key())
    for _ in range(2):
        s.finish(owner, s.claim(owner), "transient")
        now[0] += 5
    assert state(s, run) == "failed" and s.claim(owner) is None
    s.set_enabled(flow, False)
    with pytest.raises(ValueError):
        s.enqueue(flow, key())


def test_tampered_inputs_and_diagnostics(store):
    s, _, owner = store
    run, approval, _ = protected(s)
    with open_connection(s.path) as conn:
        conn.execute("UPDATE automation_executions SET input_ref=?", (key(),))
    assert s.claim(owner) is None
    assert read(s, "approvals", approval)["state"] == "revoked"
    assert read(s, "executions", run)["result_code"] == "INVALID_INPUT"
    ordinary = s.enqueue(s.workflow("check"), key())
    attempt = s.claim(owner)
    with pytest.raises(ValueError):
        s.finish(owner, attempt, "secret sentinel")
    s.finish(owner, attempt, "failed")
    assert read(s, "executions", ordinary)["result_code"] == "INTERNAL_ERROR"
    with open_connection(s.path, read_only=True) as conn:
        assert "secret sentinel" not in "\n".join(conn.iterdump())


def test_status_and_worker_identity(store):
    s, now, owner = store
    run, _, _ = protected(s)
    s.heartbeat(owner, memory=100, cpu_ms=1)
    worker, history = s.status(1)
    assert worker["owner"] == owner and worker["cpu_ms"] == 1
    assert history[0]["id"] == run and "input_ref" not in history[0].keys()
    now[0] += 100
    with pytest.raises(ValueError):
        s.register(43)
    s.heartbeat(owner, stop=True)
    assert s.register(43) != owner
    with pytest.raises(ValueError):
        s.heartbeat(owner)


def test_retry_cannot_lose_consent_requirement_after_policy_change(store):
    s, now, owner = store
    run, approval, _ = protected(s)
    s.finish(owner, s.claim(owner), "transient")
    now[0] += 5
    changed = Automation(s.path, {"restricted": Policy(False, version=2)}, lambda: now[0])
    assert changed.claim(owner) is None
    assert state(s, run) == "failed"
    assert read(s, "approvals", approval)["state"] == "consumed"


@pytest.mark.parametrize("offset", [9, 10])
def test_cancel_claim_expiry_serialized(store, offset):
    s, now, owner = store
    run, approval, _ = protected(s)
    now[0] += offset
    attempt, _, _ = race(lambda: s.claim(owner), lambda: s.cancel(run), lambda: s.expire(run))
    record = read(s, "approvals", approval)
    if attempt:
        assert offset == 9 and record["state"] == "consumed"
        assert read(s, "executions", run)["cancel_requested_utc"] == now[0]
        s.finish(owner, attempt, "cancelled")
    else:
        assert record["state"] in ("revoked", "expired")
    assert state(s, run) == "cancelled" and s.claim(owner) is None
    with pytest.raises(ValueError):
        s.reconcile(run, "succeeded")


def test_scheduler_and_clock_rollback_cannot_bypass_consent(store):
    s, now, owner = store
    flow = s.workflow("restricted")
    slot = s.schedule(flow, "once", "UTC", now[0])
    run = s.record_slot(slot, now[0], now[0], None)
    assert s.claim(owner) is None
    approval, digest = s.request_approval(run)
    now[0] += 2
    s.decide(approval, digest, grant=True)
    now[0] -= 1
    assert s.claim(owner) is None
    assert read(s, "approvals", approval)["state"] == "expired"
    assert state(s, run) == "awaiting_approval"


def test_future_heartbeat_invalidates_queued_consent(store):
    s, now, owner = store
    run, approval, _ = protected(s)
    now[0] += 15
    s.heartbeat(owner)
    now[0] -= 10
    assert s.claim(owner) is None
    assert read(s, "approvals", approval)["state"] == "expired"
    assert state(s, run) == "awaiting_approval"


def test_changed_contract_on_transient_failure_releases_claim(store):
    s, now, owner = store
    run, _, _ = protected(s)
    attempt = s.claim(owner)
    changed = Automation(s.path, {"restricted": Policy(True, version=2)}, lambda: now[0])
    changed.finish(owner, attempt, "transient")
    assert state(s, run) == "failed"
    assert read(s, "worker_status", 1)["state"] == "idle"
    assert read(s, "attempts", attempt)["state"] == "failed"
