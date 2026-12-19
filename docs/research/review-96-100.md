# Review 96–100 — initial live storage workbench

Baseline 03c98d7, 101 tests. Additive opt-in workbench on development branch work/storage-ab-candidate; no main merge, no private host access. Enable only for disposable copy instances via dashboard --vault-research-copy. Old dashboard remains the default.

## 96–98 Implementation
Actual server-rendered UI, shared instance checks, SQLite advisory lock and candidate CLI operations. Local Host/Origin/token checks reused. Absolute local file/folder paths, stable batch IDs, optional predecessor, retry, paginated batch list and relative-path substring search, committed private batch details, escaped verified UTF-8 preview limited to 64 KiB, full-batch integrity check, whole-candidate backup with actual receipt. Backup includes all candidate scopes and management metadata; it is not restricted to the current private search. Browser verification is restricted to the private scope. Failed requests do not disclose raw path errors. No browser upload, drag and drop, arbitrary file download, active restore, physical purge or guest access. No persistent progress/receipt history; actions are synchronous and hold the dashboard action lock, so large operations can block unrelated controls. Metadata search is not integrity verification. Local loopback and token checks are not a multi-user authentication boundary.

## 99–100 Verification
066aa83: CI run 49109146532, 106 tests passed, including 5 new real HTTP groups. ad684ed: CI run 49109243690, 108 tests passed (7 new groups relative to baseline), CLI smoke passed. Added pagination, scope/backup disclosure checks and a real Chromium browser smoke script covering three viewport sizes. Overall run failed at browser dependency installation: Playwright 1.51.0 unsupported on Ubuntu 26.04. Changed CI runner only to Ubuntu 24.04 at 5e4fd9cf2fc0ecd45f70e7b723ad4bf2ea483c7d. Latest observed CI state:
Runner 24.04 retry: completed, conclusion=success
Set up job: success
Run actions/checkout@v4: success
Run actions/setup-python@v5: success
Complete product and candidate suite: success
Common CLI smoke test with disposable instance: success
Install browser test dependencies (CI only): success
Live browser workbench smoke: success
Post Run actions/setup-python@v5: success
Post Run actions/checkout@v4: success
Complete job: success

2026-12-13T12:26:17.9684563Z Ran 108 tests in 7.594s
2026-12-13T12:26:17.9684810Z OK
2026-12-13T12:26:56.7702571Z Chromium 1440x900: intake, preview, verification, search, backup, responsive width PASS
2026-12-13T12:26:57.2487424Z Chromium 768x1024: intake, preview, verification, search, backup, responsive width PASS
2026-12-13T12:26:57.7160327Z Chromium 390x844: intake, preview, verification, search, backup, responsive width PASS

Do not count a browser run without actual successful log evidence. The current UI is the first live candidate, not a fully designed or production-ready workbench. UI usability and accessibility, asynchronous durable import/backup progress, native file selection, drag/drop, classification and media preview still need work. Physical-media recovery, Windows, full management state recovery, performance and unique-data release gates remain unchanged. Original 01–50 attachment archive incomplete.

Development: https://github.com/chenzihuan67/cognitive-os/commit/5e4fd9cf2fc0ecd45f70e7b723ad4bf2ea483c7d
CI: https://github.com/chenzihuan67/cognitive-os/actions/runs/49109313084
