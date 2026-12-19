# Career OS

A personal, local-first career management and automation workspace built with Python, Node.js, and workflow automation tooling.

## Architecture & Environment

- **Runtime:** Python 3.13 (isolated in `.venv/`)
- **Automation Tooling:** Node.js 24 LTS / npm
- **Version Control:** Git (private repository)

## Setup

1. Activate the project virtual environment:
   ```powershell
   . .\.venv\Scripts\Activate.ps1
   ```
2. Verify Python and pip:
   ```powershell
   python --version
   python -m pip --version
   ```

## Security & Privacy

Sensitive files—including `.env` secrets, API keys, credentials, local databases, logs, personal resumes, and application data—are excluded from version control via `.gitignore`.
