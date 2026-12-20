"""Career OS Streamlit application (Phase 3.3 dashboard and navigation)."""

from __future__ import annotations

import streamlit as st

from career_os import __version__
from career_os.config import load_config
from career_os.dashboard import (
    DashboardSnapshot,
    empty_snapshot,
    format_bytes,
    get_dashboard_snapshot,
)
from career_os.db import UnsupportedSchemaVersionError, initialize_database
from career_os.db.migrations import TASK_STATUSES
from career_os.health import get_health_status

STATUS_LABELS: dict[str, str] = {
    "todo": "To Do",
    "in_progress": "In Progress",
    "blocked": "Blocked",
    "done": "Done",
    "cancelled": "Cancelled",
}

PRIORITY_LABELS: dict[str, str] = {
    "urgent": "Urgent",
    "high": "High",
    "medium": "Medium",
    "low": "Low",
}

PLANNED_MODULES: dict[str, str] = {
    "Goals & Tasks": "Planned for Phase 3.4 — create, update, and track goals and tasks in SQLite.",
    "Learning": "Planned — track study goals, skill gaps, and progress locally.",
    "Portfolio": "Planned — plan, build, and document technical portfolio projects.",
    "Job Discovery": "Planned — organize role criteria and score opportunities locally.",
    "Resume Workspace": "Planned — tailor resumes truthfully against verified experience.",
    "Applications": "Planned — track application statuses, dates, and follow-ups.",
    "Interview Preparation": "Planned — practice questions, rubrics, and post-interview notes.",
    "Automation": "Deferred — future decoupled workflow integrations (e.g., n8n).",
}


def _ensure_database_ready() -> tuple[bool, str | None]:
    """Initialize the local SQLite database safely and report status."""
    config = load_config()
    try:
        initialize_database(config.db_path)
        return True, None
    except UnsupportedSchemaVersionError as exc:
        return False, str(exc)
    except Exception as exc:  # pragma: no cover - defensive runtime guard
        return False, f"Database initialization error: {exc}"


def _render_task_list(tasks: tuple, empty_message: str) -> None:
    if not tasks:
        st.caption(empty_message)
        return
    for task in tasks:
        priority_label = PRIORITY_LABELS.get(task.priority, task.priority.title())
        status_label = STATUS_LABELS.get(task.status, task.status.title())
        due_part = f" · Due `{task.due_date}`" if task.due_date else ""
        st.markdown(
            f"- **{task.title}** (`{priority_label}` · {status_label}{due_part})"
        )


def page_overview() -> None:
    """Render the database-driven Career OS command center overview."""
    config = load_config()
    db_ready = bool(st.session_state.get("db_ready", False))
    db_error = st.session_state.get("db_error")

    st.title("Career OS")
    st.caption("Local-First Career Command Center")

    if db_ready:
        snapshot: DashboardSnapshot = get_dashboard_snapshot(config.db_path)
        st.success(f"Local workspace ready · Reference date: `{snapshot.reference_date.isoformat()}`")
    else:
        snapshot = empty_snapshot()
        st.warning(db_error or "Local SQLite database is unavailable. Check System Health.")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Active Goals", snapshot.active_goals)
    col2.metric("Pending Tasks", snapshot.pending_tasks)
    col3.metric("Completed Tasks", snapshot.completed_tasks)
    col4.metric("Overdue Tasks", snapshot.overdue_tasks)

    st.divider()

    left_col, right_col = st.columns(2)
    with left_col:
        with st.container(border=True):
            st.subheader("Today's Priorities")
            _render_task_list(
                snapshot.todays_priorities,
                "No pending tasks due today.",
            )

    with right_col:
        with st.container(border=True):
            st.subheader("Upcoming Deadlines")
            st.caption(
                f"Pending tasks due from `{(snapshot.reference_date.isoformat())}` (exclusive) "
                f"through `{snapshot.upcoming_end_date.isoformat()}` (inclusive)."
            )
            _render_task_list(
                snapshot.upcoming_deadlines,
                "No upcoming deadlines in the next 7 calendar days.",
            )

    st.divider()

    with st.container(border=True):
        st.subheader("Task Status Distribution")
        total_tasks = sum(snapshot.task_distribution.values())
        if total_tasks == 0:
            st.caption("No tasks recorded yet. Task management will be added in Phase 3.4.")
        else:
            for status_key in TASK_STATUSES:
                count = snapshot.task_distribution.get(status_key, 0)
                label = STATUS_LABELS.get(status_key, status_key)
                st.write(f"**{label}:** {count}")
                st.progress(count / total_tasks)


