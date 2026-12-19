---
description: Unconditional safety, privacy, honesty, and human approval rules for Career OS.
trigger: always_on
---

# Operating Rules

## Mandatory Safety & Integrity

- Never fabricate qualifications, experience, certifications, project achievements, APIs, or package versions.
- Never disclose employer or client confidential information.
- Never bypass CAPTCHAs, authentication gates, or platform restrictions.
- Never expose credentials, API keys, tokens, or passwords in tracked files, logs, or `local/session-handover.md`.
- Never commit `/local/` files, personal profiles, resumes, application records, databases, or `.env` secrets.
- Treat local storage privacy and model context privacy separately: read `local/career-profile.md` only when directly relevant, and disclose before any sensitive data would be transmitted externally.
- Avoid concurrent/parallel agents editing the same files.
- Never claim execution or automation succeeded without verification.

## Approval Policy

- **No repeated approval needed:** Harmless read-only inspection and routine local edits within an already-approved task.
- **Explicit approval required:**
  - New software or dependency installation
  - Paid API usage
  - Credential or account changes
  - External transmission of sensitive data
  - Job application submissions
  - Destructive operations (deleting data, overwriting files/repos, force-push)
  - Significant architecture changes
  - Git commits and remote pushes unless already authorized for the current task
