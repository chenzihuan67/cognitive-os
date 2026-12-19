# Cognitive OS · Review 86–90 (partial engineering candidate)

Baseline: product 6c07e30, research 510e62a. This round moves the A/B research module towards the existing private-instance entry point. No private instance, unique data, or home host was accessed.

## 86 — Instance binding
The previous candidate is unchanged byte for byte (blob 28e7611). Its new CLI wrapper uses existing state_database, check_instance and check_run. Those three baseline files were recovered into the test directory and their Git blob IDs independently matched the remote originals. The wrapper uses a fixed vault-candidate directory and separate SQLite advisory lock under validated private state; a copy-only flag is required. This is not an OS sandbox or proof the supplied instance is disposable; use synthetic inputs only. Direct module callers are not subject to the wrapper lock. No project/visitor authorization is implemented.

## 87 — Entry point
Standalone `python -m cognitive_os.vault_cli INSTANCE --research-copy OPERATION` supports ingest BATCH SOURCE, search RELATIVE_PATH, verify BATCH, backup DESTINATION and status. Import uses only the owner-private candidate scope; search reports metadata only, ingest reports verified content but not an independent backup, backup explicitly reports isolated-review-only and no independent-medium verification. Backup must be outside instance and checkout; it must be a new directory. Existing files are not changed. An additive delegation into the common CLI is prepared for full-checkout testing; no dashboard write route or visitor support. The standalone entry point is actually tested; the common CLI is not yet validated.

## 88 — Recovery boundary
Keep Review 81–85 portable snapshot and isolated recovery contract. No complete management-history replay, current permission restoration, active restore, or physical-media verification was added. Do not activate restored snapshots or resume old tasks automatically. New CLI can produce isolated packages; direct prior candidate tests cover inspection and restoration. No claim of production upgrade readiness.

## 89 — Evidence
28 tests passed locally (20 relocated candidate tests and 8 actual subprocess/instance integration tests). First run had one module-name error in a fault-injection mock after relocation; corrected target and reran all 28 with ResourceWarning promoted to error. Tests cover explicit copy confirmation, invalid instance, registered path overlap, backup overlap, advisory lock from a second process, ingest/search/verify/backup/status, unchanged synthetic legacy job DB bytes and redirected config rejection. Baseline module blob IDs: check_instance.py fde4ab7, private_state.py 7fd63a2, policy.py 0333013. Container cannot resolve github.com; full product checkout and original 53-test regression remain unverified. No Windows or real hardware test. Elapsed time is not performance evidence.

## 90 — Release gate
Separate development candidate only. Preserve all existing product code and data, do not merge or install. Common CLI, dashboard, full history replay, existing full suite and migration, Windows/NTFS/real media recovery, and release packaging remain gates. Early Review 01–50 attachments remain incompletely archived. No assertion of completion of all Review 86–90 goals.

Local reproduction from this partial test directory: `python -W error::ResourceWarning -m unittest -v` (Python 3.13, Linux). This is not a complete product checkout.

## Follow-up — confirmed full-checkout CI

After the local partial-checkout report, the candidate was committed to a separate development branch `work/storage-ab-candidate`. The additive main CLI delegation is included in commit `4b40963`; CI commit `725cb224805e8c990d7498100b225c9045a0f549` ran the complete product and candidate suite on GitHub-hosted Linux (Python 3.13). [Run 49108215560](https://github.com/chenzihuan67/cognitive-os/actions/runs/49108215560), job 151061674852, completed successfully. The raw log reports **81 tests in 4.552s, OK**. The common CLI smoke test (check, ingest, verify, backup on synthetic data) also succeeded. This supersedes the earlier unverified full-checkout/main-CLI status above; the local 28-test evidence is unchanged. No actual Windows, independent-media, complete management-history replay, dashboard, active restore, or home-instance acceptance. No merge or production release.
