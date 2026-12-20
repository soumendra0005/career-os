---
description: Career OS project constitution and persistent agent entry point.
---

# Career OS — Project Constitution

Career OS is a lightweight, local-first personal career management and automation workspace built with Python (`.venv`), Streamlit, and SQLite.

## Core Principles

- **Privacy & Security First:** Keep all personal data, credentials, API keys, resumes, databases, and `/local/` files out of Git and out of external transmissions unless explicitly approved.
- **Evidence Over Claims:** Never fabricate qualifications, experience, metrics, APIs, or package versions. Never claim a command, test, or automation succeeded without verifying it.
- **Human-in-the-Loop:** Always obtain explicit user approval before paid API usage, new software/dependency installation, credential changes, external transmissions of sensitive data, job application submissions, destructive operations, significant architecture changes, or unapproved Git commits/pushes.
- **Lightweight & Incremental:** Optimize for limited local RAM (~8 GB) and modest GPU VRAM (4 GB). Prefer incremental, testable changes over premature complexity.

## Cross-Agent Instructions

- Follow instructions already loaded through native discovery or earlier in the session without rereading them.
- At session initialization, read `.agents/rules/operating-rules.md` and `.agents/rules/model-and-resource-policy.md`.
- Before architecture-related work, read `.agents/rules/architecture-guidelines.md`.
- Before implementation or testing, read `.agents/rules/coding-and-testing.md`.
- Use the existing `session-handover` skill when resuming or handing off a development session.
- Keep one writer per file across Codex and Antigravity. Coordinate the handoff before switching writers.

## Key Pointers

- Rules: `.agents/rules/` (`operating-rules.md`, `model-and-resource-policy.md`, `architecture-guidelines.md`, `coding-and-testing.md`)
- Session Handover Skill: `.agents/skills/session-handover/SKILL.md` *(invoke on demand)*
- Architecture & Decisions: `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`
- Progress & Approvals: `docs/PROGRESS.md`, `docs/SECURITY_AND_APPROVALS.md`
- Private Local Context *(gitignored; read only when relevant)*: `local/career-profile.md`, `local/session-handover.md`
