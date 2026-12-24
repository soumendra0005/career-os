"""Real Windows child processes, each confined to a fresh pytest root."""

from contextlib import contextmanager
import os
import sqlite3
import subprocess
import sys
from threading import Event
import time
from uuid import uuid4

import pytest

from career_os import worker
from career_os.handlers import Handler, LOCAL

from career_os.automation import Automation, Policy
from career_os.config import load_config
from career_os.db import initialize_database, open_connection
from career_os.db.automation import Repository
from career_os.worker_service import ManualService, health

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows process lock")


def uid():
    return str(uuid4())


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    path = load_config().db_path
    assert path.is_relative_to(tmp_path.resolve())
    initialize_database(path)
    return ManualService(path)


def cli(*args, ok=True):
    result = subprocess.run([sys.executable, "-m", "career_os.worker", *args],
                            capture_output=True, text=True, timeout=16)
    assert (result.returncode == 0) == ok, result.stderr
    return result.stdout.strip()


def get(service, table, key):
    with open_connection(service.path, read_only=True) as conn:
        return Repository(conn).get(table, key)


def state(service, key):
    return get(service, "executions", key)["state"]


def wait_until(test, seconds=7):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.08)
    pytest.fail("Worker condition timed out")


# Target the actual Python child, not the Windows venv launcher. EOF is a
# watchdog if the test parent exits. Abrupt exit skips all Python cleanup.
_CHILD = """
import os, sys, signal, threading, time
from career_os.worker import main
assert 'streamlit' not in sys.modules
def control():
    cmd = os.read(0, 1)
    if cmd == b'i':
        signal.raise_signal(signal.SIGINT)
        time.sleep(9)
    os._exit(73)
threading.Thread(target=control, daemon=True).start()
raise SystemExit(main())
"""


