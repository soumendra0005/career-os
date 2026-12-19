---
name: session-handover
description: On-demand procedure for starting and ending Career OS development sessions using docs/PROGRESS.md and local/session-handover.md.
---

# Session Handover Procedure

> **Note:** This skill is executed **on demand** when invoked by the user or agent. Do **not** assume it runs automatically.

## Start of Session

1. Read `docs/PROGRESS.md` to confirm the current phase and completed milestones.
2. Read `local/session-handover.md` if it exists.
3. Check Git branch, working tree status, and latest commit (`git branch -vv`, `git status`, `git log -1 --oneline`).
4. Identify:
   - Current approved task
   - Pending approvals
   - Active blockers
5. Do **not** repeat completed work.
6. Do **not** treat approvals from a previous session as authorization for unrelated future actions.

## End of Session

1. Overwrite `local/session-handover.md` concisely (do not accumulate large histories) with:
   - Completed tasks
   - Modified files
   - Tests/verifications performed and their exact results
   - Unresolved issues / blockers
   - Pending approvals
   - Next recommended action
2. Never write API keys, tokens, passwords, or secrets into `local/session-handover.md`.
3. Update `docs/PROGRESS.md` and `docs/DECISIONS.md` if milestones or architectural decisions changed.
