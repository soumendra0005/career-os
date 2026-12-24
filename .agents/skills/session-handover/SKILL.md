---
name: session-handover
description: On-demand procedure for starting and ending Career OS development sessions using docs/PROGRESS.md and local/session-handover.md.
---

# Session Handover Procedure

> **Note:** This skill is executed **on demand** when invoked by the user or agent. Do **not** assume it runs automatically.

## Start of Session

1. Review the current phase and relevant milestones in `docs/PROGRESS.md`. Reuse already loaded, current context and check only changed sections.
2. Consult `local/session-handover.md` if present. Resolve discrepancies against the current user instructions, approved decisions and working tree.
3. Check Git branch, working tree status, and latest commit (`git branch -vv`, `git status`, `git log -1 --oneline`).
4. Identify:
   - Current approved task
   - Pending approvals
   - Active blockers
5. Do **not** repeat completed work.
6. Do **not** treat approvals from a previous session as authorization for unrelated future actions.

## End of Session

1. Replace `local/session-handover.md` with a compact snapshot. Include the Git baseline, current state and affected files, key decisions or references, exact verification results, blockers, pending approvals and next action. Omit superseded history.
2. Link to relevant documentation or sanitized local diagnostics when useful. Never include private record contents, credentials, keys, tokens or passwords.
3. Update `docs/PROGRESS.md` for changed milestones and `docs/DECISIONS.md` for changed architectural decisions.
