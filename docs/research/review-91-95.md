# Review 91–95 — data reliability, version lineage and verified management history

Baseline: candidate 725cb224, 81 passing Linux tests. Product development remains isolated on work/storage-ab-candidate; no main merge, no real private assets or home machine accessed.

## 91 Explicit version lineage
A new batch can reference an existing published, nonwithdrawn batch in the same scope via --previous. Registration fixes that relation alongside the source plan; conflicting reuse of a batch ID is rejected. The predecessor is rechecked at publication, including when an interrupted intake resumes. Older content remains separately verifiable; a new batch does not overwrite it. This is batch-level lineage, not complete per-asset identity, merge, or temporal semantics. Candidate notes support optional expected_version for conflict detection.

## 92 Transactional management history
Schema v2 adds predecessor and history. On v1 migration the visible legacy manifest and occurrence projection must agree; SQLite integrity is checked and migration uses a transaction. A baseline event records observed existing state without inventing past chronology. Published-batch references, note revisions and withdrawal markers commit in the same transaction as their events. A repeated withdrawal does not append an extra event. History events are sequenced and SHA-256 chained; the reducer is compared with the stored projection. Invalid history prevents reopening a v2 vault. A hash chain is not a signature, external trust anchor or proof of latestness. Pending/staged rows and other product state are not fully represented. No physical cleanup implemented.

## 93 Recovery
Backup inspection compares the snapshot's history head, projection, manifest references and original plans, in addition to existing payload checks. Legacy v1-format isolated packages remain readable; a synthetic downgrade fixture verifies this. Read-only suffix preview checks continuity against an independently supplied latest head; missing, truncated or broken history is rejected. Preview never executes old actions or activates a recovered instance. Restore rejects malformed restriction lists, lists omitting known older withdrawals, later withdrawals covering packaged batches, and redirected destination parent paths. Freshness of the supplied latest restriction list still requires independent evidence. Full product management recovery, active restore, complete immutable per-asset lineage, and physical deletion remain unfinished. Metadata for withdrawn/pending batches may remain in isolated backups. No claim of adversarial path security or OS isolation.

## 94 CI
First implementation e003a24271652da3f549072c717a231f02311347: run 49108690888, 95 tests passed in 3.768s; common CLI smoke succeeded. Review found that opening corrupted v2 history should fail closed, v1 migration should verify visible manifest plans, and restriction lists must preserve known prior withdrawals. Follow-up 03c98d7505a088e76a7fe9110cbebdeb8a166b8a: run 49108815057, job 151063581615, 101 tests passed in 6.190s, common CLI smoke passed. Total 53 old product + 28 prior storage + 20 new tests. Timing is not a controlled benchmark. History verification on open is O(history), must benchmark long histories. Tests exercise failure-injected atomicity, explicit lineage, note conflicts, withdrawal idempotency, corruption, migration refusal, legacy backup reading, readonly preview, redirected paths and CLI.

## 95 Gates
Data reliability has improved but do not label A/B ready for unique assets. Still needed: trusted independent latest-state records and physical retention/purge, all management databases and credentials policy, coherent live restore and upgrade rollback, UI, actual disk-full/power-loss, Windows/NTFS and independent-medium restore, scalability profiling. Before UI write integration preserve shared validation and advisory lock and explicit owner/private candidate boundary. Original 01–50 archival attachments remain incomplete.

Development: https://github.com/chenzihuan67/cognitive-os/commit/03c98d7505a088e76a7fe9110cbebdeb8a166b8a
CI: https://github.com/chenzihuan67/cognitive-os/actions/runs/49108815057
