# Career OS

A lightweight, local-first personal career management and automation workspace built with Python, Streamlit, and SQLite.

## Architecture & Environment

- **Runtime:** Python 3.13.9 (isolated in `.venv/`)
- **UI:** Streamlit (`1.68.0`, bound to `127.0.0.1`, telemetry disabled)
- **Persistence:** SQLite (Python built-in `sqlite3`; schema deferred to Phase 3.2)
- **Testing:** `pytest` (`9.2.0`)
- **Automation Tooling:** Node.js 24 LTS / npm (`n8n` deferred)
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

To run Streamlit UI (`AppTest`) tests explicitly (use a bounded timeout in automated environments):

```powershell
& ".\.venv\Scripts\python.exe" -m pytest -v -m ui
```

*Note:* Automated `AppTest` timed out inside the agent sandbox (sandbox restrictions suspected, not confirmed) and is currently deferred to Phase 3.5; manual browser acceptance testing passed outside the sandbox.

## Current Implemented Features & Limitations

- **Implemented (Phase 3.1–3.2):**
  - `src/career_os` editable package with `AppConfig` (`pathlib`-based, `CAREER_OS_ROOT` override, no import-time filesystem writes)
  - `src/career_os/db/` SQLite persistence layer using built-in `sqlite3` (connection management with FK enforcement & WAL mode, atomic forward-only versioned migrations, `backup_database` helper)
  - Initial schema (v1): `schema_migrations`, `app_settings`, `goals`, `tasks` (stored under gitignored `local/data/career_os.db`)
  - Read-only `health.py` runtime and database status helper
  - Minimal Streamlit UI with **Overview**, **System Health**, and clearly labeled placeholders for planned modules
  - `.streamlit/config.toml` configured for localhost binding, XSRF protection, and disabled telemetry
  - 14 passing core `pytest` tests (`tests/test_config.py`, `tests/test_app_smoke.py`, `tests/test_db.py`)
- **Not Yet Implemented:**
  - Dashboard & richer navigation (Phase 3.3)
  - Goals & Tasks CRUD (Phase 3.4)
  - Automated UI testing stabilization (Phase 3.5)
  - Specialized modules (Learning, Portfolio, Job Discovery, Resume Workspace, Applications, Interview Preparation, Automation)

## Security & Privacy

Sensitive files—including `.env` secrets, `.streamlit/secrets.toml`, API keys, credentials, local databases, logs, `/local/`, personal resumes, and application data—are excluded from version control via `.gitignore`.
