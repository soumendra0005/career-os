---
description: Technical architecture guidelines for Career OS modules, storage, and future integrations.
trigger: model_decision
---

# Architecture Guidelines

- Use modular Python packages with clear separation between data layer (SQLite), business logic (services), and UI (Streamlit).
- Keep all dependencies minimal and explicitly declared in a manifest (`requirements.txt` or `pyproject.toml`).
- Use the existing `.venv` Python 3.13.9 environment; never modify global Python installations.
- Record significant technical choices in `docs/DECISIONS.md`.
- Keep future automation integrations (e.g., `n8n` via `npm`) decoupled behind clean interfaces rather than embedding them in core logic.
- Store sensitive or personal runtime data in gitignored paths (`local/`, `data/private/`, `*.db`).
