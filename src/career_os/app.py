"""Minimal Streamlit entry point for Career OS (Phase 3.1 scaffold)."""

from __future__ import annotations

import streamlit as st

from career_os import __version__
from career_os.config import load_config
from career_os.health import get_health_status

NAV_ITEMS = (
    "Overview",
    "Goals & Tasks",
    "Learning",
    "Portfolio",
    "Job Discovery",
    "Resume Workspace",
    "Applications",
    "Interview Preparation",
    "Automation",
    "System Health",
)

PLANNED_MODULES: dict[str, str] = {
    "Goals & Tasks": "Planned for Phase 3.4 — task and goal management backed by SQLite.",
    "Learning": "Planned — track study goals, skill gaps, and progress locally.",
    "Portfolio": "Planned — plan, build, and document technical portfolio projects.",
    "Job Discovery": "Planned — organize role criteria and score opportunities locally.",
    "Resume Workspace": "Planned — tailor resumes truthfully against verified experience.",
    "Applications": "Planned — track application statuses, dates, and follow-ups.",
    "Interview Preparation": "Planned — practice questions, rubrics, and notes.",
    "Automation": "Deferred — future decoupled workflow integrations (e.g., n8n).",
}


def render_overview() -> None:
    """Render the Overview page with honest empty states."""
    st.header("Overview")
    st.write(
        "Welcome to **Career OS**, a lightweight, local-first personal career "
        "management workspace."
    )
    st.info(
        "Phase 3.1 application scaffold is running. SQLite persistence "
        "(Phase 3.2) and task/goal management (Phase 3.4) are not yet implemented."
    )
    st.subheader("Workspace Summary")
    st.caption(
        "No metrics are displayed yet because local database tables have not been initialized."
    )


def render_system_health() -> None:
    """Render factual runtime and storage path health information."""
    st.header("System Health")
    config = load_config()
    status = get_health_status(config)

    col1, col2, col3 = st.columns(3)
    col1.metric("App Version", status["app_version"])
    col2.metric("Python", status["python_version"])
    col3.metric("Streamlit", status["streamlit_version"])

    st.subheader("Runtime Details")
    st.write(f"**Platform:** `{status['platform']}`")
    st.write(
        "**Database Initialized:** "
        + ("Yes" if status["database_initialized"] else "No (deferred to Phase 3.2)")
    )

    st.subheader("Configured Local Paths")
    paths = status["paths"]
    for label, path_key, exists_key in (
        ("Local Directory", "local_dir", "local_dir_exists"),
        ("Data Directory", "data_dir", "data_dir_exists"),
        ("Logs Directory", "logs_dir", "logs_dir_exists"),
        ("SQLite Database Path", "db_path", "db_exists"),
    ):
        state = "exists" if paths[exists_key] else "not created yet"
        st.write(f"- **{label}:** `{paths[path_key]}` ({state})")


def render_planned_module(name: str) -> None:
    """Render a clearly labeled placeholder for an unimplemented module."""
    st.header(name)
    st.warning("Not yet implemented.")
    st.write(PLANNED_MODULES[name])


def main() -> None:
    """Configure and render the Career OS Streamlit application."""
    st.set_page_config(page_title="Career OS", layout="wide")
    st.title("Career OS")

    with st.sidebar:
        st.header("Navigation")
        selected = st.radio("Go to", NAV_ITEMS, index=0, label_visibility="collapsed")
        st.divider()
        st.caption(f"Career OS v{__version__} · Local-first")

    if selected == "Overview":
        render_overview()
    elif selected == "System Health":
        render_system_health()
    else:
        render_planned_module(selected)


if __name__ == "__main__":
    main()
