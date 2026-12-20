# Phase 3.5 verification

## Foundation readiness complete

The user confirmed a successful local Windows run with the revised measurement script, PowerShell 7.6.10, the project virtual environment and a fresh isolated SQLite workspace.

| Measurement | Observed result |
|---|---|
| Launch to first healthy HTTP response | 2.0713382 seconds |
| Listener and both HTTP GET requests | `127.0.0.1`, HTTP 200 each |
| Isolated database | Created successfully |
| Server process tree | 3 processes |
| Working set | 87.5703125 MiB |
| Private memory | 61.05859375 MiB |
| CPU utilization | 0.0188176283% of machine capacity |
| Idle CPU sample duration | 5.1896152 seconds |
| Shutdown | Exit code 0, clean shutdown and port release verified |

This single idle run characterizes the tested machine and isolated workspace. Startup ends at HTTP readiness, before any browser rendering measurement. Memory is a snapshot at the end of sampling. These results do not establish peak usage, sustained load capacity or performance with a populated career database.

The user verified PowerShell 7.6.10 and reported that `scripts/test-ui.ps1` passed locally with **1 passed, 2 deselected in 3.53 seconds**. Bare-mode ScriptRunContext warnings were nonblocking.

The original measurement script let a one-second HTTP timeout escape during imports. Its cleanup interrupted Python with KeyboardInterrupt (exit -1073741510). The revised script passed syntax, simulated failure and resource calculation checks before the successful live run.

## Results on the managed Windows workspace

The baseline was `b40540d`. The core suite passed 36 tests in 2.87 seconds, with one UI test deselected. The slowest call was the exclusive-lock check at 0.30 seconds. The isolated restore took 0.14 seconds.

- The restore test backed up a temporary database while another connection held an uncommitted edit. It restored to a new file, checked integrity, schema version, foreign keys, one goal, two tasks and their exact contents, then verified independent edits.
- Missing, inaccessible, exclusively locked, invalid, unrelated, incomplete and newer databases were exercised. Overview suppresses metrics on errors. The core page checks capture calls to mocked Streamlit components against real temporary SQLite data.
- The single AppTest attempt hit the external 30-second cutoff. At 18 seconds the stack showed `LocalScriptRunner` creating an asyncio event loop, blocked in `_fallback_socketpair` → `socket.accept` before Overview ran. The separate server probe showed the same Windows asyncio stack at 10 seconds. No healthy response arrived within 12 seconds. The probe forcibly stopped its own process tree after a four-second shutdown grace period. No Python process remained.
- The sandbox traces are consistent with restricted loopback communication. The cause remains unconfirmed. Both checks subsequently passed locally.
- The existing configuration specifies loopback, XSRF protection, disabled telemetry and the dark theme. Git ignores local workspaces, databases, sidecars, secrets and diagnostic logs. No dependencies or schema definitions changed.

## Reproduce in PowerShell 7

Run from the repository root. Both scripts use the existing virtual environment and unique workspaces under ignored `local/`. Use a normal local shell with no additional privileges.

```powershell
.\scripts\test-ui.ps1
.\scripts\measure-startup.ps1 -StartupTimeoutSeconds 60 -SettleSeconds 30
```

The first command runs only the UI test under a 30-second process deadline. It exercises the main Overview entry point and the callable Goals & Tasks and System Health pages. It checks validation, calendar persistence, rerun duplicates, an updated count and the unavailable-workspace error. AppTest switches by file path, so the two callable pages run directly.

For the second command, open the printed loopback URL when ready. Refresh once, confirm the sidebar opens all three pages, then leave Overview idle before the 30-second settling period ends. The script checks listener ownership, two HTTP responses and a five-second idle sample, requests normal shutdown and checks port release. A forced stop is a failed shutdown check. If port 18535 is busy, pass an unused port via `-Port`.

Startup measures launch to first healthy HTTP response. The default 60-second deadline includes requests capped at two seconds and 300 ms polling pauses. A diagnostic Python stack dump after ten seconds does not terminate startup. Check the printed workspace for server.out and server.err. A premature exit is reported separately from a probe failure or cleanup interruption.

Memory sums the launched process and descendants in MiB and may count shared pages more than once. CPU uses the difference in cumulative processor seconds divided by elapsed seconds and logical processor count. Changed process identities invalidate the sample. Browser memory is excluded. If DatabaseCreated is false, the sample covers only the server shell.

## Remaining technical debt

- Multi-window edits still use last-write-wins. Keep a single writer per record.
- Startup checks version and required columns. Full integrity and relationship checks remain part of recovery verification.
- A new session cannot distinguish a missing workspace from first use. Verify the configured root before starting after a move.
- The test and measurement scripts leave isolated evidence under ignored local storage. No automated retention policy is enabled.
