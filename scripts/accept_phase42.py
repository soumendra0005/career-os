"""Disposable Phase 4.2 acceptance. No existing workspace or database arguments."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from career_os.config import load_config
from career_os.db import get_schema_version, open_connection, transaction
from career_os.db.migrations import MIGRATIONS, _ensure_migrations_table, require_current_schema

APP = Path(__file__).resolve().parents[1] / "src" / "career_os" / "app.py"


def verify(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def seed(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=False)
    with open_connection(path) as db, transaction(db):
        _ensure_migrations_table(db)
        for sql in MIGRATIONS[0].statements:
            db.execute(sql)
        db.execute("INSERT INTO schema_migrations VALUES(1,'fixture',datetime('now'))")
        db.execute("INSERT INTO app_settings VALUES('theme','example',datetime('now'))")
        db.execute("INSERT INTO goals(id,title,created_at,updated_at) "
                   "VALUES(7,'Sample goal',datetime('now'),datetime('now'))")
        db.execute("INSERT INTO tasks(goal_id,title,created_at,updated_at) "
                   "VALUES(7,'Sample task',datetime('now'),datetime('now'))")


def inspect(path: Path, expected: int) -> list:
    with open_connection(path, read_only=True) as db:
        verify(get_schema_version(db) == expected, "Wrong migration version")
        verify(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Integrity failure")
        verify(not db.execute("PRAGMA foreign_key_check").fetchall(), "Broken relationship")
        if expected == 2:
            require_current_schema(db)
        else:
            verify(not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'automation_%'").fetchone(),
                   "Unexpected automation objects in v1")
        return [db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
                for name in ("goals", "tasks", "app_settings", "sqlite_sequence")]


# Each AppTest exits before the next step. No Streamlit runtime spans migration.
UI_CHECK = """
from pathlib import Path
import sys
from streamlit.testing.v1 import AppTest
from career_os.config import load_config

if load_config().db_path.resolve() != Path(sys.argv[2]):
    raise RuntimeError('Wrong workspace')
app = AppTest.from_file(sys.argv[1], default_timeout=10).run()
if app.exception:
    raise RuntimeError('Overview failed')
if sys.argv[3] == '1':
    if app.metric or not any('career_os.db.migrate --offline' in e.value for e in app.error):
        raise RuntimeError('Expected actionable migration refusal')
    print('PASS: Streamlit refused v1:', app.error[0].value)
else:
    metrics = {m.label: m.value for m in app.metric}
    if app.error or metrics.get('Active Goals') != '1' or metrics.get('Pending Tasks') != '1':
        raise RuntimeError('Migrated overview failed')
    health = AppTest.from_string(
        'from career_os.app import page_system_health; page_system_health()', default_timeout=10
    ).run()
    metrics = {m.label: m.value for m in health.metric}
    expected = {'Schema':'v2', 'Connectivity':'Connected', 'Initialization':'Initialized'}
    if health.exception or health.error or any(metrics.get(k) != v for k, v in expected.items()):
        raise RuntimeError('System Health failed')
    print('PASS: Streamlit overview and System Health', expected)
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Open loopback server after checks")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="career-os-phase42-") as temp:
        root = Path(temp).resolve()
        os.environ["CAREER_OS_ROOT"] = str(root)
        config = load_config()
        path = root / "local" / "data" / "career_os.db"
        verify(config.db_path.resolve() == path and not path.exists(), "Isolation failed")
        verify(config.backups_dir.resolve() == root / "local" / "backups", "Backup isolation failed")
        print("Disposable root:", root, flush=True)
        seed(path)
        before = inspect(path, 1)
        ui = [sys.executable, "-c", UI_CHECK, str(APP), str(path)]
        subprocess.run([*ui, "1"], check=True, timeout=30)
        verify(inspect(path, 1) == before, "Startup modified v1")
        verify(load_config().db_path.resolve() == path, "Wrong migration target")
        subprocess.run([sys.executable, "-m", "career_os.db.migrate", "--offline"],
                       check=True, timeout=30)
        backup, = config.backups_dir.glob("pre-v2-*.db")
        verify(inspect(backup, 1) == before == inspect(path, 2), "Snapshot or data mismatch")
        print("PASS: v1 backup and v2 preserve all sample rows and relationships", flush=True)
        subprocess.run([*ui, "2"], check=True, timeout=30)
        if args.live:
            verify(load_config().db_path.resolve() == path, "Wrong live workspace")
            try:
                subprocess.run([sys.executable, "-m", "streamlit", "run", str(APP),
                                "--server.address=127.0.0.1", "--server.port=18542",
                                "--server.headless=true", "--browser.gatherUsageStats=false"],
                               check=True)
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
