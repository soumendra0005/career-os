# Phase 4.1 · Python automation feasibility

24/12/2026 · Architecture accepted under ADR-011 against baseline 6d69747. Python-native automation replaces the planned n8n integration. The [superseded n8n plan](N8N.md) is retained for context. Keep the installation inactive. No runtime, automatic startup or migration is authorized by this design.

## Scheduler choice

Use a synchronous loop with sqlite3, datetime, zoneinfo, time.monotonic and threading.Event.wait. SQLite already needs to own approvals, retries and execution history. Computing the next occurrence there lets one commit both advance a schedule and enqueue its run. Limit the first release to one-time, fixed interval and daily local schedules.

| Candidate | Fit and cost |
|---|---|
| SQLite due query and interruptible wait | Indexed lookups per wake, no scheduler dependency. We own calendar tests, wake latency and missed-run policy. |
| [sched.scheduler](https://docs.python.org/3.13/library/sched.html) | In-memory events fall behind when busy. Rebuilding the queue and dropping stale events duplicates the database logic. |
| threading.Timer or asyncio.call_at | Timers add per-event threads or an event loop. Both need reconstruction and wall-clock checks after restart. |
| [APScheduler 3.x](https://apscheduler.readthedocs.io/en/3.x/userguide.html) | Useful cron, misfire, coalescing and instance controls. An in-memory scheduler still needs durable reconciliation. Its persistent SQLAlchemy store adds dependencies and serialized jobs. Reconsider trigger calculations alone if complex calendars become essential. |

[Upstream metadata](https://github.com/agronholm/apscheduler/blob/3.x/pyproject.toml) declares Python >=3.8, lists 3.13 and includes py313 in tox. This covers 3.13.9 by declaration. [Release history](https://apscheduler.readthedocs.io/en/3.x/versionhistory.html) shows ongoing 3.x fixes through 3.11.4. Runtime requires tzlocal >=3, with backports.zoneinfo only below 3.9. [tzlocal](https://github.com/regebro/tzlocal/blob/master/pyproject.toml) can bring tzdata on Windows. No extras needed for memory-only operation.

Snyk reported no known direct issues for [APScheduler](https://security.snyk.io/package/pip/APScheduler) and [tzlocal](https://security.snyk.io/package/pip/tzlocal). The [tzdata](https://security.snyk.io/package/pip/tzdata) snapshot was older and cannot clear the local build. These are package checks only. Recheck exact resolved artifacts and transitive advisories before any adoption. No scheduler install or pin recommended.

Local probes with .venv/Scripts/python.exe verified Python 3.13.9, SQLite 3.50.4 and Asia/Kolkata resolution with tzdata 2026.6 installed. [ZoneInfo](https://docs.python.org/3.13/library/zoneinfo.html) needs IANA data, which Windows may lack. Check each configured zone on startup and pause affected schedules on lookup failure. The manifest does not directly guarantee tzdata. Repeat on a clean environment before release. Never silently substitute host time.

## Process and ownership

Streamlit integration is deferred. Reruns never start threads or execute handlers. The user-launched foreground module (.venv/Scripts/python.exe -m career_os.worker run) imports services and repositories without Streamlit. No listening port, service, startup task or automatic wake. Work stays queued while offline.

1. Resolve one configured local database and a permanent sibling lock file. Reject alternate paths, network shares and missing databases. Acquire byte zero with msvcrt.locking and LK_NBLCK on a private, non-inherited handle. Exit on contention or lock error. Never unlink or steal the lock based on age.
2. Open the existing DB in read-write mode without creation, verify schema and integrity prerequisites, then record a fresh owner UUID. Recover abandoned attempts under the lock. Hold it through all handler work and connection closure. A stale heartbeat only warns the operator.
3. At each wake, process up to 20 schedules and one eligible execution inline. No parallel dispatch, detached tasks or handler subprocesses. Wait on the stop event until the earliest actionable due time, retry, expiration or heartbeat, capped at five seconds for UI changes. Recompute UTC after every wake. Ignore blocked rows when finding the next wake. After a full batch wait at least one second before draining more. On database failure delay 1, 2, 4, then up to 30 seconds. Suspend dispatch on lost ownership or persistent storage failure.
4. Ctrl+C sets a stop event. Stop claiming, signal the current handler at checkpoints, finish or roll back its unit of work, persist the outcome and close handles in finally. Leave untouched requests queued. A stuck handler retains ownership. Forced termination invokes crash recovery on the next launch.

## Schema v2

Phase 4.2 implements this persistence foundation. [Offline upgrade and recovery](DATABASE.md) describes the approved migration boundary. Fresh initialization applies both versions atomically. Streamlit refuses existing v1 databases with an actionable message. Only the explicit offline operation may upgrade v1. Stop all clients and take exclusive access before producing a unique verified backup. Abort before DDL on backup or verification failure.

Use the existing MIGRATIONS sequence and schema_migrations ledger. Stop both processes, verify a snapshot via the existing backup helper, validate v1 and run additive DDL plus ledger insert in one explicit transaction. Extend required-column checks and validate foreign keys before commit. Roll back any failure. Preserve v1 tables and rows unchanged. Test fresh initialization and upgrades. Older clients reject v2. Verify recovery in a separate directory before considering any approved restore.

The six physical names below are complete. Use TEXT UUID primary keys explicitly NOT NULL except the singleton. Use INTEGER UTC epoch seconds for instants, INTEGER flags restricted to 0 or 1, TEXT enums with CHECK lists, and restrictive foreign keys. Fields marked ? allow NULL. Enforce conditional presence explicitly because SQLite CHECK can accept NULL. Validate lengths, UUIDs, time zones and typed JSON fields in services. All proposed bounds are initial policy defaults.

| Table | Columns | Constraints and indexes |
|---|---|---|
| automation_workflows | id, handler_key, revision, enabled, validated_config_json, max_attempts, timeout_s | UNIQUE(handler_key, revision), revision > 0, attempts 1–3, timeout 1–300 seconds. Require a JSON object ≤4 KiB matching a closed schema. Immutable except enabled. |
| automation_schedules | id, workflow_id FK workflows, enabled, kind, zone, local_time?, anchor_utc?, interval_s?, next_due_utc?, grace_s, last_disposition?, missed_count | UNIQUE(id, workflow_id), index (workflow_id), index (enabled, next_due_utc). Enabled requires due time. Grace 0–300 seconds, count ≥0. Disposition enqueued, missed, suppressed or invalid_zone. Rule checks below. |
| automation_executions | id, workflow_id FK workflows, schedule_id?, occurrence_utc, created_utc, request_key, input_ref?, input_digest, state, available_utc, deadline_utc, cancel_requested_utc?, finished_utc?, result_code? | Composite FK (schedule_id, workflow_id) to schedules. UNIQUE(request_key), UNIQUE(schedule_id, occurrence_utc). Deadline after creation. Finish time iff terminal. Index (state, available_utc, id), (state, deadline_utc), (workflow_id, created_utc), (created_utc, id). Unique workflow_id while nonterminal. |
| automation_attempts | id, execution_id FK executions, ordinal, owner, started_utc, finished_utc?, state, error_code? | UNIQUE(execution_id, ordinal), ordinal 1–3. States running, succeeded, failed, cancelled, timed_out, interrupted. Finish time iff closed. Unique index on constant 1 WHERE state = 'running' across all attempts. |
| automation_approvals | id, execution_id FK executions, action_digest, policy_version, state, requested_utc, expires_utc, decided_utc?, consumed_utc?, decision_actor? | States pending, granted, denied, expired, revoked, consumed. Expiry after request and within 15 minutes. Granted, denied and consumed require actor and decision time. Consumption time iff consumed and before expiry. Index (execution_id, requested_utc), (state, expires_utc). Unique execution_id while pending or granted. |
| automation_worker_status | id, owner, pid, started_utc, heartbeat_utc, state, working_set_bytes?, cpu_ms?, sample_utc?, error_code? | INTEGER PRIMARY KEY CHECK(id = 1), pid > 0. States idle, busy, stopping, stopped, faulted. Nonnegative samples. Primary key suffices. |

Use [partial unique indexes](https://www.sqlite.org/partialindex.html) with explicit state lists. Keep one nonterminal execution per workflow revision, including review and approval waits. Allow only one enabled revision per handler_key via a partial unique index. Before changing revisions, block new requests and drain or reconcile older executions under the same write transaction that checks eligibility to switch. Enforce attempt budget, parent state, approval validity and transition rules in the service transaction. Never accept arbitrary state updates from UI forms.

Use the existing per-thread connections, WAL, foreign keys and 5000 ms busy timeout. Keep UI reads short. Use BEGIN IMMEDIATE for each transition below, check affected rows and roll back conflicts. Retry SQLITE_BUSY once with jitter outside transactions, then defer. Never hold a transaction across waits, human review or handler computation.

## Dispatch and recovery

* **Enqueue** a manual request with a stable form submission UUID reused on rerun. Scheduled keys combine schedule ID and intended UTC instant. Insert with conflict handling scoped to request_key and advance the cursor atomically. Re-read enabled state and cursor under the write lock. Suppress and count recurring ticks while the workflow already has outstanding work. Reject duplicate manual starts while active.
* **Validate** against a static registry of reviewed functions, typed inputs, capability allowlists and retry classifications. Unknown keys or changed inputs fail closed. No shell, user code, eval, pickle, import paths from data or arbitrary SQL. Initial handlers are local and read-only. Registry entries are trusted code and require review.
* **Gate** every protected action through one policy service. Paid calls, sensitive exports, submissions, credential changes, destructive actions and other project approval categories require explicit human consent. Unsupported actions stay disabled even with approval. Show the exact action, recipient, data scope and cost locally. Bind the decision to execution, handler revision, canonical inputs, destination, cost limit and policy version. Waiting releases the worker. Only a pending unexpired request can be decided once. Denial ends the run. Expiry or changed scope requires fresh review.
* **Claim** queued or retry_wait work ordered by availability and ID. Recheck enablement, cancellation, deadline, attempt budget and approval under lock. Atomically consume any required grant, mark running and insert the attempt. Revalidate scope immediately before effects. Never reuse a grant on retry.
* **Finish** with an owner and attempt guarded update. Commit local business writes, unique effect receipt keyed by request_key (the execution row for a single atomic effect), attempt outcome and execution success together. Recheck cancellation and deadline before commit. A committed success wins a later cancellation. On uncertain commit, reread before retrying.
* **Retry** only known transient, replay-safe failures. Proposed default three total attempts, delays of 5 then 10 seconds plus up to one second jitter. Persist available_utc with the failed attempt. Stop if the next start reaches the absolute deadline. Validation errors fail immediately. Cancel queued or waiting runs atomically and invalidate grants. Running handlers poll cancellation and stop signals between bounded steps. Use monotonic elapsed limits plus absolute UTC deadlines after sleep. No hard interruption guarantee for blocking Python code.
* **Recover** running rows from the previous owner in one transaction. Mark attempts interrupted and count them toward the limit. Requeue only proven replay-safe work within budget after checking receipts, cancellation and deadlines. Unknown effects enter needs_review and block further runs for that workflow until reconciled. External exactly-once delivery cannot be guaranteed. After a backup restore, disable dispatch until prior effects and grants have been reconciled.

## Execution state machine

The Phase 4.2 input digest pins the workflow revision, opaque input reference and trusted consent, policy version and replay-safety settings at enqueue. Policy changes invalidate an existing retry. When a claim observes a future heartbeat, dispatch stops and all live grants are invalidated in the same transaction.

| From | Allowed next states and guard |
|---|---|
| New request | queued after validation, or awaiting_approval when policy requires consent. Duplicate key returns the original execution. |
| queued, retry_wait | running only by atomic claim when eligible. Move to awaiting_approval if a grant is required, failed for invalid configuration, cancelled on cancellation or disablement, expired on missed first-start grace or deadline. |
| awaiting_approval | queued on valid grant, denied on rejection, cancelled on withdrawal, expired when consent window or deadline closes. |
| running | succeeded on durable completion, retry_wait on a safe transient failure, failed on permanent error or exhausted budget, cancelled on confirmed safe stop, timed_out on confirmed deadline stop, needs_review if the effect is uncertain. |
| needs_review | Remains blocked until human reconciliation records verified success as succeeded, confirmed absence as failed or confirmed abandonment without effect as cancelled. Never transition directly to dispatch. |
| succeeded, failed, cancelled, timed_out, expired, denied | Terminal. Keep immutable. A fresh request requires a new key and any applicable new approval. |

**Approved expiration rule.** At or after the expiration second, a queued execution with an unused grant must mark the grant expired and return to awaiting_approval in one immediate transaction. If the execution deadline has arrived, expire both instead. Preserve the old record. Require a fresh approval ID and preview digest for another decision. The same check runs inside the claim transaction. Revalidate execution identity, decision actor, action scope, policy version, time window and execution deadline before single-use consumption. A pending undecided request that expires ends its execution. The foreground worker checks pending expirations in bounded batches. Offline expiry is enforced on the next decision or claim.

Cancellation is a timestamped request until acknowledged. Close pending or granted approvals on withdrawal or expiry in the same transaction. Revoke changed inputs and require a new request. Recheck approvals for retries without moving available_utc earlier. On restart, a provably uncommitted local attempt may follow the safe retry path. Mark its attempt interrupted even if the execution expires. Never infer that an external effect failed from a missing receipt.

## Time and missed work

Manual requests have no schedule row and expire at a declared deadline (default 15 minutes). Each scheduled rule requires an explicit IANA zone. Validate combinations with CHECK constraints.

| kind | Required fields and calculation |
|---|---|
| once | Only anchor_utc. Reject nonexistent local input and require an explicit offset choice for ambiguous input. Disable on enqueue, suppression or expiry. |
| interval | anchor_utc and interval_s ≥60, no local_time. Compute the latest whole interval since the UTC anchor, independent of completion time. |
| daily | Only local_time in validated HH:MM. Use local calendar dates. Round-trip through UTC, skip nonexistent times and use the earlier fall occurrence once. |

No cron expressions, weekday sets, monthly rules, sub-minute recurrence, hard real-time guarantees or wake-from-sleep. Display DD/MM/YYYY with zone and offset. For scheduled work set a finite completion deadline at enqueue (default 15 minutes). Apply the earlier of that deadline and the attempt timeout while running.

On startup, resume or clock change compute the latest eligible slot directly. For daily rules use calendar distance and inspect the current and preceding valid candidate, counting skipped calendar slots in aggregate. Never replay the backlog. Default grace is five minutes. Enqueue at most one occurrence per schedule within grace and advance beyond now atomically, even on suppression. Apply grace again at first claim. Retries use the execution deadline. Backward jumps never rewind cursors. With three missed daily 09:00 slots, waking at 09:03 queues only today's slot. At 09:06 all three expire. Suppressed one-time work is visible for manual resubmission.

## Observability and component boundaries

| Component | Responsibility and limit |
|---|---|
| app.py and proposed Automation page | Replace the placeholder within existing navigation. Use explicit form submits for run, schedule edit, cancel and scoped decisions. Retain request ID across reruns until committed. List latest 50 executions with keyset pagination, filters, next due, skipped counts, pending approvals and attempt details. Explain when the worker is offline. No execution on render. |
| page_system_health and health.get_health_status | Preserve existing runtime, storage and DB checks. Add a read-only automation summary only after schema validation. Show timestamp, heartbeat age, active attempt age, oldest queue age, counts by state, last failure, resource samples and freshness. Missing or incompatible DB means unavailable, never zero counts. Manual refresh avoids continuous reruns. |
| Automation services and policy | Own validation, request deduplication, schedule math, lifecycle transitions, authorization and sanitized projections. Inject clocks for deterministic tests. UI never writes SQL. |
| Worker and registry | CLI owns the lock, waits, recovery, dispatch and checkpoints. Reviewed handlers receive bounded inputs and a cancellation context. No import of app.py or Streamlit. Closing the UI does not stop execution. |
| SQLite repositories | Parameterized statements, indexed reads and conditional writes under service transactions. One consistent read snapshot per page. No handler invocation. |

Executions, attempts and decisions persist across restarts. Preserve terminal rows and immutable closed attempts. No automatic pruning. Report stable allowlisted codes such as DB_BUSY, INVALID_ZONE and OUTCOME_UNKNOWN with local remedial text, UTC time, execution ID and attempt number. Unknown exceptions map to INTERNAL_ERROR. Exclude raw exception strings, traces, paths, SQL, inputs and identifiers of people from logs and UI errors. Optional ignored logs rotate at 1 MiB with two backups. If persistence fails, stop dispatch and report a sanitized console error. Never claim a durable result until verified.

Heartbeat every 15 seconds, including checkpoints at most five seconds apart for supported work. Distinguish never started, stopped, faulted, healthy and stale (age >45 seconds). Treat future timestamps as clock anomalies. Flag running executions with missing or mismatched owners, stale heartbeat or overdue deadline. Show overdue separately even if heartbeat is fresh. A blocked handler can starve the heartbeat. Only a new exclusive lock holder may recover abandoned work. Operator intervention is required if ownership persists.

Use time.process_time for cumulative CPU and a narrow Windows working-set reader via standard-library ctypes with fixed OS calls. Store only the latest worker sample at heartbeat. Sample the UI process on health refresh. Show unavailable on failure and label stale values. Derive CPU from two valid samples with the same owner and positive elapsed time. No extra monitoring service or telemetry.

## Threat assessment and enforcement limits

| Threat | Control and residual risk |
|---|---|
| Malicious definitions or input | Local-only through 4.5. Allow only registered read-only handlers, fixed typed fields and opaque local record IDs. Reject unknown properties, inline secrets, arbitrary paths, URLs, commands, dynamic imports and executable serialization. No outbound adapters. Tests must detect unexpected network or process creation. Trusted Python code retains OS permissions. |
| Leakage via diagnostics or backups | Keep DB, WAL, snapshots and logs in restricted ignored storage. Store no credentials in definitions, approval data, errors, Git or logs. Use synthetic fixtures and sentinel leak tests. Git exclusion supplies no encryption. Local account compromise remains outside this boundary. |
| Replayed or altered decisions | Require an explicit local user decision after preview. Bind a canonical SHA-256 digest to scope, execution ID and policy version. Check expiry, state and digest at claim and before action. One atomic consumption per grant. Never authorize a schedule wholesale. Clock anomalies invalidate outstanding grants. No automatic approvals. Local actor labels provide attribution only. |
| Duplicate effects after crash or restore | Reconcile receipts before retry. For future approved external adapters, persist dispatch intent before sending and reuse the request key as provider idempotency key when supported. A timeout or disconnect after possible dispatch requires needs_review. Check provider evidence with separate authorization before further transmission. If unresolved, keep blocked. Restores require an explicit offline reconciliation procedure and invalidation of old grants before launch. |
| Resource exhaustion or hung work | Bound inputs, batch sizes, retries and history queries. Use interruptible waits and deadlines. A [Python thread](https://docs.python.org/3.13/library/threading.html) cannot safely force-stop arbitrary work. Only cooperative bounded handlers qualify. A future hard timeout requires separately approved process isolation and termination supervision. Killing a process cannot undo external effects. |
| Competing processes | Use a [Windows byte lock](https://docs.python.org/3.13/library/msvcrt.html) plus database constraints. No takeover on heartbeat alone. Assumes cooperative local processes and a trusted Windows account. Do not expose the loopback UI to other users. |

## Resource feasibility and measurement

The standard-library approach avoids a second runtime, scheduler thread pool and duplicate persistent queue. Streamlit may dominate idle usage. The combined budget remains unmeasured. Treat a miss as a reason to profile and revisit feasibility before acceptance.

On the target laptop, measure a UI-only baseline and then three fresh combined runs against an isolated v2 database. Open one browser tab, visit both pages, leave one future daily schedule and no runnable work. Warm up 60 seconds. Sample both Python PIDs together every five seconds for ten minutes (120 samples per run) using an independent local PowerShell observer with refreshed [WorkingSet64](https://learn.microsoft.com/en-us/dotnet/api/system.diagnostics.process.workingset64) and TotalProcessorTime. Include any application child processes. Exclude the browser, terminal and observer. Sum bytes before dividing by 1,048,576. Shared pages may count twice. Record median, p95, maximum, workload and versions. Missing samples or unexpected exits invalidate a run.

Provisional pass requires every combined idle sample below 300 MiB in all three runs, worker CPU time below 1% of one core averaged per run, no more than 13 idle due scans per minute and no idle writes except heartbeat updates. Separately measure 20 idle manual submissions while awake with a healthy DB. Require p95 claim latency ≤6 seconds and no duplicates. Report busy peaks separately.

## Implementation milestones and acceptance gates

All phases require implementation approval. Use isolated synthetic data and the explicit venv interpreter. Retain existing core and bounded UI regression coverage. No external actions in these phases.

| Phase | Scope | Acceptance evidence required |
|---|---|---|
| 4.2 | Schema v2, repositories and transition services | Fresh and populated v1 fixtures reach v2 once. Compare all original rows, check integrity and foreign keys, inject migration failure and verify rollback. Reject invalid states, duplicate slots, overlapping claims and incompatible schemas. Verify isolated backup recovery. |
| 4.3 | On-demand worker, manual read-only health handler, ownership and recovery | Two real processes yield one owner. Duplicate submissions yield one execution. Exercise Ctrl+C, forced exits before and after commit, busy DB, safe retries and exhausted budgets. No duplicate effect, stale-lock theft or orphaned active attempts after recovery. Worker runs without Streamlit. |
| 4.4 | Recurrence, approval service and policy enforcement | Fake-clock tests cover all three rules, DST, long sleep, clock reversal, grace and batch caps. Exercise cancellation, deadline overrun, stale ownership, denial, tampering, expiration and concurrent grant consumption. Simulate uncertain delivery locally and verify zero automatic retries. Reject unregistered handlers and detect outbound calls. |
| 4.5 | Automation and System Health pages, monitoring and release review | AppTest verifies reruns never spawn or duplicate work, offline and stale indicators, failure redaction and missing DB behavior. Verify history after restart, no sentinel leakage, clean shutdown and all resource and latency gates above. Record results and unresolved risks before activation. |

Phase 4.3 adds isolated process verification to Phase 4.2 persistence coverage. See [progress](PROGRESS.md). Runtime resource measurements and release gates remain deferred.

## Phase 4.3 manual worker

Windows only. The worker requires an existing, compatible local schema v2 database at the application-configured path. No database initialization, migration, task scheduler, startup hook, listener or Streamlit import occurs. A new worker must never be launched on an unreconciled restored snapshot. Keep all clients stopped during offline maintenance.

### Isolated local acceptance

**Accepted 25/12/2026.** The user confirmed 12/12 interactive checks passed in a disposable workspace. Physical Ctrl+C stopped the worker and persisted cancellation. Exclusive locking, heartbeat progression, duplicate prevention and preservation of the first successful execution were verified. The user confirmed cleanup. These checks covered local manual execution only.

Use two fresh PowerShell terminals on the same Windows account. Run each block in full. The commands use a new GUID-named temporary folder and restore the prior CAREER_OS_ROOT. Never substitute the project directory or an older fixture.

**Terminal A** creates v2, submits the same request twice and starts the foreground worker. Copy the Test ID, not the execution ID. Wait for WORKER_READY.

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'Documents\Career OS')
$py = (Resolve-Path '.venv/Scripts/python.exe').Path
$id = [guid]::NewGuid().ToString()
$root = Join-Path ([IO.Path]::GetTempPath()) "career-os-43-$id"
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
$prior = $env:CAREER_OS_ROOT
try {
    $env:CAREER_OS_ROOT = $root
    & $py -c "import sys; from pathlib import Path; from career_os.config import load_config; from career_os.db import initialize_database; p=load_config().db_path; target=Path(sys.argv[1]).resolve()/'local/data/career_os.db'; sys.exit(0 if p.resolve()==target and not p.exists() and initialize_database(p)==2 else 1)" $root
    if ($LASTEXITCODE) { throw 'Isolation failed' }
    $run = & $py -m career_os.worker enqueue health_check $id
    if ($LASTEXITCODE -or !$run) { throw 'Submission failed' }
    $same = & $py -m career_os.worker enqueue health_check $id
    if ($LASTEXITCODE -or $same -ne $run) { throw 'Duplicate check failed' }
    "Test ID $id"
    "Workspace $root"
    "Execution $run"
    & $py -m career_os.worker run
} finally {
    $env:CAREER_OS_ROOT = $prior
}
```

**Terminal B** prompts for the Test ID. Expect health healthy state idle, a succeeded execution, WORKER_LOCK_BUSY (expected exit 2) and a higher heartbeat_utc after 17 seconds. The final submission should show health healthy state busy and running. Press Ctrl+C once in A immediately when prompted, before the 18-second wait completes.

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'Documents\Career OS')
$py = (Resolve-Path '.venv/Scripts/python.exe').Path
$id = ([guid](Read-Host 'Test ID from A')).ToString()
$root = Join-Path ([IO.Path]::GetTempPath()) "career-os-43-$id"
$prior = $env:CAREER_OS_ROOT
try {
    $env:CAREER_OS_ROOT = $root
    & $py -c "import sys; from pathlib import Path; from career_os.config import load_config; p=load_config().db_path; sys.exit(0 if p.is_file() and p.resolve()==Path(sys.argv[1])/'local/data/career_os.db' else 1)" $root
    if ($LASTEXITCODE) { throw 'Wrong workspace' }
    $before = & $py -m career_os.worker status
    $before
    if ($LASTEXITCODE -or $before[0] -ne 'health healthy state idle' -or $before[2] -notmatch ' succeeded$') { throw 'Check A' }
    & $py -m career_os.worker run --once
    if ($LASTEXITCODE -ne 2) { throw 'Expected lock rejection' }
    Start-Sleep -Seconds 17
    $after = & $py -m career_os.worker status
    $after
    if ($LASTEXITCODE -or $after[0] -ne $before[0] -or [long]($after[1].Split(' ')[1]) -le [long]($before[1].Split(' ')[1])) { throw 'Heartbeat failed' }
    $wait = & $py -m career_os.worker enqueue demo_wait ([guid]::NewGuid().ToString())
    if ($LASTEXITCODE) { throw 'Wait submission failed' }
    Start-Sleep -Seconds 6
    $busy = & $py -m career_os.worker status
    $busy
    if ($busy -notcontains "$wait running") { throw 'Wait not running' }
    'Press Ctrl+C in A now'
} finally {
    $env:CAREER_OS_ROOT = $prior
}
```

**Terminal B, same session** after A returns to its prompt. Expect health stopped state stopped, one cancelled wait, the original succeeded execution and PASS.

```powershell
try {
    if (!$id -or !$wait -or $root -ne (Join-Path ([IO.Path]::GetTempPath()) "career-os-43-$id")) { throw 'Repeat step B setup' }
    $env:CAREER_OS_ROOT = $root
    $history = & $py -m career_os.worker status
    $history
    if ($LASTEXITCODE -or $history[0] -ne 'health stopped state stopped' -or $history -notcontains "$wait cancelled" -or $history -notcontains $before[2]) { throw 'Check history' }
    "PASS. Disposable folder: $root"
} finally {
    $env:CAREER_OS_ROOT = $prior
}
```

**Cleanup** after PASS and worker exit, verify that the printed disposable folder matches A's workspace and contains only this test. Move only that entire temporary folder to the Recycle Bin in Explorer. Never remove a live lock file or delete the repository's local directory. On failure keep the workspace for inspection. Stop any remaining foreground worker with Ctrl+C.

The CLI uses `.venv/Scripts/python.exe -m career_os.worker` with one of the following commands in the chosen workspace.

| Command | Effect |
|---|---|
| `enqueue health_check <request-uuid>` | Creates the reviewed revision on first use and returns the execution UUID. Reuse the submission UUID on retries. A second distinct request while active is refused. |
| `run` | Foreground owner. Press Ctrl+C or Ctrl+Break to request cooperative shutdown. SIGTERM is handled when delivered by Python. Windows forced termination may skip cleanup. |
| `run --once` | Recover under lock and make at most one claim. Exit success indicates a completed worker cycle. Check the ledger for the execution outcome. |
| `status` | Read worker health and state separately from the last 50 execution IDs and states. |
| `cancel <execution-uuid>` | Cancel queued work or timestamp a running cancellation. Use a second terminal with the same explicit workspace while the foreground worker runs. |

### Contract and recovery

Only fixed entries in `handlers.HANDLERS` can execute. Revision 1 requires empty configuration and no input reference. Phase 4.4 accepts a validated scheduled occurrence or a manual submission. A registry entry pairs a reviewed local callable with its consent and replay policy. No module paths, shell commands or evaluated expressions are accepted. The callable receives only a checkpoint function. Checkpoints revalidate ownership, active state, policy binding, consumed grant when required, deadlines and cancellation. The health check verifies these local database reads. The 18-second demo_wait checks at most one second apart. demo_failure records INTERNAL_ERROR without exception details. demo_consent waits for a human decision through the existing approval service. The Phase 4.4 CLI provides explicit decisions. No automatic approval is available.

The worker locks byte zero of the permanent sibling career_os.db.worker.lock before checking integrity and reconciling prior ownership. Never remove that file. A competing process exits on lock contention. Only the lock holder can recover prior attempts. Successful commits are retained. Abandoned attempts close as interrupted and count toward the retry budget. Known replay-safe demonstrations retry after 5 or 10 seconds within budget and deadline. Cancellation, deadline and exhausted attempts close safely. Unknown or changed contracts enter needs_review. A protected retry needs new consent. Inconsistent ownership aborts recovery atomically. No external side effects are supported.

Heartbeat writes occur every 15 seconds while idle or within supported work. A claim or completion also updates the heartbeat. Age greater than 45 seconds warns of staleness without granting ownership. Backward clock observations invalidate live approvals and suspend dispatch. Correct the clock before restarting. An interrupted attempt is reconciled under the next lock. Idle waits are interruptible and capped at five seconds. SQLite waits can extend response time. Forced termination releases the OS lock. No hard interruption guarantee is made for a blocking in-process handler. Phase 4.4 adds bounded scheduling to this same foreground loop.

If shutdown is observed before the final claim check, the transaction rolls back including consent consumption. After commit, cancellation is cooperative. Handler exceptions close the attempt as a sanitized failure. Checkpoint storage failures stop dispatch and mark the owner faulted when SQLite is writable. When the database is unavailable, the heartbeat may remain stale until the next locked recovery. Clock reversal at completion prevents a false success and invalidates outstanding authorization. An interrupted attempt remains available for reconciliation by the next exclusive owner.

Run the focused process tests from the repository root with `.venv/Scripts/python.exe -m pytest -q tests/test_worker.py`. Each test uses a pytest temporary root, child deadlines and process cleanup. The forced-exit harness bypasses Python cleanup and targets only its own child. The signal test raises SIGINT inside the child. Interactive console delivery is a manual acceptance step.

## Phase 4.4 bounded scheduling

The foreground worker resolves due schedules before making one claim per cycle. Both run and run --once use this path. Manual submissions retain their request UUID and remain eligible alongside scheduled requests. The worker uses the existing v2 ledger, with no system timer or automatic launch.

Under BEGIN IMMEDIATE, order enabled schedules by next_due_utc then schedule UUID. Process at most 20 rows with at most one new execution per row. The schedule ID and intended UTC second form the unique request key. Creating the execution, counting skipped slots and moving the cursor commit or roll back together. Each claim is independently atomic. A full batch incurs a one-second interruptible delay. Idle waits consider the next cursor, available work, expirations and heartbeat, capped at five seconds. Missed intervals use integer division. Daily catch-up uses bounded calendar lookups. The earlier occurrence of a repeated daily time runs once. Nonexistent daily times are skipped.

### Schedule commands

These arguments follow `.venv/Scripts/python.exe -m career_os.worker` in a selected workspace. Only the four reviewed local demonstrations are registered.

| Arguments | Behavior |
|---|---|
| `schedule health_check once --zone Asia/Kolkata --at 2027-01-15T09:00:00` | Resolve local ISO time to UTC. Reject a gap. For a repeated time specify --fold 0 or --fold 1. |
| `schedule health_check interval --zone Asia/Kolkata --seconds 600` | First due after 600 seconds. Optional --at supplies a local anchor. Minimum 60 seconds. |
| `schedule demo_consent daily --zone Asia/Kolkata --at 09:00` | Daily local HH:MM at or after creation. Each occurrence requires separate consent. |
| `schedules` | Show ID, state, handler, kind, zone, next UTC epoch second, last disposition and missed count. |
| `pause ID` and `resume ID` | Pause clears enabled but retains the cursor. Already created executions remain independent. Resume rechecks the zone and processes missed work under normal grace rules. |
| `disable ID` | Clear enabled and the cursor. Cancel unstarted work and revoke live authorization. An already running handler can finish, but a disabled recurring rule cannot retry after a transient failure or crash. Unknown outcomes still require review. Use cancel with the execution ID to stop active work or a one-time request already emitted. Create a new schedule to replace a disabled rule. |

Missing zones pause schedules without substitution. Default grace is 300 seconds, adjustable with --grace from 0 to 300. A one-time rule is disabled after its first disposition. Its execution remains eligible within first-start grace. Outstanding work for the same handler suppresses further occurrences. Clock reversal stops dispatch and invalidates grants.

### Single-use review

Use `status` to find an awaiting_approval execution. Run `preview EXECUTION_ID` to issue or view a pending record. Review the local operation, revision, execution ID, data scope, cost and expiration. Choose `approve APPROVAL_ID DIGEST` or `deny APPROVAL_ID DIGEST` using the values printed after Approval. The binding includes the scheduled occurrence, request key and execution deadline. Claim consumes the grant atomically with the attempt. Retries require fresh authorization. Cancel and resubmit stale requests. A denied or cancelled execution cannot be reopened. CLI access assumes a trusted local Windows account. No external operation is implemented or authorized.

Use `revoke APPROVAL_ID` to withdraw a pending request or unused grant. Withdrawal cancels its execution and preserves the revoked record. The write transaction serializes withdrawal with claim. If consumption committed first, revoke is refused. Use execution cancellation for active work. Expiration takes precedence over withdrawal at the expiry boundary. An old ID cannot revoke a fresh grant.

### Isolated Phase 4.4 acceptance

**Accepted 25/12/2026.** The user confirmed all 39 isolated tests passed in 11.64s with a successful exit. The actual workspace database remained unchanged.

Run from the repository root. The focused tests exercise the CLI and worker on pytest-owned synthetic workspaces, including simulated approval of local demonstrations.

```powershell
@'
import os, subprocess, sys, tempfile
with tempfile.TemporaryDirectory(prefix="career-os-44-") as root:
    env = dict(os.environ, CAREER_OS_ROOT=root)
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "--basetemp", os.path.join(root, "cases"),
            "tests/test_scheduling.py",
            "tests/test_worker.py::test_crashed_protected_attempt_requires_new_grant",
            "tests/test_worker.py::test_shutdown_abandons_no_running_attempt"]
    sys.exit(subprocess.run(args, env=env, timeout=90).returncode)
'@ | .venv/Scripts/python.exe -
if ($LASTEXITCODE) { throw 'Phase 4.4 acceptance failed' }
```

Expect 39 passed on Windows. This covers all three rules, missed-run grace, pause and disable, UTC identities, DST, clock movements, competing passes, rollback, bounded waits, consent renewal, denial, revocation, tampering, replay, retry exhaustion, protected crash retry and cooperative shutdown via injected SIGINT. The temporary directory is removed on normal exit. Production activation, Streamlit controls and combined resource measurements remain deferred.
