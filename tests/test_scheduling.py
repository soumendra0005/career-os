"""Phase 4.4 synthetic fixtures. All timestamps are controlled UTC seconds."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
import socket
import sqlite3
import subprocess
import sys
from threading import Barrier, Event
from uuid import uuid4

import pytest

from career_os import worker
from career_os.automation import ClockFault
from career_os.config import load_config
from career_os.db import initialize_database, open_connection
from career_os.db.automation import Repository
from career_os.scheduling import BATCH_LIMIT, first_daily, resolve_once
from career_os.worker_service import ManualService


def utc(value):
    return int(datetime.fromisoformat(value + "+00:00").timestamp())


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    path = load_config().db_path
    assert path.resolve().is_relative_to(tmp_path.resolve())
    initialize_database(path)
    clock = [utc("2026-12-25T03:30")]
    return ManualService(path, lambda: clock[0]), clock


def read(s, table, key):
    with open_connection(s.path, read_only=True) as conn:
        return Repository(conn).get(table, key)


def tick(s, owner):
    return s.advance(owner, lambda: False)


def race(*calls):
    barrier = Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls, timeout=15))


def test_interval_direct_jump_and_stable_occurrence(workspace):
    s, now = workspace
    owner = s.register(10)
    sid = s.create_schedule("health_check", "interval", "Asia/Kolkata", seconds=60)
    assert tick(s, owner) == 0 and s.wake_delay() == 5
    now[0] += 59
    assert s.wake_delay() == 1
    now[0] += 60 * 1_000_000 + 1
    assert sorted(race(lambda: tick(s, owner), lambda: tick(s, owner))) == [0, 1]
    row = read(s, "schedules", sid)
    assert row["next_due_utc"] == now[0] + 60
    assert row["missed_count"] == 1_000_000
    run, = s.status()[1]
    record = read(s, "executions", run["id"])
    assert record["request_key"] == f"{sid}:{now[0]}"
    assert record["occurrence_utc"] == now[0]
    now[0] += 60
    tick(s, owner)
    assert read(s, "schedules", sid)["last_disposition"] == "suppressed"
    assert len(s.status()[1]) == 1


def test_atomic_rollback(workspace):
    s, now = workspace
    owner = s.register(10)
    sid = s.create_schedule("health_check", "once", "Asia/Kolkata", at="2026-12-25T09:00")
    with open_connection(s.path) as conn:
        conn.execute("""CREATE TRIGGER refuse_step BEFORE UPDATE ON automation_schedules
                        BEGIN SELECT RAISE(ABORT, 'failed update'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        tick(s, owner)
    assert not s.status()[1]
    assert read(s, "schedules", sid)["next_due_utc"] == now[0]


@pytest.mark.parametrize("delay,expected", [(0, "enqueued"), (300, "enqueued"), (301, "missed")])
def test_one_time_grace_and_restart(workspace, delay, expected):
    s, now = workspace
    sid = s.create_schedule("health_check", "once", "Asia/Kolkata", at="2026-12-25T09:00")
    now[0] += delay
    owner = s.register(10)
    assert tick(s, owner) == 1
    s.heartbeat(owner, stop=True)
    reopened = ManualService(s.path, lambda: now[0])
    assert tick(reopened, reopened.register(11)) == 0
    row = read(s, "schedules", sid)
    assert row["last_disposition"] == expected
    assert not row["enabled"] and row["next_due_utc"] is None
    assert len(s.status()[1]) == int(delay <= 300)


def test_bound_and_order_across_batch(workspace):
    s, now = workspace
    owner = s.register(10)
    ids = sorted(s.create_schedule("health_check", "daily", "Asia/Kolkata", at="09:00")
                 for _ in range(BATCH_LIMIT + 2))
    assert tick(s, owner) == BATCH_LIMIT == 20
    assert read(s, "schedules", ids[0])["last_disposition"] == "enqueued"
    assert read(s, "schedules", ids[19])["last_disposition"] == "suppressed"
    assert read(s, "schedules", ids[20])["next_due_utc"] == now[0]
    assert tick(s, owner) == 2 and tick(s, owner) == 0
    assert len(s.status()[1]) == 1


def test_daily_sleep_and_backwards_jump(workspace):
    s, now = workspace
    owner = s.register(10)
    sid = s.create_schedule("health_check", "daily", "Asia/Kolkata", at="09:00")
    now[0] += 2 * 86400 + 180
    tick(s, owner)
    row = read(s, "schedules", sid)
    assert row["missed_count"] == 2
    assert row["next_due_utc"] == utc("2026-12-28T03:30")
    run, = s.status()[1]
    assert read(s, "executions", run["id"])["occurrence_utc"] == now[0] - 180
    s.heartbeat(owner)
    now[0] -= 600
    with pytest.raises(ClockFault):
        tick(s, owner)
    assert read(s, "schedules", sid)["next_due_utc"] == row["next_due_utc"]


def test_dst_gap_and_fold_daily_and_once(workspace):
    zone = "America/New_York"
    with pytest.raises(ValueError):
        resolve_once(datetime(2026, 3, 8, 2, 30), zone)
    ambiguous = datetime(2026, 11, 1, 1, 30)
    with pytest.raises(ValueError):
        resolve_once(ambiguous, zone)
    assert resolve_once(ambiguous, zone, 0) == utc("2026-11-01T05:30")
    assert resolve_once(ambiguous, zone, 1) == utc("2026-11-01T06:30")
    assert first_daily(utc("2026-03-08T00:00"), "02:30", zone) == utc("2026-03-09T06:30")
    s, now = workspace
    now[0] = utc("2026-11-01T05:30")
    owner = s.register(10)
    sid = s.create_schedule("health_check", "daily", zone, at="01:30")
    assert tick(s, owner) == 1
    now[0] += 3600
    assert tick(s, owner) == 0
    assert read(s, "schedules", sid)["next_due_utc"] == utc("2026-11-02T06:30")


def test_pause_resume_disable(workspace):
    s, now = workspace
    owner = s.register(10)
    sid = s.create_schedule("demo_consent", "interval", "UTC", seconds=60)
    s.control(sid, "pause")
    now[0] += 180
    assert tick(s, owner) == 0
    assert read(s, "schedules", sid)["next_due_utc"] == now[0] - 120
    s.control(sid, "resume")
    tick(s, owner)
    run, = s.status()[1]
    approval, digest = s.preview(run["id"])[1:3]
    s.decide(approval, digest, grant=True)
    s.control(sid, "disable")
    assert read(s, "approvals", approval)["state"] == "revoked"
    assert read(s, "executions", run["id"])["state"] == "cancelled"
    with pytest.raises(ValueError):
        s.control(sid, "resume")
    assert s.claim(owner) is None


@pytest.mark.parametrize("kind,options", [
    ("daily", {"at": "25:01"}), ("daily", {"at": "10:30", "seconds": 60}),
    ("once", {}), ("interval", {"seconds": 59}), ("interval", {"seconds": True}),
    ("cron", {}), ("daily", {"at": "10:00", "grace": 301}),
])
def test_invalid_rules(workspace, kind, options):
    s, _ = workspace
    with pytest.raises(ValueError):
        s.create_schedule("health_check", kind, "UTC", **options)
    assert not s.schedules()


def test_scheduled_consent_is_per_occurrence(workspace):
    s, now = workspace
    owner = s.register(10)
    s.create_schedule("demo_consent", "interval", "UTC", seconds=60)
    now[0] += 60
    tick(s, owner)
    run, = s.status()[1]
    assert run["state"] == "awaiting_approval" and s.claim(owner) is None
    _, grant, digest, _ = s.preview(run["id"])
    assert s.decide(grant, digest, grant=True)
    results = race(lambda: s.claim(owner), lambda: s.claim(owner))
    assert results.count(None) == 1
    s.finish(owner, next(filter(None, results)), "succeeded")
    now[0] += 60
    tick(s, owner)
    other = s.status()[1][0]
    assert other["id"] != run["id"] and other["state"] == "awaiting_approval"
    assert s.claim(owner) is None
    with pytest.raises(ValueError):
        s.decide(grant, digest, grant=True)
    _, new, preview, _ = s.preview(other["id"])
    with pytest.raises(ValueError):
        s.decide(new, digest, grant=True)
    assert s.decide(new, preview, grant=False)
    assert read(s, "executions", other["id"])["state"] == "denied"


@pytest.mark.skipif(os.name != "nt", reason="Windows worker lock")
def test_real_worker_with_fake_clock_no_external_actions(workspace, monkeypatch):
    s, now = workspace
    def blocked(*args, **kwargs):
        pytest.fail("unexpected network or process creation")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(subprocess, "Popen", blocked)
    s.create_schedule("health_check", "interval", "UTC", seconds=60)
    now[0] += 60
    worker.run(s, Event(), once=True)
    assert s.status()[1][0]["state"] == "succeeded"
    worker.run(s, Event(), once=True)
    assert len(s.status()[1]) == 1
    manual = s.submit("demo_failure", uid())
    worker.run(s, Event(), once=True)
    assert read(s, "executions", manual)["state"] == "failed"


def uid():
    return str(uuid4())

def test_wrong_owner_and_early_shutdown_do_not_advance(workspace):
    s, now = workspace
    sid = s.create_schedule("health_check", "once", "UTC", at="2026-12-25T03:30")
    owner = s.register(11)
    with pytest.raises(ValueError):
        tick(s, uid())
    s.advance(owner, lambda: True)
    assert read(s, "schedules", sid)["next_due_utc"] == now[0]
    assert not s.status()[1]


def test_expired_grant_then_first_claim_grace(workspace):
    s, now = workspace
    owner = s.register(12)
    s.create_schedule("demo_consent", "daily", "Asia/Kolkata", at="09:00", grace=10)
    tick(s, owner)
    run = s.status()[1][0]["id"]
    grant, digest = s.request_approval(run, lifetime=5)
    assert s.decide(grant, digest, grant=True)
    now[0] += 5
    assert s.claim(owner, stopping=lambda: False) is None
    assert read(s, "approvals", grant)["state"] == "expired"
    assert read(s, "executions", run)["state"] == "awaiting_approval"
    _, fresh, binding, _ = s.preview(run)
    assert s.decide(fresh, binding, grant=True)
    now[0] += 6
    assert s.claim(owner) is None
    assert read(s, "executions", run)["state"] == "expired"
    assert read(s, "approvals", fresh)["state"] == "expired"


def test_occurrence_tamper_invalidates_approval(workspace):
    s, now = workspace
    owner = s.register(13)
    sid = s.create_schedule("demo_consent", "daily", "Asia/Kolkata", at="09:00")
    tick(s, owner)
    run = s.status()[1][0]["id"]
    _, approval, digest, _ = s.preview(run)
    s.decide(approval, digest, grant=True)
    with open_connection(s.path) as db:
        db.execute("UPDATE automation_executions SET occurrence_utc=?, request_key=? WHERE id=?",
                   (now[0] - 1, f"{sid}:{now[0] - 1}", run))
    assert s.claim(owner) is None
    assert read(s, "executions", run)["state"] == "failed"
    assert read(s, "approvals", approval)["state"] == "revoked"


@pytest.mark.skipif(os.name != "nt", reason="Windows worker lock")
def test_missing_zone_pauses_without_fallback(workspace):
    s, now = workspace
    sid = s.create_schedule("health_check", "interval", "UTC", seconds=60)
    with open_connection(s.path) as db:
        db.execute("UPDATE automation_schedules SET zone='Invalid/Unavailable'")
    worker.run(s, Event(), once=True)
    row = read(s, "schedules", sid)
    assert not row["enabled"] and row["last_disposition"] == "invalid_zone"
    assert row["next_due_utc"] == now[0] + 60


@pytest.mark.skipif(os.name != "nt", reason="Windows worker lock")
def test_idle_and_backlog_waits(workspace):
    s, _ = workspace
    intervals = []

    class Probe(Event):
        def wait(self, timeout=None):
            intervals.append(timeout)
            self.set()
            return True

    worker.run(s, Probe())
    for _ in range(BATCH_LIMIT + 1):
        s.create_schedule("demo_consent", "daily", "Asia/Kolkata", at="09:00")
    worker.run(s, Probe())
    assert 0 < intervals[0] <= 5 and intervals[1] == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows worker lock")
def test_cli_preview_decide_once(workspace):
    from datetime import timezone
    s, _ = workspace

    def cli(*args, ok=True):
        p = subprocess.run([sys.executable, "-m", "career_os.worker", *args],
                           capture_output=True, text=True, timeout=10)
        assert (p.returncode == 0) == ok, p.stderr
        return p.stdout.strip()

    instant = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    sid = cli("schedule", "demo_consent", "once", "--at", instant, "--zone", "UTC")
    assert sid in cli("schedules")
    cli("run", "--once")
    run = s.status()[1][0]
    assert run["state"] == "awaiting_approval"
    line = cli("preview", run["id"]).splitlines()[-1]
    _, grant, digest = line.split()
    cli("approve", grant, "0" * 64, ok=False)
    assert cli("approve", grant, digest) == "GRANTED"
    cli("run", "--once")
    assert read(s, "executions", run["id"])["state"] == "succeeded"
    cli("approve", grant, digest, ok=False)
    assert "disabled" in cli("schedules")
    manual = cli("enqueue", "demo_consent", uid())
    _, grant, digest = cli("preview", manual).splitlines()[-1].split()
    cli("approve", grant, digest)
    assert cli("revoke", grant) == "REVOKED"
    cli("revoke", grant, ok=False)
    assert read(s, "executions", manual)["state"] == "cancelled"

def test_claim_rechecks_time_after_pre_dispatch_stop_check(workspace):
    s, now = workspace
    owner = s.register(40)
    run = s.submit("demo_consent", uid())
    grant, digest = s.request_approval(run, lifetime=2)
    s.decide(grant, digest, grant=True)
    calls = 0

    def delayed_check():
        nonlocal calls
        calls += 1
        if calls == 2:
            now[0] += 2
        return False

    assert s.claim(owner, stopping=delayed_check) is None
    assert read(s, "approvals", grant)["state"] == "expired"
    assert read(s, "executions", run)["state"] == "awaiting_approval"


@pytest.mark.parametrize("outcome", ["transient", "crash", "uncertain"])
def test_disable_blocks_retry_but_preserves_review(workspace, outcome):
    s, now = workspace
    owner = s.register(41)
    sid = s.create_schedule("health_check", "interval", "UTC", seconds=60)
    now[0] += 60
    tick(s, owner)
    run = s.status()[1][0]["id"]
    attempt = s.claim(owner)
    s.control(sid, "disable")
    if outcome == "crash":
        if os.name != "nt":
            pytest.skip("Windows exclusive ownership")
        worker.run(s, Event(), once=True)
    else:
        s.finish(owner, attempt, outcome)
    expected = "needs_review" if outcome == "uncertain" else "cancelled"
    assert read(s, "executions", run)["state"] == expected
    assert read(s, "schedules", sid)["next_due_utc"] is None


@pytest.mark.parametrize("granted", [False, True])
def test_explicit_withdrawal_closes_only_live_approval(workspace, granted):
    s, _ = workspace
    owner = s.register(55)
    run = s.submit("demo_consent", uid())
    _, grant, digest, _ = s.preview(run)
    if granted:
        s.decide(grant, digest, grant=True)
    assert s.revoke(grant)
    assert read(s, "approvals", grant)["state"] == "revoked"
    assert read(s, "executions", run)["state"] == "cancelled"
    assert s.claim(owner) is None
    with pytest.raises(ValueError):
        s.revoke(grant)
    with pytest.raises(ValueError):
        s.decide(grant, digest, grant=True)


def test_revoke_claim_race_has_one_winner(workspace):
    s, _ = workspace
    owner = s.register(56)
    run = s.submit("demo_consent", uid())
    _, grant, digest, _ = s.preview(run)
    s.decide(grant, digest, grant=True)

    def withdraw():
        try:
            return s.revoke(grant)
        except ValueError:
            return False

    revoked, attempt = race(withdraw, lambda: s.claim(owner))
    assert revoked != bool(attempt)
    if attempt:
        s.finish(owner, attempt, "succeeded")
    assert read(s, "approvals", grant)["state"] == ("revoked" if revoked else "consumed")
    assert read(s, "executions", run)["state"] == ("cancelled" if revoked else "succeeded")


def test_expired_grant_cannot_revoke_replacement(workspace):
    s, now = workspace
    run = s.submit("demo_consent", uid())
    old, digest = s.request_approval(run, lifetime=1)
    s.decide(old, digest, grant=True)
    now[0] += 1
    assert not s.revoke(old)
    assert read(s, "executions", run)["state"] == "awaiting_approval"
    new, _ = s.request_approval(run)
    with pytest.raises(ValueError):
        s.revoke(old)
    assert read(s, "approvals", new)["state"] == "pending"


@pytest.mark.parametrize("lifetime,delays", [(5, ()), (15, (5,)), (90, (5, 10))])
def test_exact_retry_backoff_and_deadline(workspace, lifetime, delays):
    s, now = workspace
    owner = s.register(57)
    run = s.submit("health_check", uid(), lifetime=lifetime)
    for delay in delays:
        s.finish(owner, s.claim(owner), "transient")
        assert read(s, "executions", run)["available_utc"] == now[0] + delay
        now[0] += delay - 1
        assert s.claim(owner) is None
        now[0] += 1
    s.finish(owner, s.claim(owner), "transient")
    assert read(s, "executions", run)["state"] == "failed"
    assert s.claim(owner) is None


def test_late_interval_never_drifts(workspace):
    s, now = workspace
    origin = now[0]
    owner = s.register(58)
    sid = s.create_schedule("health_check", "interval", "UTC", seconds=60)
    for offset in (69, 141, 188, 311):
        now[0] = origin + offset
        assert tick(s, owner) == 1
        assert read(s, "schedules", sid)["next_due_utc"] == origin + (offset // 60 + 1) * 60
        s.finish(owner, s.claim(owner), "succeeded")


def test_scope_checked_again_after_claim(workspace, monkeypatch):
    s, _ = workspace
    owner = s.register(59)
    run = s.submit("demo_consent", uid())
    _, grant, digest, _ = s.preview(run)
    s.decide(grant, digest, grant=True)
    attempt = s.claim(owner)
    with open_connection(s.path) as db:
        db.execute("UPDATE automation_executions SET input_ref=? WHERE id=?", (uid(), run))
    monkeypatch.setattr(worker, "HANDLERS", {"demo_consent": type(
        "Forbidden", (), {"run": lambda *args: pytest.fail("handler reached")}
    )()})
    worker.execute(s, owner, attempt, Event())
    assert read(s, "executions", run)["state"] == "failed"
    assert read(s, "approvals", grant)["state"] == "consumed"
