"""Offline upgrade tests using only pytest-owned paths."""

import sqlite3
import sys

import pytest

from career_os import app
from career_os.config import load_config
from career_os.db import (
    get_schema_version, initialize_database, open_connection, UnsupportedSchemaVersionError,
)
from career_os.db import migrations, migrate


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    config = load_config()
    config.ensure_directories()
    with open_connection(config.db_path) as conn:
        migrations._ensure_migrations_table(conn)
        for sql in migrations.MIGRATIONS[0].statements:
            conn.execute(sql)
        conn.execute("INSERT INTO schema_migrations VALUES (1,'original','2026-01-01')")
        conn.execute("INSERT INTO app_settings VALUES ('example','abc','t')")
        conn.execute("INSERT INTO goals(id,title,created_at,updated_at) VALUES (7,'G','t','t')")
        conn.execute("INSERT INTO tasks(title,goal_id,created_at,updated_at) VALUES ('T',7,'t','t')")
    return config


def original(path):
    with open_connection(path, read_only=True) as conn:
        return [list(map(tuple, conn.execute(f"SELECT * FROM {name}"))) for name in
                ("app_settings", "goals", "tasks", "sqlite_sequence")]


def assert_v1(path):
    with open_connection(path, read_only=True) as conn:
        assert get_schema_version(conn) == 1
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'automation_%'").fetchone()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_startup_refuses_and_offline_upgrade_preserves_every_row(legacy, monkeypatch):
    path = legacy.db_path
    before = original(path)
    ready, message = app._ensure_database_ready()
    assert not ready and "career_os.db.migrate --offline" in message
    assert_v1(path)
    monkeypatch.setattr(sys, "argv", ["migrate"])
    with pytest.raises(SystemExit):
        migrate.main()
    assert_v1(path)
    monkeypatch.setattr(sys, "argv", ["migrate", "--offline"])
    migrate.main()
    backup, = legacy.backups_dir.glob("pre-v2-*.db")
    assert_v1(backup)
    assert before == original(backup) == original(path)
    assert initialize_database(path) == initialize_database(path) == 2
    assert migrate.migrate_offline(path, legacy.backups_dir) is None
    assert list(legacy.backups_dir.glob("*.db")) == [backup]
    with open_connection(path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 2


@pytest.mark.parametrize("failure", ["backup", "verification", "ddl", "validation"])
def test_abort_and_rollback(legacy, monkeypatch, failure):
    def fail(*args):
        raise sqlite3.DatabaseError("Injected failure")

    if failure == "backup":
        monkeypatch.setattr(migrate, "snapshot_connection", fail)
    elif failure == "verification":
        bad = legacy.backups_dir / "invalid.db"
        bad.write_bytes(b"not sqlite" * 100)
        monkeypatch.setattr(migrate, "snapshot_connection", lambda *args: bad)
    elif failure == "ddl":
        first, second = migrations.MIGRATIONS
        broken = migrations.Migration(2, "broken", second.statements[:3] + ("INVALID SQL",))
        monkeypatch.setattr(migrations, "MIGRATIONS", (first, broken))
    else:
        monkeypatch.setattr(migrations, "require_current_schema", fail)
    before = original(legacy.db_path)
    with pytest.raises(sqlite3.DatabaseError):
        migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert_v1(legacy.db_path)
    assert original(legacy.db_path) == before
    if failure in ("ddl", "validation"):
        snapshot, = legacy.backups_dir.glob("pre-v2-*.db")
        assert original(snapshot) == before


def test_exclusive_access(legacy):
    with open_connection(legacy.db_path) as conn:
        conn.execute("BEGIN")
        conn.execute("SELECT * FROM tasks").fetchall()
        with pytest.raises(sqlite3.OperationalError):
            migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert_v1(legacy.db_path)


def test_missing_and_future(legacy):
    path = legacy.db_path
    missing = path.with_name("missing.db")
    with pytest.raises(sqlite3.OperationalError):
        migrate.migrate_offline(missing, legacy.backups_dir)
    assert not missing.exists()
    with open_connection(path) as conn:
        conn.execute("UPDATE schema_migrations SET version=3")
    for operation in (initialize_database, lambda p: migrate.migrate_offline(p, legacy.backups_dir)):
        with pytest.raises(UnsupportedSchemaVersionError):
            operation(path)
    assert not list(legacy.backups_dir.glob("*.db"))

def test_lock_held_while_publishing_and_retry_snapshot_unique(legacy, monkeypatch):
    original_snapshot = migrate.snapshot_connection
    captured = []

    def verify_exclusive(*args):
        with open_connection(legacy.db_path, enable_wal=False, busy_timeout_ms=0) as other:
            with pytest.raises(sqlite3.OperationalError):
                other.execute("SELECT * FROM tasks").fetchall()
        result = original_snapshot(*args)
        captured.append(result)
        return result

    monkeypatch.setattr(migrate, "snapshot_connection", verify_exclusive)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise sqlite3.DatabaseError("post-backup failure")

        patch.setattr(migrate, "_install", fail)
        with pytest.raises(sqlite3.DatabaseError):
            migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert_v1(legacy.db_path)
    migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert len(set(captured)) == 2
    for path in captured:
        assert_v1(path)


def test_invalid_legacy_fk_and_incomplete_v2_rejected(legacy):
    with open_connection(legacy.db_path) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("UPDATE tasks SET goal_id=99")
    with pytest.raises(sqlite3.IntegrityError):
        migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    with open_connection(legacy.db_path) as conn:
        assert get_schema_version(conn) == 1
        conn.execute("UPDATE tasks SET goal_id=7")
    migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    with open_connection(legacy.db_path) as conn:
        conn.execute("DROP INDEX running_attempt")
    with pytest.raises(sqlite3.DatabaseError):
        initialize_database(legacy.db_path)


def test_existing_ledger_trigger_cannot_change_legacy_rows(legacy):
    with open_connection(legacy.db_path) as conn:
        conn.execute("""CREATE TRIGGER obsolete AFTER INSERT ON schema_migrations
                        BEGIN UPDATE app_settings SET value='changed'; END""")
    before = original(legacy.db_path)
    with pytest.raises(sqlite3.DatabaseError):
        migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert original(legacy.db_path) == before
    assert_v1(legacy.db_path)


def test_valid_but_stale_snapshot_rejected(legacy, monkeypatch):
    from career_os.db import backup_database
    stale = backup_database(legacy.db_path, legacy.backups_dir)
    with open_connection(legacy.db_path) as conn:
        conn.execute("UPDATE tasks SET title='most recent'")
    monkeypatch.setattr(migrate, "snapshot_connection", lambda *args: stale)
    with pytest.raises(sqlite3.DatabaseError):
        migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert_v1(legacy.db_path)


def test_active_writer_then_latest_commit_and_backup_collision(legacy, monkeypatch):
    with open_connection(legacy.db_path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE tasks SET title='latest committed value'")
        with pytest.raises(sqlite3.OperationalError):
            migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
        writer.commit()
    with monkeypatch.context() as patch:
        patch.setattr(migrate, "uuid4", lambda: "collision")
        prior = legacy.backups_dir / "pre-v2-collision.db"
        prior.write_bytes(b"keep")
        with pytest.raises(FileExistsError):
            migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
        assert prior.read_bytes() == b"keep"
    assert_v1(legacy.db_path)
    before = original(legacy.db_path)
    snapshot = migrate.migrate_offline(legacy.db_path, legacy.backups_dir)
    assert original(snapshot) == original(legacy.db_path) == before
