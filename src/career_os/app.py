"""Career OS Streamlit application."""

from __future__ import annotations

import sqlite3
from datetime import date

import streamlit as st

from career_os import __version__
from career_os.config import load_config
from career_os.dashboard import (
    DashboardSnapshot,
    format_bytes,
    get_dashboard_snapshot,
)
from career_os.db import UnsupportedSchemaVersionError, initialize_database
from career_os.db.migrations import TASK_STATUSES
from career_os.health import database_error_message, get_health_status
from career_os.planning_page import page_goals_and_tasks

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
    "Learning": "Planned — track study goals, skill gaps, and progress locally.",
    "Portfolio": "Planned — plan, build, and document technical portfolio projects.",
    "Job Discovery": "Planned — organize role criteria and score opportunities locally.",
    "Resume Workspace": "Planned — tailor resumes truthfully against verified experience.",
    "Applications": "Planned — track application statuses, dates, and follow-ups.",
    "Interview Preparation": "Planned — practice questions, rubrics, and post-interview notes.",
    "Automation": "Deferred — future decoupled workflow integrations (e.g., n8n).",
}


def _ensure_database_ready(*, previously_present: bool = False) -> tuple[bool, str | None]:
    """Initialize the local SQLite database safely and report status."""
    config = load_config()
    try:
        if previously_present and not config.db_path.is_file():
            return False, "Database missing. Check the path in System Health before restarting."
        initialize_database(config.db_path)
        return True, None
    except (sqlite3.Error, OSError, UnsupportedSchemaVersionError, ValueError) as exc:
        return False, database_error_message(exc)


def _render_task_list(tasks: tuple, empty_message: str) -> None:
    if not tasks:
        st.caption(empty_message)
        return
    for task in tasks:
        priority_label = PRIORITY_LABELS.get(task.priority, task.priority.title())
        status_label = STATUS_LABELS.get(task.status, task.status.title())
        due_part = (
            f" · Due {date.fromisoformat(task.due_date):%d/%m/%Y}" if task.due_date else ""
        )
        st.text(f"• {task.title} ({priority_label} · {status_label}{due_part})")


def page_overview() -> None:
    """Render the database-driven Career OS command center overview."""
    config = load_config()
    db_ready = bool(st.session_state.get("db_ready", False))
    db_error = st.session_state.get("db_error")

    st.title("Career OS")
    st.caption("Local-First Career Command Center")

    if not db_ready:
        st.error(db_error or "Local SQLite database unavailable. Check System Health.")
        return
    try:
        snapshot: DashboardSnapshot = get_dashboard_snapshot(config.db_path)
    except (sqlite3.Error, OSError, UnsupportedSchemaVersionError, ValueError) as exc:
        st.error(database_error_message(exc))
        return
    st.success(f"Local workspace ready · Reference date: `{snapshot.reference_date:%d/%m/%Y}`")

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
                f"Pending tasks due from `{snapshot.reference_date:%d/%m/%Y}` (exclusive) "
                f"through `{snapshot.upcoming_end_date:%d/%m/%Y}` (inclusive)."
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
            st.caption("No tasks recorded yet. Add one in Goals & Tasks.")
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

        error = db["error"] or st.session_state.get("db_error")
        if error:
            st.error(error)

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

    db_path = load_config().db_path
    db_ready, db_error = _ensure_database_ready(
        previously_present=st.session_state.get("known_database") == db_path
    )
    if db_ready:
        st.session_state["known_database"] = db_path
    st.session_state["db_ready"] = db_ready
    st.session_state["db_error"] = db_error

    pages = {
        "WORKSPACE": [
            st.Page(page_overview, title="Overview", icon=":material/dashboard:", default=True),
            st.Page(
                page_goals_and_tasks,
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
