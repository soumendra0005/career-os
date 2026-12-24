---
description: Hardware budget, model quota discipline, and resource optimization policy for Career OS.
trigger: always_on
---

# Model and Resource Policy

## Hardware & Runtime Constraints

- Target machine: ~8 GB usable RAM and 4 GB GPU VRAM.
- Prefer lightweight local services: Python 3.13 (`.venv`), Streamlit, and SQLite.
- Do **not** install Docker or Ollama.
- Keep n8n inactive under ADR-011. See `docs/DECISIONS.md` for the approved stack.
- Avoid unnecessary background daemons and heavy dependencies.

## Model & Quota Optimization

- Load mandatory rules and task-relevant context only. Reuse current context, inspect changes first and expand searches only when needed. Reference authoritative documents instead of copying them.
- Match reasoning effort to complexity and risk. Prefer incremental edits and targeted checks during development. Run required regression and acceptance checks before completion.
- Keep routine reports concise. Preserve necessary diagnostic evidence in ignored local storage, sanitize it and retrieve it only when needed.
- Never trade security, privacy, approval requirements, correctness or required verification for token savings.
- Do **not** introduce paid API services without explicit user approval.
- Prefer free, open-source tools and local deterministic Python scripts over unnecessary LLM calls.
- Load `local/career-profile.md` only when the task requires private career context.
