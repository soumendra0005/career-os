---
description: Hardware budget, model quota discipline, and resource optimization policy for Career OS.
trigger: always_on
---

# Model and Resource Policy

## Hardware & Runtime Constraints

- Target machine: ~8 GB usable RAM and 4 GB GPU VRAM.
- Prefer lightweight local services: Python 3.13 (`.venv`), Streamlit, and SQLite.
- Do **not** install Docker or Ollama.
- Defer `n8n` (via `npm`) to a later phase after core modules are stable.
- Avoid unnecessary background daemons and heavy dependencies.

## Model & Quota Optimization

- Assume finite model quotas; keep rule files concise and rely on progressive disclosure for skills.
- Do **not** introduce paid API services without explicit user approval.
- Prefer free, open-source tools and local deterministic Python scripts over unnecessary LLM calls.
- Load `local/career-profile.md` only when the task requires private career context.
