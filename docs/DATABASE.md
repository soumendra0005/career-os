# SQLite schema v2 and offline recovery

Phase 4.2 adds six [automation tables](AUTOMATION.md#schema-v2) without rewriting v1 application tables. Existing calendar dates and ISO UTC ledger timestamps retain their formats. Automation instants use integer UTC epoch seconds. The supported environment is the project Python 3.13.9 build with SQLite 3.50.4, including JSON functions and STRICT tables.

## Startup

Fresh, empty databases receive both migrations in one transaction. Startup verifies the migration ledger, v1 columns and installed automation DDL before enabling WAL. A v1 database returns a migration-required message. Unsupported versions, unrecognized databases and incomplete schemas fail closed. A v2 database needs no migration. Do not use older clients on v2.

## Isolated Phase 4.2 acceptance

**Complete.** The user confirmed automated local acceptance and 10/10 manual browser checks. System Health reported schema v2, Connected and Initialized. Sample goals, tasks and links were preserved. The acceptance server stopped and temporary workspace cleanup was verified. These results apply to the isolated fixture only. Actual workspace migration remains pending separate authorization.

From the project root run `.venv/Scripts/python.exe scripts/accept_phase42.py`. The script takes no workspace argument. It overrides CAREER_OS_ROOT in its own process with a new temporary directory, validates resolved paths and seeds a synthetic v1 fixture. Separate Streamlit AppTest processes check the migration refusal and the migrated overview and System Health. Between them the offline CLI runs with a 30-second deadline. The script verifies the backup, relationships, schema and original rows. Any failed check stops the procedure.

Append `--live` to repeat those checks in a new workspace and serve the migrated fixture at http://127.0.0.1:18542. Check one active goal and one pending task, then System Health for v2, Connected and Initialized. Confirm the displayed database path belongs to the printed disposable root. Stop with Ctrl+C. The temporary workspace is removed on normal exit.

## Offline upgrade procedure

For a separately authorized upgrade only. Phase 4.2 tests operate on disposable fixtures. They do not upgrade an existing workspace.

1. Stop Streamlit, all workers and other database clients. Prevent relaunch until verification is complete. Use the repository root and the same CAREER_OS_ROOT as the intended workspace. If unset, the repository root is used. Verify the resolved target before proceeding.

```powershell
.venv/Scripts/python.exe -c "from career_os.config import load_config; print(load_config().db_path)"
```

2. Check available space for a full snapshot and transaction files. The flag confirms exclusive offline maintenance. SQLite locks exclude competing database access but cannot detect an idle application with no open connection.

```powershell
.venv/Scripts/python.exe -m career_os.db.migrate --offline
```

3. Require exit code 0. The command opens an existing file without creation, requests exclusive SQLite locking before reading the schema, validates v1, and uses the backup helper to publish a non-overwriting snapshot in local/backups/pre-v2-<UUID>.db. It verifies integrity, relationships and the reopened snapshot before DDL. The migration, ledger insert and validation share one transaction. A repeat on v2 reports already current. A failed attempt can leave a verified backup. Keep it.
4. The upgrader rejects unexpected ledger triggers and compares original rows against the read-locked snapshot before DDL and again before commit. Verify the version, schema, integrity and relationships read-only before reopening the application.

```powershell
.venv/Scripts/python.exe -c "from career_os.config import load_config; from career_os.db import connect; from career_os.db.migrations import require_current_schema; db=connect(load_config().db_path,read_only=True); require_current_schema(db); assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not db.execute('PRAGMA foreign_key_check').fetchall(); db.close(); print('v2 verified')"
```

## Recovery after failure

Keep all clients stopped. Preserve the original database, its WAL and SHM files, and all snapshots together. Check disk space, locks, permissions, target directory and reported version. A transaction failure rolls back DDL and ledger writes. Recheck the actual version before retrying after an interrupted process.

For isolated recovery, replace the filename below with the verified snapshot name. This copies through the backup API into a new directory without overwriting any existing database.

```powershell
.venv/Scripts/python.exe -c "from career_os.config import load_config; from career_os.db import backup_database; from uuid import uuid4; c=load_config(); print(backup_database(c.backups_dir/'pre-v2-REPLACE-ME.db', c.local_dir/'recovery'/str(uuid4())/'local'/'data', backup_name='career_os.db'))"
```

In a separate PowerShell session, set CAREER_OS_ROOT for that session to the printed recovery directory ending in the UUID. Confirm the path with step 1. Inspect the recovered v1 copy with a compatible client or separately authorize upgrading that copy and repeat steps 2–4. Compare settings, goals, tasks and their relationships. Never replace the original in place. A restored v2 snapshot may contain stale approvals, attempts and effects. Keep dispatch disabled until human reconciliation. No worker or automatic restore is provided.

## Persistence boundary

The service accepts trusted code-defined policy metadata for local read-only operations with empty JSON configuration and optional opaque UUID references. It registers no executable handlers. Revisions must drain before switching. Schedule persistence consumes caller-supplied UTC slots and successors. The Phase 4.4 worker computes bounded recurrence and commits the cursor and occurrence together. Consent binds the execution, revision, local scope, input digest, zero cost, policy version, approval ID and validity window. Only the service should write these tables. Local actor labels provide attribution, not authentication.

Writes take a short immediate transaction with one bounded retry on lock acquisition. Reports use a read snapshot. Unknown outcomes enter needs_review. Retry eligibility requires explicit replay safety. Worker status is diagnostic only. [Phase 4.3](AUTOMATION.md#phase-43-manual-worker) adds manual dispatch, cooperative deadlines and crash recovery under exclusive ownership without changing v2. Phase 4.4 uses the same database and worker for scheduled claims. Policy UI and resource sampling remain deferred.
