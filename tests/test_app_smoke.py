"""Smoke tests for Career OS package imports, health helper, and Streamlit AppTest."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import career_os
from career_os.config import load_config
from career_os.health import get_health_status
from career_os.planning import Planner


def test_package_import_and_version() -> None:
    assert isinstance(career_os.__version__, str)
    assert career_os.__version__ != ""


def test_health_status_is_read_only(tmp_path: Path) -> None:
    config = load_config(project_root=tmp_path)
    status = get_health_status(config)

    assert status["app_name"] == "Career OS"
    assert status["app_version"] == career_os.__version__
    assert status["database_initialized"] is False
    assert status["paths"]["data_dir_exists"] is False
    assert not config.local_dir.exists()


def _render_planner():
    import streamlit as st
    from career_os.planning_page import page_goals_and_tasks

    st.session_state.db_ready = True
    page_goals_and_tasks()


def _render_health():
    from career_os.app import page_system_health

    page_system_health()


@pytest.mark.ui
def test_streamlit_app_renders_overview_and_navigation(monkeypatch, tmp_path: Path) -> None:
    """Exercise the entry point and callable pages in one isolated workspace."""
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    app_path = Path(__file__).resolve().parents[1] / "src" / "career_os" / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=6).run()

    assert not at.exception
    assert at.title[0].value == "Career OS"
    assert any(m.label == "Active Goals" for m in at.metric)
    config = load_config()
    assert config.db_path.is_relative_to(tmp_path.resolve())
    planner = Planner(config.db_path)

    page = AppTest.from_function(_render_planner, default_timeout=6).run()
    assert not page.exception and page.title[0].value == "Goals & Tasks"
    assert page.date_input[0].value is None
    page.button[0].click().run()
    assert page.error and not planner.list_goals()
    page.text_input[0].set_value("Calendar")
    page.date_input[0].set_value(date(2027, 1, 31))
    page.button[0].click().run()
    assert not page.exception and page.success
    page.run()
    assert [g["target_date"] for g in planner.list_goals()] == ["2027-01-31"]
    page.radio[0].set_value("task").run()
    assert not page.exception and page.button[0].label == "Create task"
    at.run()
    assert any(m.label == "Active Goals" and m.value == "1" for m in at.metric)
    health = AppTest.from_function(_render_health, default_timeout=6).run()
    assert not health.exception and health.title[0].value == "System Health"
    assert any(m.label == "Initialization" and m.value == "Initialized" for m in health.metric)

    unavailable = tmp_path / "blocked"
    unavailable.write_text("file, not a directory")
    monkeypatch.setenv("CAREER_OS_ROOT", str(unavailable))
    at.run()
    assert not at.exception and at.error and not at.metric