def page_system_health() -> None:
    """Render factual runtime, database, and storage path information."""
    st.title("System Health")
    config = load_config()
    status = get_health_status(config)
    db = status["database"]

    with st.container(border=True):
        st.subheader("Application & Runtime Versions")
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Career OS", f"v{status['app_version']}")
        col2.metric("Python", status["python_version"])
        col3.metric("Streamlit", status["streamlit_version"])
        col4.metric("Schema", f"v{db['schema_version']}" if db["schema_version"] else "none")
        st.caption(f"Platform: `{status['platform']}`")

    with st.container(border=True):
        st.subheader("Database Status")
        db_available = "Available" if db["exists"] else "Not yet created"
        db_connected = "Connected" if db["connected"] else "Unavailable"
        db_init = "Initialized" if db["initialized"] else "Not initialized"
        db_size = format_bytes(db["file_size_bytes"])

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Availability", db_available)
        c2.metric("Connectivity", db_connected)
        c3.metric("Initialization", db_init)
        c4.metric("File Size", db_size)

        if db["error"]:
            st.error(f"Database error: {db['error']}")

    with st.container(border=True):
        st.subheader("Local Storage Status")
        paths = status["paths"]
        storage_items = (
            ("Local Directory", "local_dir_exists"),
            ("Data Directory", "data_dir_exists"),
            ("Logs Directory", "logs_dir_exists"),
            ("Backups Directory", "backups_dir_exists"),
            ("SQLite Database File", "db_exists"),
        )
        for label, exists_key in storage_items:
            state = "Available" if paths[exists_key] else "Not yet created"
            st.write(f"- **{label}:** {state}")

    with st.expander("Configured Paths"):
        paths = status["paths"]
        st.write(f"- **Project Root:** `{paths['project_root']}`")
        st.write(f"- **Local Directory:** `{paths['local_dir']}`")
        st.write(f"- **Data Directory:** `{paths['data_dir']}`")
        st.write(f"- **Logs Directory:** `{paths['logs_dir']}`")
        st.write(f"- **Backups Directory:** `{paths['backups_dir']}`")
        st.write(f"- **SQLite Database Path:** `{paths['db_path']}`")


def _make_placeholder_page(name: str):
    def _render() -> None:
        st.title(name)
        st.info("Planned module — not yet implemented.")
        st.write(PLANNED_MODULES[name])

    _render.__name__ = f"page_{name.lower().replace(' ', '_').replace('&', 'and')}"
    return _render


def main() -> None:
    """Configure native navigation and run the Career OS Streamlit application."""
    st.set_page_config(page_title="Career OS", layout="wide")

    db_ready, db_error = _ensure_database_ready()
    st.session_state["db_ready"] = db_ready
    st.session_state["db_error"] = db_error

    pages = {
        "WORKSPACE": [
            st.Page(page_overview, title="Overview", icon=":material/dashboard:", default=True),
            st.Page(
                _make_placeholder_page("Goals & Tasks"),
                title="Goals & Tasks",
                icon=":material/check_circle:",
            ),
        ],
        "DEVELOPMENT": [
            st.Page(
                _make_placeholder_page("Learning"),
                title="Learning",
                icon=":material/school:",
            ),
            st.Page(
                _make_placeholder_page("Portfolio"),
                title="Portfolio",
                icon=":material/work_outline:",
            ),
        ],
        "CAREER": [
            st.Page(
                _make_placeholder_page("Job Discovery"),
                title="Job Discovery",
                icon=":material/search:",
            ),
            st.Page(
                _make_placeholder_page("Resume Workspace"),
                title="Resume Workspace",
                icon=":material/description:",
            ),
            st.Page(
                _make_placeholder_page("Applications"),
                title="Applications",
                icon=":material/send:",
            ),
            st.Page(
                _make_placeholder_page("Interview Preparation"),
                title="Interview Preparation",
                icon=":material/forum:",
            ),
        ],
        "SYSTEM": [
            st.Page(
                _make_placeholder_page("Automation"),
                title="Automation",
                icon=":material/bolt:",
            ),
            st.Page(
                page_system_health,
                title="System Health",
                icon=":material/monitor_heart:",
            ),
        ],
    }

    current_page = st.navigation(pages)

    with st.sidebar:
        st.divider()
        st.caption(f"Career OS v{__version__} · Local-first")

    current_page.run()


if __name__ == "__main__":
    main()
