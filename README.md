# Career OS

A lightweight, local-first personal career management and automation workspace built with Python, Streamlit, and SQLite.

## Architecture & Environment

- **Runtime:** Python 3.13.9 (isolated in `.venv/`)
- **UI:** Streamlit (`1.68.0`, bound to `127.0.0.1`, telemetry disabled)
- **Persistence:** SQLite schema v2. Existing v1 workspaces require the [explicit offline upgrade](docs/DATABASE.md).
- **Testing:** `pytest` (`9.2.0`)
- **Automation Tooling:** [Python standard library and SQLite](docs/AUTOMATION.md) selected for future implementation. [n8n integration superseded](docs/N8N.md).
- **Version Control:** Git (private repository)

## Setup & Dependency Installation

`pyproject.toml` is the authoritative direct dependency manifest. `requirements-lock.txt` records the exact resolved Windows / Python 3.13 runtime and development dependency snapshot.

### Standard Development Install

```powershell
& ".\.venv\Scripts\python.exe" -m pip install -e ".[dev]"
```

### Reproducible Environment Restoration (Windows / Python 3.13)

```powershell
& ".\.venv\Scripts\python.exe" -m pip install -r requirements-lock.txt
& ".\.venv\Scripts\python.exe" -m pip install --no-deps -e .
```

## Running the Application

Start the local Streamlit server (bound to `127.0.0.1` only):

```powershell
& ".\.venv\Scripts\python.exe" -m streamlit run src\career_os\app.py --server.address 127.0.0.1
```

- **Local URL:** `http://127.0.0.1:8501`
- **Shutdown:** Press `Ctrl+C` in the terminal running Streamlit.

## Running Tests & Checks

Core unit/smoke tests exclude Streamlit `AppTest` UI tests (`-m ui`) by default:

```powershell
& ".\.venv\Scripts\python.exe" -m pip check
& ".\.venv\Scripts\python.exe" -m pytest -v
```

Run Streamlit AppTest and the isolated lifecycle check from the repository root in PowerShell 7.

```powershell
.\scripts\test-ui.ps1
.\scripts\measure-startup.ps1 -SettleSeconds 30
```

AppTest has a 30-second external deadline. Both scripts use fresh roots under ignored `local/`. See [Phase 3.5 verification](docs/STABILIZATION.md) for the browser step, measurements and limitations.

## Current Implemented Features & Limitations

- **Implemented (Phase 3.1–3.5):**
  - `src/career_os` editable package with `AppConfig` (`pathlib`-based, `CAREER_OS_ROOT` override, no import-time filesystem writes)
  - `src/career_os/db/` SQLite persistence layer using built-in `sqlite3` (connection management with FK enforcement & WAL mode, atomic forward-only versioned migrations, hardened `backup_database` helper)
  - `src/career_os/dashboard.py` read-only Overview query service (active goals, pending/completed/overdue tasks, today's priorities, upcoming 7-day deadlines, task status distribution)
  - Native grouped `st.navigation()` + `st.Page()` UI with dark theme (`.streamlit/config.toml`), **Overview** command center, redesigned **System Health**, and clearly labeled placeholders for planned modules
  - **Goals & Tasks** supports creation, editing, assignment and filters. Pick an optional target or due date from the calendar (DD/MM/YYYY). Leave it blank or clear it before saving to remove a date. Lists show earliest dates first, undated records last, then task priority and record ID. Set a goal to Archived or a task to Cancelled to retain history. Archiving leaves linked tasks unchanged.
  - 36 passing core tests including isolated backup restoration, database failure handling and page output checks with mocked Streamlit.
  - Local AppTest and live lifecycle checks passed, including loopback binding, isolated database creation and clean shutdown.
- **Not Yet Implemented:**
  - Specialized modules (Learning, Portfolio, Job Discovery, Resume Workspace, Applications, Interview Preparation, Automation)

## Security & Privacy

Sensitive files—including `.env` secrets, `.streamlit/secrets.toml`, API keys, credentials, local databases, logs, `/local/`, personal resumes, and application data—are excluded from version control via `.gitignore`.
