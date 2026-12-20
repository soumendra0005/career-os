"""Smoke tests for Career OS package imports, health helper, and Streamlit AppTest."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import career_os
from career_os.config import load_config
from career_os.health import get_health_status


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


@pytest.mark.ui
def test_streamlit_app_renders_overview_and_navigation(monkeypatch, tmp_path: Path) -> None:
    """Deferred AppTest smoke check updated for native st.navigation()."""
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    app_path = Path(__file__).resolve().parents[1] / "src" / "career_os" / "app.py"
    at = AppTest.from_file(str(app_path)).run()

    assert not at.exception
    assert at.title[0].value == "Career OS"
    assert any(m.label == "Active Goals" for m in at.metric)