@contextmanager
def foreground(service):
    previous = service.status()[0]
    prior_pid = previous["pid"] if previous else None
    with subprocess.Popen([sys.executable, "-c", _CHILD, "run"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            wait_until(lambda: proc.poll() is not None or (
                (worker := service.status()[0]) and worker["state"] in ("idle", "busy")
                and worker["pid"] != prior_pid
            ))
            assert proc.poll() is None, proc.stderr.read()
            yield proc
        finally:
            if proc.poll() is None:
                proc.stdin.close()
            proc.wait(timeout=11)
            assert proc.poll() is not None


def interrupt(proc, abrupt=False):
    proc.stdin.write(b"x" if abrupt else b"i")
    proc.stdin.flush()
    assert proc.wait(timeout=10) == (73 if abrupt else 0)


def test_foreground_exclusion_and_normal_release(service):
    assert "never_started" in cli("status")
    with foreground(service) as proc:
        worker = service.status()[0]
        assert health(worker, worker["heartbeat_utc"] + 45) == "healthy"
        assert health(worker, worker["heartbeat_utc"] + 46) == "stale"
        assert health(worker, worker["heartbeat_utc"] - 1) == "clock_anomaly"
        cli("run", "--once", ok=False)
        assert service.status()[0]["owner"] == worker["owner"]
        interrupt(proc)
    assert "stopped" in cli("status")
    cli("run", "--once")
    assert service.status()[0]["owner"] != worker["owner"]


def test_heartbeat_cancel_and_no_overlap(service):
    run = service.submit("demo_wait", uid())
    with foreground(service) as proc:
        wait_until(lambda: state(service, run) == "running")
        first = service.status()[0]
        second = service.submit("health_check", uid())
        wait_until(lambda: service.status()[0]["heartbeat_utc"] > first["heartbeat_utc"], 17)
        assert state(service, run) == "running" and state(service, second) == "queued"
        cli("cancel", run)
        wait_until(lambda: state(service, run) == "cancelled")
        wait_until(lambda: state(service, second) == "succeeded")
        interrupt(proc)


def test_shutdown_abandons_no_running_attempt(service):
    run = service.submit("demo_wait", uid())
    with foreground(service) as proc:
        wait_until(lambda: state(service, run) == "running")
        untouched = service.submit("health_check", uid())
        interrupt(proc)
    assert state(service, run) == "cancelled"
    assert state(service, untouched) == "queued"
    assert not active(service)


def active(service):
    with open_connection(service.path, read_only=True) as conn:
        return Repository(conn).active_attempt()


def test_forced_exit_and_recovery(service):
    run = service.submit("demo_wait", uid())
    with foreground(service) as proc:
        wait_until(lambda: active(service))
        attempt = active(service)
        interrupt(proc, abrupt=True)
    assert state(service, run) == "running"
    cli("run", "--once")
    assert state(service, run) == "retry_wait"
    assert get(service, "attempts", attempt["id"])["state"] == "interrupted"
    assert not active(service)
    assert service.status()[0]["owner"] != attempt["owner"]


def test_exit_after_commit_does_not_replay(service):
    request = uid()
    run = service.submit("health_check", request)
    with foreground(service) as proc:
        wait_until(lambda: state(service, run) == "succeeded")
        interrupt(proc, abrupt=True)
    cli("run", "--once")
    assert service.submit("health_check", request) == run
    with open_connection(service.path, read_only=True) as conn:
        assert Repository(conn).attempts(run) == 1


def test_cli_contracts_and_failure(service):
    request = uid()
    run = cli("enqueue", "health_check", request)
    assert cli("enqueue", "health_check", request) == run
    cli("enqueue", "not_registered", uid(), ok=False)
    cli("enqueue", "health_check", uid(), ok=False)
    cli("run", "--once")
    assert state(service, run) == "succeeded"
    failed = service.submit("demo_failure", uid())
    cli("run", "--once")
    assert state(service, failed) == "failed"
    assert get(service, "executions", failed)["result_code"] == "INTERNAL_ERROR"
    with open_connection(service.path, read_only=True) as conn:
        assert "Demonstration failure" not in "\n".join(conn.iterdump())


def test_consent_and_deadline(service):
    run = service.submit("demo_consent", uid())
    cli("run", "--once")
    assert state(service, run) == "awaiting_approval"
    grant, digest = service.request_approval(run)
    assert service.decide(grant, digest, grant=True)
    cli("run", "--once")
    assert get(service, "approvals", grant)["state"] == "consumed"
    assert state(service, run) == "succeeded"
    short = service.workflow("demo_wait", timeout_s=1)
    timed = service.enqueue(short, uid())
    cli("run", "--once")
    assert state(service, timed) == "timed_out"


def test_unknown_and_invalid_input_rejected_and_valid_schedule_claimed(service):
    other = Automation(service.path, {"elsewhere": Policy(False), "demo_wait": Policy(False, replay_safe=True)})
    unknown = other.enqueue(other.workflow("elsewhere"), uid())
    invalid = other.enqueue(other.workflow("demo_wait"), uid(), input_ref=uid())
    when = int(time.time())
    slot = service.schedule(service.workflow("health_check"), "once", "UTC", when)
    scheduled = service.record_slot(slot, when, when, None)
    cli("run", "--once")
    cli("run", "--once")
    cli("run", "--once")
    assert state(service, scheduled) == "succeeded"
    assert state(service, unknown) == state(service, invalid) == "failed"


@pytest.mark.parametrize("case,target", [
    ("unknown", "needs_review"), ("exhausted", "failed"), ("cancelled", "cancelled"),
    ("expired", "timed_out"), ("safe", "retry_wait"),
])
def test_abandoned_attempt(service, case, target):
    handler = "external_unknown" if case == "unknown" else "health_check"
    old = Automation(service.path, {handler: Policy(False, replay_safe=True)}, lambda: 100)
    flow = old.workflow(handler, max_attempts=1 if case == "exhausted" else 3)
    run = old.enqueue(flow, uid(), lifetime=10 if case == "expired" else 9_000_000_000)
    attempt = old.claim(old.register(42))
    if case == "cancelled":
        old.cancel(run)
    cli("run", "--once")
    assert state(service, run) == target
    assert get(service, "attempts", attempt)["state"] == "interrupted"
    assert not active(service)


def test_clock_fault_invalidates_grant(service):
    run = service.submit("demo_consent", uid())
    grant, digest = service.request_approval(run)
    service.decide(grant, digest, grant=True)
    ManualService(service.path, lambda: time.time() + 120).register(22)
    cli("run", "--once", ok=False)
    assert state(service, run) == "awaiting_approval"
    assert get(service, "approvals", grant)["state"] == "expired"
    assert service.status()[0]["state"] == "faulted"


def test_missing_schema_and_busy_writer(service, tmp_path, monkeypatch):
    with open_connection(service.path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cli("run", "--once", ok=False)
        conn.rollback()
    assert service.status()[0] is None
    root = tmp_path / "absent"
    monkeypatch.setenv("CAREER_OS_ROOT", str(root))
    cli("run", "--once", ok=False)
    assert not root.exists()

def test_unapproved_deadline_expires_without_handler(service):
    old = ManualService(service.path, lambda: 100)
    run = old.submit("demo_consent", uid(), lifetime=10)
    approval, _ = old.request_approval(run)
    cli("run", "--once")
    assert state(service, run) == "expired"
    assert get(service, "approvals", approval)["state"] == "expired"
    with open_connection(service.path, read_only=True) as conn:
        assert Repository(conn).attempts(run) == 0


def test_failed_startup_rolls_back_recovery(service):
    run = service.submit("demo_wait", uid())
    owner = service.register(10)
    attempt = service.claim(owner)
    with open_connection(service.path) as conn:
        conn.execute("""CREATE TRIGGER reject_owner BEFORE UPDATE OF owner
                        ON automation_worker_status BEGIN SELECT RAISE(ABORT,'refused'); END""")
    cli("run", "--once", ok=False)
    assert active(service)["id"] == attempt
    assert state(service, run) == "running"
    assert service.status()[0]["owner"] == owner
    with open_connection(service.path) as conn:
        conn.execute("DROP TRIGGER reject_owner")
    cli("run", "--once")
    assert state(service, run) == "retry_wait"


def test_stale_heartbeat_does_not_steal_lock(service):
    with foreground(service) as proc:
        owner = service.status()[0]["owner"]
        with open_connection(service.path) as conn:
            conn.execute("UPDATE automation_worker_status SET heartbeat_utc=heartbeat_utc-60")
        assert "stale" in cli("status")
        cli("run", "--once", ok=False)
        assert service.status()[0]["owner"] == owner
        interrupt(proc)

@pytest.mark.parametrize("failure", [OSError, sqlite3.OperationalError])
def test_handler_io_failure_closes_attempt(service, monkeypatch, failure):
    def fail(_checkpoint):
        raise failure("private sentinel")

    monkeypatch.setattr(worker, "HANDLERS", {"health_check": Handler(LOCAL, fail)})
    run = service.submit("health_check", uid())
    worker.run(service, Event(), once=True)
    assert state(service, run) == "failed"
    assert not active(service)
    assert service.status()[0]["state"] == "stopped"
    with open_connection(service.path, read_only=True) as conn:
        assert "private sentinel" not in "\n".join(conn.iterdump())


def test_shutdown_in_claim_does_not_consume_grant(service, monkeypatch):
    run = service.submit("demo_consent", uid())
    grant, digest = service.request_approval(run)
    service.decide(grant, digest, grant=True)
    stop = Event()
    insert = Repository.insert

    def stop_after_insert(db, name, **fields):
        insert(db, name, **fields)
        if name == "attempts":
            stop.set()

    monkeypatch.setattr(Repository, "insert", stop_after_insert)
    worker.run(service, stop, once=True)
    assert state(service, run) == "queued"
    assert get(service, "approvals", grant)["state"] == "granted"
    assert not active(service)


def test_clock_reversal_during_finish(service, monkeypatch):
    pending = service.submit("demo_consent", uid())
    approval, _ = service.request_approval(pending)
    run = service.submit("health_check", uid())
    finish = service.finish

    def reverse(*args):
        service._clock = lambda: time.time() - 120
        finish(*args)

    monkeypatch.setattr(service, "finish", reverse)
    with pytest.raises(worker.ClockFault):
        worker.run(service, Event(), once=True)
    assert state(service, run) != "succeeded"
    assert get(service, "approvals", approval)["state"] == "expired"
    assert service.status()[0]["state"] == "faulted"
    cli("run", "--once")
    assert not active(service)


def test_equivalent_windows_roots_contend(service, tmp_path, monkeypatch):
    with foreground(service) as proc:
        owner = service.status()[0]["owner"]
        for alias in (str(tmp_path).swapcase(), tmp_path.as_posix() + "/./",
                      str(tmp_path / "local" / "..")):
            monkeypatch.setenv("CAREER_OS_ROOT", alias)
            assert load_config().db_path.samefile(service.path)
            result = subprocess.run([sys.executable, "-m", "career_os.worker", "run", "--once"],
                                    text=True, capture_output=True, timeout=8)
            assert result.returncode == 2 and result.stderr.strip() == "WORKER_LOCK_BUSY"
            assert service.status()[0]["owner"] == owner
        interrupt(proc)
    cli("run", "--once")


def test_heartbeat_write_failure_stops_dispatch(service, monkeypatch):
    run = service.submit("demo_wait", uid())
    monkeypatch.setattr(worker, "HEARTBEAT", 0.01)
    with open_connection(service.path) as conn:
        conn.execute("""CREATE TRIGGER block_pulse BEFORE UPDATE OF heartbeat_utc
                        ON automation_worker_status WHEN OLD.state='busy' AND NEW.state='busy'
                        BEGIN SELECT RAISE(ABORT, 'pulse failure'); END""")
    with pytest.raises(sqlite3.Error):
        worker.run(service, Event(), once=True)
    assert service.status()[0]["state"] == "faulted"
    assert state(service, run) != "succeeded"
    cli("run", "--once")
    assert not active(service)


def test_crashed_protected_attempt_requires_new_grant(service):
    run = service.submit("demo_consent", uid())
    prior, digest = service.request_approval(run)
    service.decide(prior, digest, grant=True)
    owner = service.register(123)
    first = service.claim(owner, manual=True)
    assert first and get(service, "approvals", prior)["state"] == "consumed"
    cli("run", "--once")
    assert state(service, run) == "retry_wait"
    assert get(service, "attempts", first)["state"] == "interrupted"
    due = get(service, "executions", run)["available_utc"]
    wait_until(lambda: time.time() >= due)
    cli("run", "--once")
    assert state(service, run) == "awaiting_approval"
    with pytest.raises(ValueError):
        service.decide(prior, digest, grant=True)
    second, preview = service.request_approval(run)
    service.decide(second, preview, grant=True)
    cli("run", "--once")
    assert state(service, run) == "succeeded"
    assert get(service, "approvals", second)["state"] == "consumed"


def test_db_alias_by_hard_link_is_refused(service, tmp_path, monkeypatch):
    root = tmp_path / "alias"
    alias = load_config(project_root=root).db_path
    alias.parent.mkdir(parents=True)
    alias.hardlink_to(service.path)
    monkeypatch.setenv("CAREER_OS_ROOT", str(root))
    cli("run", "--once", ok=False)
    assert service.status()[0] is None
    assert not alias.with_suffix(".db.worker.lock").exists()
