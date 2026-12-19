# Security, Privacy, and Human Approval Policy

## Data Classification

- **Tracked (Sanitized):** Project constitution, rules, skills, architecture/decision/progress docs, source code, tests, dependency manifests.
- **Strictly Local (Gitignored):** Private career profile (`/local/career-profile.md`), session handover state (`/local/session-handover.md`), credentials (`.env`, keys, tokens), SQLite databases (`*.db`), logs (`logs/`), resumes, and application records.

## Privacy Separation

- Git exclusion protects version control; it does **not** automatically prevent files from entering model context if read.
- Read `/local/career-profile.md` only when directly needed for the task.
- Disclose any external transmission before sending sensitive data outside the local machine.

## Human Approval Matrix

| Action Category | Approval Required? |
|---|---|
| Harmless read-only inspection | No |
| Routine local edits within an approved task | No |
| New software or dependency installation | **Yes** |
| Paid API usage | **Yes** |
| Credential or account changes | **Yes** |
| External transmission of sensitive data | **Yes** |
| Job application submissions | **Yes** |
| Destructive operations (delete/overwrite/force-push) | **Yes** |
| Significant architecture changes | **Yes** |
| Git commits and remote pushes (unless already authorized) | **Yes** |
