# Architectural Decision Log (ADR)

| ID | Date | Decision | Rationale | Status |
|---|---|---|---|---|
| ADR-001 | 2026-12-19 | Project-level Python isolation via `.venv` (Python 3.13.9) | Avoids modifying `C:\Windows\System32\python`, Machine `PATH`, or global Python 3.14.8 default. | Accepted |
| ADR-002 | 2026-12-19 | Node.js 24 LTS (`24.22.3`) instead of Node.js 26 | Matches official `n8n` docs (`20.19–24.x`) and npm metadata (`>=24.0.0`). | Accepted |
| ADR-003 | 2026-12-19 | Local Git identity with GitHub no-reply email; private repo | Protects privacy and keeps commits scoped to this repository. | Accepted |
| ADR-004 | 2026-12-19 | Lightweight stack: Python + Streamlit + SQLite (no Docker/Ollama) | Fits ~8 GB usable RAM / 4 GB VRAM hardware budget; the original n8n deferral was superseded by ADR-011. | Accepted |
| ADR-005 | 2026-12-19 | Separate native Antigravity config (`AGENTS.md`, `.agents/`) from `docs/` and gitignored `/local/` | Leverages native discovery and progressive disclosure while keeping private career data out of Git. | Accepted |
| ADR-006 | 2026-12-19 | `src/`-based editable package (`pyproject.toml`) with `streamlit==1.68.0`, `pytest==9.2.0`, and `requirements-lock.txt` | Clean imports without `sys.path` hacks, minimal direct dependencies, reproducible Windows / Python 3.13 lock snapshot. | Accepted |
| ADR-007 | 2026-12-20 | Register `ui` pytest marker and exclude UI tests by default (`-m 'not ui'`) | Keeps routine test runs fast and deterministic; automated Streamlit `AppTest` runs separately with bounded execution. | Accepted |
| ADR-008 | 2026-12-20 | Built-in `sqlite3` persistence layer (`src/career_os/db/`) with single-threaded connections, FK enforcement, WAL mode, forward-only atomic migrations, and `conn.backup()` | Zero extra dependencies, safe under Streamlit threading, prevents silent schema drift and unverified destructive migrations. | Accepted |
| ADR-009 | 2026-12-20 | Native grouped `st.navigation()` + `st.Page()` with read-only `dashboard.py` query service and `.streamlit/config.toml` dark theme | Clean separation of DB queries from UI, zero CSS/JS hacks, deterministic date-injectable metrics, restrained dark theme. | Accepted |
| ADR-010 | 2026-12-20 | Use root `AGENTS.md` to specify when to read shared rules, avoid duplicate reads and coordinate one writer per file. | Codex discovered the handover skill, but automatic loading via Antigravity's `always_on` and `model_decision` triggers was not observed. Both agents can use the same files. | Accepted |
| ADR-011 | 2026-12-24 | Reject n8n integration and select a [standard-library scheduler with SQLite](AUTOMATION.md). | [n8n](N8N.md) has unresolved dependency risks. Simple recurrence fits one on-demand worker. SQLite can enqueue and advance schedules atomically. | Accepted |

### ADR-011 consequences

Leave the installed n8n tree inactive. ADR-011 supersedes the earlier deferral in the resource policy and the legacy Automation placeholder text. The placeholder can be updated during Phase 4.5. This supersedes the future n8n integration assumption in ADR-002 and ADR-004 while retaining the existing runtime choices. No new scheduler package is justified. In-memory timers require restart reconciliation and APScheduler would still need application-level approvals and deduplication. We own DST, missed-run and crash tests. Revisit scheduling libraries if calendar requirements expand. On-demand operation means no execution while the worker is stopped. The combined memory target remains a release gate to measure.

### ADR-011 · Accepted Phase 4.2 clarifications

Fresh databases initialize at v2. Streamlit must refuse v1 with [offline migration instructions](DATABASE.md). Require stopped clients, exclusive SQLite access and a unique verified snapshot before applying transactional DDL. Failure to verify the backup aborts the upgrade.

An expired unused grant and its queued execution change together. Keep the expired record. Return to awaiting_approval with a new approval required while the execution deadline is valid, otherwise expire the execution. Serialize expiration and claim. Revalidate action binding, identity, grant validity and deadline immediately before consumption. Uncertain effects always require reconciliation.
