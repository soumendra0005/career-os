"""Foreground, single-owner manual worker. No imports from Streamlit."""

import argparse
from contextlib import contextmanager, suppress
import ctypes
import os
from pathlib import Path
import signal
import sqlite3
import sys
from threading import Event
import time
from typing import Iterator

from career_os.automation import ClaimStopped, ClockFault
from career_os.config import load_config
from career_os.db import UnsupportedSchemaVersionError
from career_os.handlers import HANDLERS
from career_os.worker_service import HEARTBEAT, ManualService, health


class CheckpointFailure(sqlite3.DatabaseError):
    """A worker storage failure must stop dispatch, unlike a handler exception."""


class LockBusy(Exception):
    """The workspace byte lock could not be acquired."""


class Interrupted(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, "Invalid worker command. See --help.\n")


def workspace() -> Path:
    config = load_config()
    path = config.db_path
    if (os.name != "nt" or path.drive.startswith("//") or path.drive.startswith("\\\\")
            or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3):
        raise ValueError("A local Windows drive is required.")
    if (path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_nlink != 1):
        raise ValueError("Expected an existing local database.")
    return path.resolve(strict=True)


@contextmanager
def ownership(service: ManualService) -> Iterator[str]:
    import msvcrt

    path = workspace()
    if service.path.resolve(strict=True) != path:
        raise ValueError("Unexpected workspace.")
    lock = path.with_suffix(".db.worker.lock")
    if lock.resolve() != lock:
        raise ValueError("Unsafe lock path.")
    with lock.open("a+b", buffering=0) as handle:
        os.set_inheritable(handle.fileno(), False)
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError as exc:
            raise LockBusy from exc
        # Closing the handle also releases this byte after exceptions or termination.
        owner = service._recover_locked()
        if not owner:
            raise ClockFault
        yield owner


def execute(service: ManualService, owner: str, attempt: str, stop: Event) -> None:
    started = time.monotonic()
    next_beat = started + HEARTBEAT
    wall = int(time.time())
    end = float("inf")

    def wait_checked(seconds: float) -> None:
        nonlocal next_beat, wall, end
        until = time.monotonic() + seconds
        while True:
            _, deadline, heartbeat, cancelled = service.inspect_attempt(owner, attempt)
            now = int(time.time())
            mono = time.monotonic()
            if now < max(heartbeat, wall):
                raise ClockFault
            wall = now
            end = min(end, mono + deadline - now)
            if now >= deadline or mono >= end:
                raise Interrupted("timed_out")
            if cancelled or stop.is_set():
                raise Interrupted("cancelled")
            if mono >= next_beat:
                service.heartbeat(owner)
                next_beat = mono + HEARTBEAT
            if mono >= until:
                return
            stop.wait(min(1.0, until - mono, end - mono, next_beat - mono))

    def checkpoint(seconds: float) -> None:
        try:
            wait_checked(seconds)
        except (OSError, sqlite3.Error) as exc:
            raise CheckpointFailure from exc

    try:
        name, _, _, _ = service.inspect_attempt(owner, attempt)
        checkpoint(0)
        try:
            HANDLERS[name].run(checkpoint)
        except (Interrupted, ClockFault, CheckpointFailure):
            raise
        except Exception:
            # Even a handler's own I/O exception is a closed local failure.
            outcome = "failed"
        else:
            checkpoint(0)
            outcome = "succeeded"
    except Interrupted as exc:
        outcome = exc.args[0]
    except ClockFault:
        raise
    except ValueError:
        outcome = "failed"
    service.finish(owner, attempt, outcome)


def run(service: ManualService, stop: Event, *, once: bool = False) -> None:
    with ownership(service) as owner:
        print("WORKER_READY", flush=True)
        next_beat = time.monotonic() + HEARTBEAT
        wall = int(time.time())
        delay = 1
        try:
            while not stop.is_set():
                now = int(time.time())
                if now < wall:
                    raise ClockFault
                wall = now
                try:
                    if time.monotonic() >= next_beat:
                        service.heartbeat(owner)
                        next_beat = time.monotonic() + HEARTBEAT
                    attempt = service.claim(owner, manual=True, stopping=stop.is_set)
                except ClaimStopped:
                    break
                except sqlite3.OperationalError as exc:
                    if once or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                        raise
                    print("DB_BUSY", file=sys.stderr, flush=True)
                    stop.wait(delay)
                    delay = min(delay * 2, 30)
                    continue
                delay = 1
                if attempt:
                    execute(service, owner, attempt, stop)
                    next_beat = time.monotonic() + HEARTBEAT
                if once:
                    break
                if not attempt:
                    stop.wait(max(0, min(5, next_beat - time.monotonic())))
            service.heartbeat(owner, stop=True)
        except (ClockFault, OSError, sqlite3.Error) as exc:
            # If writes are unavailable the next exclusive owner reconciles the ledger.
            with suppress(OSError, sqlite3.Error, ValueError, UnsupportedSchemaVersionError):
                service.fault(owner, clock=isinstance(exc, ClockFault))
            raise


def main() -> int:
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run").add_argument("--once", action="store_true")
    submit = commands.add_parser("enqueue")
    submit.add_argument("handler", choices=tuple(HANDLERS))
    submit.add_argument("request_id", help="Reuse this UUID when repeating a submission")
    commands.add_parser("cancel").add_argument("execution_id")
    commands.add_parser("status")
    args = parser.parse_args()
    try:
        service = ManualService(workspace())
        if args.command == "run":
            stop = Event()
            for sig in (signal.SIGINT, signal.SIGBREAK, signal.SIGTERM):
                signal.signal(sig, lambda *_: stop.set())
            run(service, stop, once=args.once)
        elif args.command == "enqueue":
            print(service.submit(args.handler, args.request_id))
        elif args.command == "cancel":
            service.cancel(args.execution_id)
        else:
            worker, history = service.status()
            print("health", health(worker, int(time.time())), "state",
                  worker["state"] if worker else "none")
            if worker:
                print("heartbeat_utc", worker["heartbeat_utc"])
            for row in history:
                print(row["id"], row["state"])
    except LockBusy:
        print("WORKER_LOCK_BUSY", file=sys.stderr)
        return 2
    except ClockFault:
        print("CLOCK_ANOMALY", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, UnsupportedSchemaVersionError, ValueError):
        print("WORKER_REFUSED: check workspace, lock, schema and request.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
