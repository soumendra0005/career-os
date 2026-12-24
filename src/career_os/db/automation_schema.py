"""Fixed, additive SQLite DDL for the automation ledger."""

ACTIVE = ("queued", "awaiting_approval", "running", "retry_wait", "needs_review")
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out", "expired", "denied")

TABLES = {
    "automation_workflows": """
        id TEXT NOT NULL PRIMARY KEY,
        handler_key TEXT NOT NULL CHECK(length(handler_key) BETWEEN 1 AND 64),
        revision INTEGER NOT NULL CHECK(revision > 0),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        validated_config_json TEXT NOT NULL CHECK(
            length(CAST(validated_config_json AS BLOB)) <= 4096 AND
            CASE WHEN json_valid(validated_config_json)
                 THEN json_type(validated_config_json) = 'object' ELSE 0 END),
        max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 3),
        timeout_s INTEGER NOT NULL CHECK(timeout_s BETWEEN 1 AND 300),
        UNIQUE(handler_key, revision)
    """,
    "automation_schedules": """
        id TEXT NOT NULL PRIMARY KEY,
        workflow_id TEXT NOT NULL REFERENCES automation_workflows(id),
        enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        kind TEXT NOT NULL CHECK(kind IN ('once','interval','daily')),
        zone TEXT NOT NULL CHECK(length(zone) BETWEEN 1 AND 128),
        local_time TEXT,
        anchor_utc INTEGER,
        interval_s INTEGER,
        next_due_utc INTEGER,
        grace_s INTEGER NOT NULL CHECK(grace_s BETWEEN 0 AND 300),
        last_disposition TEXT CHECK(last_disposition IN
            ('enqueued','missed','suppressed','invalid_zone')),
        missed_count INTEGER NOT NULL DEFAULT 0 CHECK(missed_count >= 0),
        UNIQUE(id, workflow_id),
        CHECK(enabled = 0 OR next_due_utc IS NOT NULL),
        CHECK((kind = 'daily') = (local_time IS NOT NULL)),
        CHECK((kind = 'daily') = (anchor_utc IS NULL)),
        CHECK((kind = 'interval') = (interval_s IS NOT NULL)),
        CHECK(interval_s >= 60),
        CHECK(local_time GLOB '[0-2][0-9]:[0-5][0-9]' AND local_time < '24:00')
    """,
    "automation_executions": f"""
        id TEXT NOT NULL PRIMARY KEY,
        workflow_id TEXT NOT NULL REFERENCES automation_workflows(id),
        schedule_id TEXT,
        occurrence_utc INTEGER NOT NULL,
        created_utc INTEGER NOT NULL,
        request_key TEXT NOT NULL UNIQUE,
        input_ref TEXT,
        input_digest TEXT NOT NULL CHECK(length(input_digest) = 64),
        state TEXT NOT NULL CHECK(state IN {ACTIVE + TERMINAL}),
        available_utc INTEGER NOT NULL,
        deadline_utc INTEGER NOT NULL CHECK(deadline_utc > created_utc),
        cancel_requested_utc INTEGER,
        finished_utc INTEGER,
        result_code TEXT,
        FOREIGN KEY(schedule_id, workflow_id) REFERENCES automation_schedules(id, workflow_id),
        UNIQUE(schedule_id, occurrence_utc),
        CHECK((state IN {TERMINAL}) = (finished_utc IS NOT NULL))
    """,
    "automation_attempts": """
        id TEXT NOT NULL PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES automation_executions(id),
        ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 3),
        owner TEXT NOT NULL,
        started_utc INTEGER NOT NULL,
        finished_utc INTEGER,
        state TEXT NOT NULL CHECK(state IN
            ('running','succeeded','failed','cancelled','timed_out','interrupted')),
        error_code TEXT,
        UNIQUE(execution_id, ordinal),
        CHECK((state = 'running') = (finished_utc IS NULL))
    """,
    "automation_approvals": """
        id TEXT NOT NULL PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES automation_executions(id),
        action_digest TEXT NOT NULL CHECK(length(action_digest) = 64),
        policy_version INTEGER NOT NULL CHECK(policy_version > 0),
        state TEXT NOT NULL CHECK(state IN
            ('pending','granted','denied','expired','revoked','consumed')),
        requested_utc INTEGER NOT NULL,
        expires_utc INTEGER NOT NULL CHECK(expires_utc > requested_utc
            AND expires_utc <= requested_utc + 900),
        decided_utc INTEGER,
        consumed_utc INTEGER,
        decision_actor TEXT,
        CHECK((decided_utc IS NULL) = (decision_actor IS NULL)),
        CHECK(decided_utc >= requested_utc AND decided_utc < expires_utc),
        CHECK(state != 'pending' OR decided_utc IS NULL),
        CHECK(state NOT IN ('granted','denied','consumed') OR
            (decided_utc IS NOT NULL AND length(trim(decision_actor)) > 0)),
        CHECK((state = 'consumed') = (consumed_utc IS NOT NULL)),
        CHECK(consumed_utc >= decided_utc AND consumed_utc < expires_utc)
    """,
    "automation_worker_status": """
        id INTEGER PRIMARY KEY CHECK(id = 1),
        owner TEXT NOT NULL,
        pid INTEGER NOT NULL CHECK(pid > 0),
        started_utc INTEGER NOT NULL,
        heartbeat_utc INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('idle','busy','stopping','stopped','faulted')),
        working_set_bytes INTEGER CHECK(working_set_bytes >= 0),
        cpu_ms INTEGER CHECK(cpu_ms >= 0),
        sample_utc INTEGER,
        error_code TEXT
    """,
}

INDEXES = (
    "CREATE UNIQUE INDEX enabled_revision ON automation_workflows(handler_key) WHERE enabled=1",
    "CREATE INDEX schedule_workflow ON automation_schedules(workflow_id)",
    "CREATE INDEX schedule_due ON automation_schedules(enabled,next_due_utc)",
    "CREATE INDEX execution_ready ON automation_executions(state,available_utc,id)",
    "CREATE INDEX execution_expiry ON automation_executions(state,deadline_utc)",
    "CREATE INDEX workflow_history ON automation_executions(workflow_id,created_utc)",
    "CREATE INDEX execution_history ON automation_executions(created_utc,id)",
    f"CREATE UNIQUE INDEX active_workflow ON automation_executions(workflow_id) WHERE state IN {ACTIVE}",
    "CREATE UNIQUE INDEX running_attempt ON automation_attempts(1) WHERE state='running'",
    "CREATE INDEX approval_history ON automation_approvals(execution_id,requested_utc)",
    "CREATE INDEX approval_expiry ON automation_approvals(state,expires_utc)",
    "CREATE UNIQUE INDEX live_approval ON automation_approvals(execution_id) "
    "WHERE state IN ('pending','granted')",
)

STATEMENTS = tuple(
    f"CREATE TABLE {name} ({body}) STRICT" for name, body in TABLES.items()
) + INDEXES + (
    """CREATE TRIGGER immutable_workflow BEFORE UPDATE OF id,handler_key,revision,
       validated_config_json,max_attempts,timeout_s ON automation_workflows
       BEGIN SELECT RAISE(ABORT,'Immutable workflow revision'); END""",
)
