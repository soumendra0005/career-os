# Architectural Decision Log (ADR)

| ID | Date | Decision | Rationale | Status |
|---|---|---|---|---|
| ADR-001 | 2026-12-19 | Project-level Python isolation via `.venv` (Python 3.13.9) | Avoids modifying `C:\Windows\System32\python`, Machine `PATH`, or global Python 3.14.8 default. | Accepted |
| ADR-002 | 2026-12-19 | Node.js 24 LTS (`24.22.3`) instead of Node.js 26 | Matches official `n8n` docs (`20.19–24.x`) and npm metadata (`>=24.0.0`). | Accepted |
| ADR-003 | 2026-12-19 | Local Git identity with GitHub no-reply email; private repo | Protects privacy and keeps commits scoped to this repository. | Accepted |
| ADR-004 | 2026-12-19 | Lightweight stack: Python + Streamlit + SQLite (no Docker/Ollama) | Fits ~8 GB usable RAM / 4 GB VRAM hardware budget; `n8n` deferred to a later phase. | Accepted |
| ADR-005 | 2026-12-19 | Separate native Antigravity config (`AGENTS.md`, `.agents/`) from `docs/` and gitignored `/local/` | Leverages native discovery and progressive disclosure while keeping private career data out of Git. | Accepted |
