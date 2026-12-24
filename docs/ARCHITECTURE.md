# Career OS — Architecture

## Overview

Career OS is a lightweight, local-first career management system designed to run comfortably on ~8 GB RAM and 4 GB GPU VRAM without Docker or Ollama.

## Core Stack (Current / Planned)

| Layer | Technology | Status |
|---|---|---|
| Runtime | Python 3.13.9 (`.venv/`) | Ready |
| Package Layout | `src/career_os` (editable install via `pyproject.toml`) | Phase 3.1 |
| UI | Streamlit `1.68.0` (`127.0.0.1`, dark theme, native `st.navigation`, telemetry off) | Phase 3.4 (`app.py`, `planning_page.py`) |
| Goals & Tasks | `planning.py` validates changes and manages transactions. `db/planning.py` executes parameterized SQLite queries. | Form submissions rotate widget keys after commit. Overview reads committed rows via `dashboard.py`. |
| Persistence | SQLite (built-in `sqlite3`, WAL mode, FK enforced) | Phase 3.2 (`src/career_os/db/`) |
| Calendar dates | Native `st.date_input` calendars display DD/MM/YYYY. Editors load saved dates and allow clearing. The planner converts Python dates to ISO strings before validation. | Phase 3.4 complete. SQLite retains YYYY-MM-DD text or NULL. |
| Testing | `pytest` `9.2.0` | [Phase 3.5 complete](STABILIZATION.md). 36 core tests, bounded AppTest and live lifecycle checks passed. |
| Workflow Automation | [Foreground worker and SQLite queue](AUTOMATION.md#phase-43-manual-worker) | Phase 4.3 manual execution and [Phase 4.4 bounded scheduling and approval commands](AUTOMATION.md#phase-44-bounded-scheduling) accepted. [n8n integration superseded](N8N.md). |
| Version Control | Git + private GitHub repo | Ready |

## Automation boundaries

The Windows foreground CLI in `worker.py` holds the workspace byte lock through recovery, dispatch and shutdown. `worker_service.py` validates manual and scheduled revision-1 contracts and owns recovery transactions. `scheduling.py` resolves IANA wall times and computes cursor advances. SQLite persists occurrences, grants and attempts in the same v2 ledger. `handlers.py` contains only fixed local demonstrations. They use the existing v2 ledger. Streamlit reruns never launch a worker. Automation and System Health UI integration remains deferred.

[Phase 4.1 design](AUTOMATION.md) defines the six-table v2 migration, scheduling limits, approval policy, failure recovery and measurable gates for 4.2–4.5. Phase 4.2 implements the service in `automation.py`, SQL repository in `db/automation.py` and schema in `db/automation_schema.py`. Existing v1 workspaces require [offline migration](DATABASE.md). The provisional combined idle target is below 300 MiB and remains unmeasured.

## Database reliability

Startup checks the migration version and required columns before enabling WAL. A missing database can initialize a new workspace. If a previously opened database disappears during a session, the app reports it. Overview reads all metrics in one read transaction and suppresses counts on failure. System Health reports connectivity and schema compatibility separately.

The backup helper takes an SQLite snapshot, checks integrity in a temporary directory and publishes the closed file without replacing an existing destination. The [recovery test](../tests/test_reliability.py) restores into a separate directory using the same helper. There is no in-place restore operation.

## Planned Specialized Capabilities (Future Skills & Modules)

Each capability will be implemented as a functional module alongside its `.agents/skills/<name>/SKILL.md` runbook:

1. **Learning & Skill Assessment** — Track study goals, skill gaps, and progress.
2. **Portfolio Development** — Plan, build, and document technical portfolio projects.
3. **Job Discovery & Scoring** — Organize role criteria and score opportunities locally.
4. **Resume Customization** — Tailor resumes truthfully against verified experience.
5. **Application Tracking** — Manage application statuses, dates, and follow-ups.
6. **Interview Preparation** — Practice questions, rubrics, and post-interview notes.
7. **System Maintenance** — SQLite backups, cleanup, and environment health checks.

## Data Boundary

- **Tracked (sanitized):** `AGENTS.md`, `.agents/rules/`, `.agents/skills/`, `docs/`, source code, tests, dependency manifests.
- **Local / Private (gitignored):** `/local/`, `.venv/`, `.env`, `*.db`, `logs/`, `resumes/`, `applications/`, `node_modules/`, `.n8n/`.
