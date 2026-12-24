# n8n integration plan — superseded

[ADR-011](DECISIONS.md#adr-011-consequences) rejects n8n integration because the installed dependency tree had unresolved critical and high audit findings. The approved replacement is a [Python standard-library worker with SQLite](AUTOMATION.md).

The earlier installation and activation plan is retired. Keep the existing local installation inactive. No n8n service, credentials or workflows are required. Detailed audit evidence and package files remain in ignored local storage.
