"""Automation queries. The service owns each write transaction."""

from contextlib import contextmanager
from pathlib import Path
import random
import sqlite3
import time
from typing import Iterator

from career_os.db.automation_schema import ACTIVE, TABLES
from career_os.db.connection import open_connection, transaction
from career_os.db.migrations import require_current_schema


@contextmanager
def write(path: Path) -> Iterator["Repository"]:
    with open_connection(path, existing=True, enable_wal=False) as conn:
        for retry in (False, True):
            entered = False
            try:
                with transaction(conn, immediate=True):
                    entered = True
                    require_current_schema(conn)
                    yield Repository(conn)
                return
            except sqlite3.OperationalError as exc:
                if entered or retry or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                time.sleep(random.uniform(0.01, 0.05))


class Repository:
    """Only internal column identifiers. Values always use SQLite bindings."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def _table(self, name: str, fields: dict) -> str:
        table = "automation_" + name
        if table not in TABLES:
            raise ValueError("Unknown automation table.")
        if fields and not fields.keys() <= {
            row[0] for row in self.conn.execute("SELECT name FROM pragma_table_info(?)", (table,))
        }:
            raise ValueError("Unknown automation field.")
        return table

    def insert(self, name: str, **fields: object) -> None:
        table = self._table(name, fields)
        marks = ",".join("?" for _ in fields)
        self.conn.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({marks})",
                          tuple(fields.values()))

    def update(self, name: str, row: sqlite3.Row, **fields: object) -> None:
        table = self._table(name, fields)
        changes = ",".join(f"{key}=?" for key in fields)
        guard = "id=?"
        values = [*fields.values(), row["id"]]
        for key in ("state", "owner", "next_due_utc", "enabled"):
            if key in row.keys():
                guard += f" AND {key} IS ?"
                values.append(row[key])
        if self.conn.execute(f"UPDATE {table} SET {changes} WHERE {guard}", values).rowcount != 1:
            raise ValueError("Stale automation record.")

    def get(self, name: str, key: str | int) -> sqlite3.Row:
        table = self._table(name, {})
        row = self.conn.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
        if row is None:
            raise ValueError("Unknown automation record.")
        return row

    def worker(self) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM automation_worker_status WHERE id=1").fetchone()

    def history(self, limit: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT id, workflow_id, created_utc, state, finished_utc, result_code
               FROM automation_executions ORDER BY created_utc DESC,id DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def request(self, key: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM automation_executions WHERE request_key=?", (key,)
        ).fetchone()

    def outstanding(self, handler: str) -> bool:
        return self.conn.execute(
            f"""SELECT 1 FROM automation_executions e JOIN automation_workflows w
                ON w.id=e.workflow_id WHERE w.handler_key=? AND e.state IN {ACTIVE} LIMIT 1""",
            (handler,),
        ).fetchone() is not None

    def ready(self, now: int, *, manual: bool = False) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM automation_executions WHERE state IN ('queued','retry_wait')
               AND available_utc<=? AND (?=0 OR schedule_id IS NULL)
               ORDER BY available_utc,id LIMIT 1""", (now, manual)
        ).fetchone()

    def revision(self, handler: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM automation_workflows WHERE handler_key=? AND revision=1", (handler,)
        ).fetchone()

    def due_schedules(self, now: int, limit: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT * FROM automation_schedules WHERE enabled=1 AND next_due_utc<=?
               ORDER BY next_due_utc,id LIMIT ?""", (now, limit)
        ).fetchall()

    def schedules(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT s.*, w.handler_key FROM automation_schedules s
               JOIN automation_workflows w ON w.id=s.workflow_id
               ORDER BY s.enabled DESC,s.next_due_utc,s.id"""
        ).fetchall()

    def open_slot(self, schedule: str) -> sqlite3.Row | None:
        return self.conn.execute(
            f"SELECT * FROM automation_executions WHERE schedule_id=? AND state IN {ACTIVE}",
            (schedule,),
        ).fetchone()

    def zones(self) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT zone FROM automation_schedules WHERE enabled=1"
        )]

    def pause_zone(self, zone: str) -> None:
        self.conn.execute(
            """UPDATE automation_schedules SET enabled=0,last_disposition='invalid_zone'
               WHERE enabled=1 AND zone=?""", (zone,)
        )

    def next_wake(self) -> int | None:
        return self.conn.execute(
            """SELECT MIN(due) FROM (
               SELECT MIN(next_due_utc) AS due FROM automation_schedules WHERE enabled=1
               UNION ALL SELECT MIN(available_utc) FROM automation_executions
                 WHERE state IN ('queued','retry_wait')
               UNION ALL SELECT MIN(deadline_utc) FROM automation_executions
                 WHERE state='awaiting_approval'
               UNION ALL SELECT MIN(expires_utc) FROM automation_approvals
                 WHERE state IN ('pending','granted'))"""
        ).fetchone()[0]

    def expired_waits(self, now: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT e.* FROM automation_executions e
               LEFT JOIN automation_approvals a ON a.execution_id=e.id AND a.state IN ('pending','granted')
               WHERE e.state IN ('queued','awaiting_approval','retry_wait')
               AND (e.deadline_utc<=? OR a.expires_utc<=?) ORDER BY e.deadline_utc,e.id LIMIT 20""",
            (now, now)
        ).fetchall()

    def active_attempt(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM automation_attempts WHERE state='running'"
        ).fetchone()

    def running_ids(self) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM automation_executions WHERE state='running'"
        )]

    def check_integrity(self) -> None:
        if (self.conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or self.conn.execute("PRAGMA foreign_key_check").fetchone()):
            raise sqlite3.DatabaseError("Database integrity failure.")

    def consumed(self, execution: str, ordinal: int) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM automation_approvals WHERE execution_id=? AND state='consumed'
               ORDER BY consumed_utc, rowid LIMIT 1 OFFSET ?""", (execution, ordinal - 1)
        ).fetchone()

    def approval(self, execution: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM automation_approvals WHERE execution_id=?
               AND state IN ('pending','granted')""", (execution,)
        ).fetchone()

    def live_approvals(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM automation_approvals WHERE state IN ('pending','granted')"
        ).fetchall()

    def attempts(self, execution: str) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM automation_attempts WHERE execution_id=?", (execution,)
        ).fetchone()[0]

    def running(self) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM automation_attempts WHERE state='running'"
        ).fetchone() is not None
