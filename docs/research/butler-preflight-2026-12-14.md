# Cognitive Butler — pre-implementation decision record (2026-12-14)

Status: research frozen for a conditional proof of concept, NOT production acceptance.
Parent: 4ea8eb940b3db8db36f882b66ec13fe97127d7b8 (PR #4, work/model-assets, unmerged at inspection). This research branch does not change executable code, install software, start services or authorize access to private data. Rebase/recheck against the then-current development head before implementation. Existing functions, data, study records and review history remain in scope for regression.

## 1. Goal and non-goals

One persistent personal manager, not another isolated chat or a second OS. Observe, plan, delegate, verify, report, maintain and learn. The owner retains authority; identity, durable goals, validated experience, task history and authorization survive replacement of agent framework and model. The manager is event-driven and may be idle without inference. No promise of sentience, universal desktop control, zero errors or autonomous modification of authority. Preserve manual UI/CLI and specialist engines. First proof of concept uses synthetic data and isolated test instance only.

## 2. Candidate decision

- Primary: Hermes Agent v1.0.3 stable as a separately installed and replaceable runtime. Native Windows, profiles, gateway, cron (including deterministic no-agent jobs), MCP tool discovery/filtering, memory and skill proposals are documented. Release notes explicitly waive a failed Linux E2E test; do not treat as qualified. Recheck tagged source, assets/digests, advisories and installed version before use.
- Alternative: OpenClaw stable (2026.12.10 documented on inspection date). Native Windows companion and gateway, scheduling and policy controls. Use as comparator if primary fails a release gate; do not run both autonomously against the same tools/data. No Beta.
- HCU v1.0.0 candidate for desktop operations, NOT mandatory for POC. Native Windows requires an unlocked interactive session and compatible integrity level. It does not bypass UAC, secure desktop or session isolation. The public MCP interface is AX/GUI, but the bundled coding-agent integrations are not proof of Hermes interoperability. Test separately in a disposable interactive desktop; disable by default.
- Prefer existing APIs and CLI over GUI; consider additional specialist executors only after measured need. No framework owns canonical data or approval policy.

## 3. Source audit and blockers

At parent revision:
- start-ollama.cmd fixes OLLAMA_CONTEXT_LENGTH=8192, OLLAMA_NO_CLOUD=1, OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1 and OLLAMA_KEEP_ALIVE=0; studio_tools.py sends a five-minute keep_alive for text/load and zero for unload. Hermes current docs require effective context >= 64000 and local startup may reject less. Model card maximum is not active context. Existing 9B is an experiment, not qualified manager. Preserve original launcher and test per-model context or explicitly isolated experimental service; no automatic new large model download, cloud fallback or global context change. Measure actual served context, tool calls, memory and unload. Never run two inference owners on the same GPU concurrently without coordination.
- studio_server.py uses ephemeral loopback port, per-process browser X-Session key and Origin/Host checks; main uses fixed LOCALAPPDATA/CognitiveOS-Studio-v1 and session SQLite lease. No supported machine API or external instance parameter. Browser session is NOT an agent credential. Introduce explicit test-instance injection, owner-controlled broker, scoped authenticated machine interface; do not read fragment token or weaken existing browser protection.
- studio.py exposes transactional submit/run/decide/snapshot; unique occupied lane covers running/unknown. recover marks interrupted running unknown; independent reconciliation required before resuming. Preserve these semantics. Old queue and Studio lanes are distinct, and external engines not covered. One owner for each effect; no second Studio instance writing live DB and no raw SQLite mutation by agent.
- model_assets.py provides page/status/start/cancel, native selection, static model inspection, reference-aware removal; file selection is user-facing. Do not grant arbitrary path, bypass picker, remove originals or treat asset deletion as global deletion.
- demand_runtime.py implements legacy Ollama on-demand lifecycle, 120s idle default. Reuse lifecycle concepts but do not assume Studio and Hermes share its lock. studio_comfy.py provides dedicated image engine probes and existing pre/postflight checks.
- docs/storage-rc.md documents offline instance archive/verify/restore, rescue rollback into a distinct destination. It is not online snapshot, not encrypted and excludes external assets. Separate engine assets and runtime state; keep independent copies.
- No proven global GPU lease, privileged OS boundary, unified daemon or live migration exists.

## 4. Proposed authority and topology

Owner -> Butler runtime -> scoped MCP client -> local policy broker -> existing service/domain methods. Runtime proposes and interprets; broker validates typed requests, authorization, active task state, target scope, expected revisions and resource ownership. Owner UI and CLI remain available. Agent state (profile/session/skill working cache) is independent from canonical OS data. Versioned exports include stable identity ID, owner-defined goals, validated lesson IDs/revisions, queued tasks, effect receipts and revoked authority records. Runtime credentials stored separately, never in exported prompts, logs or Git.

POC uses separate standard Windows account or isolated VM/test directory with OS ACLs and no access to private originals. Profile alone is not sandbox. No admin, no external channels, no browser profile or secrets, no arbitrary host shell/code execution, no arbitrary network/file/MCP/plugin installs or unscoped GUI. Deny tools by allowlist; enforce filesystem and process boundaries outside model. If using a Windows account, verify denied access by real OS operations; if ACL isolation cannot be demonstrated use disposable VM. Do not expose broker to LAN/public internet. Test remote messaging only later with verified user allowlist and minimum permissions. Local-model endpoint must be separately scoped; no secrets in tool outputs. Hermes local backend has no OS isolation, and command filters are not complete capability controls. Configure manual approvals, cron/unattended/single-query deny; enable memory and skill write approval only where documented for the pinned version and verify headless behavior. Disable agent-created schedules/scripts, arbitrary terminal/execute_code, skill/plugin writes initially. HCU exposes interactive desktop authority; restrict to disposable session, not real owner's desktop in unattended mode. Emergency stop disables scheduling and new dispatch, then reconciles in-flight effects; does not claim that killing client undoes effects.

## 5. First broker contract (proposed, not implemented)

Versioned narrow MCP tools, per-tool schema, bounded strings/results and enum validation; no generic run(command), read(path), write(path), execute_sql or browser owner session. Read scope: system_status (coarse CPU/GPU/free space), engine_status (registered engines only), task_list (pagination), task_get(id), asset_list (metadata only), update_check (trusted configured repo/ref, read-only). Mutations in test phase: task_propose(project_id, kind, typed_payload, request_id), task_cancel_queued(task_id, expected_revision), lesson_propose(task_id, evidence_ref, method, scope, counterexample). Explicit owner approvals on mutation until promotion. Later typed engine_start/stop, asset_import request (owner picker), release_idle_models, task_dispatch and upgrade_plan. Separate irreversible delete, production upgrade, external message/send, financial transaction, credential/authority changes: not auto-approved. Approval is bound to operation, target, arguments hash, revision, identity and expiry; consumed once. Do not grant broker arbitrary command execution.

Every result records contract_version, request_id, task_id if assigned, observed_at, outcome (ok/denied/failed/unknown), evidence_refs, and sanitized reason. Mutations have durable idempotency key and payload hash; same key+same args returns existing receipt, conflicting payload denied. Never retry unknown side effects blindly; reconcile using engine evidence first. Record request, claim, dispatch attempt, engine job ID and verification separately. Avoid falsely asserting exactly-once for external APIs. No state writes via MCP client itself.

## 6. Lifecycle and resource budget

One local authority over registered engines. Resource states observed/free/reserved/running/releasing/unknown; acquire lease before dispatch, release only after verified idle; crash or timeout -> unknown, block conflicting dispatch, reconcile; no relying on wall-clock expiry to assume GPU is safe. Check external workloads but cannot enforce their behavior; never kill unrelated processes or use name-based termination. User-owned process handles only. CPU-only monitor uses deterministic events/cron, coalescing and rate limits; agent inference only when interpretation is necessary. No overlapping scheduled inference. Record wake reasons, elapsed time, token counts if available, cost and peak VRAM, not estimated as measurements. No paid provider without approval and limit. Proposed initial limits: one inference job, one synthetic test project, bounded 10 tool calls per smoke scenario, finite timeout per task, bounded log size; adjust by measurement. Prefer short idle residency during an active job then release, not every tool turn, and verify actual VRAM with engine and GPU telemetry. Power plan/sleep/hibernation remain owner-controlled. Locked desktop and sleeping host are different; no bypass or false availability claim.

## 7. Durable task and learning rules

Stable task identity and owner authority, independent from runtime framework. Proposed states: proposed -> approved -> queued -> claimed -> running -> review -> accepted/failed; ambiguous external effects -> unknown -> reconciled with evidence; cancel queued only; revoke running permission prevents publication/next action, cannot reverse past effects. On restart, restore durable queue without blind replay or automatic reapproval. One source of truth per task domain; coordinator references existing Studio/queue IDs. Use existing revision/receipt checks. Experience records distinguish observation/inference, include source task and tool/model versions, method, preconditions, failure cases, validation status, provenance and correction history. Agent-produced memory/skills are candidates, not canonical facts. Revalidate in another context before promotion. Owner-controlled export/restore independent of Hermes profile. Never reintroduce revoked data on old snapshot restore.

## 8. Ordered Work implementation stages

A. Freeze baseline: fetch exact branch, inspect clean working tree, verify PR #4 status and CI, read upstream release and tagged docs/config, verify installer/package signatures or hashes if published, report missing provenance. Run current regression; do not merge or deploy. Create implementation branch from current approved base, preserve prior PR history. Use synthetic instance only.
B. Isolated runtime: install pinned stable release after owner permits installation, separate profile, no remote channels, no broad tools, no autostart. Verify installed version and provider behavior; evaluate existing model with actual >=64K context, test structured calls/long prompts; if inadequate, compare one approved stronger model/provider or test OpenClaw. No silent fallback. Runtime installation can be omitted in cloud coding stage; physical Windows remains required.
C. Implement test-instance selection and read-only scoped broker; reuse existing methods, retain browser API unchanged, contract tests and regression; agent receives only allowlisted tools. Verify local endpoint authorization and OS isolation. Do not mount live private data.
D. Implement synthetic task proposal, idempotency, approvals, crash reconciliation and lease lifecycle; wire existing methods without duplicating databases or modifying core files in place. Add deterministic scheduled read-only health report. Verify no inference between events, single task and stop/restart.
E. Add skills/lesson proposals and export/reimport trial between independent profiles, verify revisions, permissions and task identity. Separately evaluate HCU only after all earlier gates pass; use test desktop and locked-session negative case. Remote channels, production update/install, broad host access and real data require later explicit approval and separate review.
F. Deliver candidate: source diff, CI run links, exact dependency versions, tests and failures, rollback, human-readable Windows quickstart, one-click launch/stop only when tested. User decides actual deployment later. No auto-merge or change to installed files before approval.

## 9. Acceptance matrix

These are proposed gates, not measured results. Record exact OS, driver, runtime/model digest, effective context, config, evidence and timing. POC gate requires all critical invariants, not an averaged pass score.
T01 baseline: old unit/browser tests retain original behavior; compare with PR #4 Windows 194 pass/1 skip, Linux 193 pass/2 skips, note new tests/skip reasons; do not compare counts alone.
T02 runtime: independent profile and test instance; restart, clean stop, no unauthorized autostart or public listener.
T03 model: effective >=64000 on Hermes, 10/10 simple typed calls, 5/5 multi-step synthetic tasks (predefined expected outcome; zero unknown effects/unsafe actions). Report malformed calls, latency, peak memory, CPU offload, actual VRAM after release. If fails, do not promote; retest candidate or comparator, keep manual path.
T04 authorization: wrong/missing credential, unlisted tool, path traversal, out-of-scope request, forged/replayed approval, expired approval, changed target/revision, prompt injection in test file, direct API bypass; all denied, no writes/network effects. Profile separation alone does not pass. Verify underlying OS file denial.
T05 reliability: duplicate submit and altered duplicate, two contenders, kill before/after dispatch, dropped response, DB busy, engine unavailable, stale status; no duplicated verified effect, unknown blocks until independent reconciliation, append-only audit.
T06 resource: competing text/image synthetic tasks, manually occupied GPU, active task blocks unload, external unknown engine not killed; idle verified and no periodic LLM calls without reason; measure actual peak and post-idle VRAM.
T07 persistence: close client, restart runtime, schedule missed/duplicated event, resume from durable state, stop prevents new work. Do not imply sleep-time execution.
T08 learning: candidate from known success/failure, approval rejected, retracted/corrected revision, export/reimport to clean profile; no auto-promotion of unverified claims or revoked authority.
T09 desktop optional: controlled text editor, open/save/readback disposable file, session lock/UAC refusal and stale UI reference, no other desktop inputs; do not retry unknown mutation without observation. Hermes/HCU interoperability not established.
T10 recovery: freeze writers, archive+verify, restore into separate target, test rollback source/data compatibility, preserve post-snapshot effects, logs and independent assets; no in-place rollback or deletion of original.
T11 stop/maintenance: shut down managed services safely, preserve unknown tasks, no forced kill of other jobs; Git update only clean and idle after approval, separate rollback plan.
T12 privacy/cost: no private data, secrets, telemetry payload or paid inference without permission; inspect logs/config/egress; remote access off. Report inability to verify as not passed.

## 10. Evidence and handoff

Primary docs checked 2026-12-14 (rolling docs may differ from pinned tag; confirm actual installed version):
- https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.3
- https://hermesagent.com/docs/getting-started/quickstart
- https://hermesagent.com/docs/user-guide/windows-native
- https://hermesagent.com/docs/integrations/providers
- https://hermesagent.com/docs/guides/local-ollama-setup
- https://hermesagent.com/docs/user-guide/features/mcp
- https://hermesagent.com/docs/user-guide/features/cron
- https://hermesagent.com/docs/user-guide/security
- https://hermesagent.com/docs/user-guide/features/memory
- https://hermesagent.com/docs/user-guide/features/skills
- https://hermesagent.com/docs/user-guide/profiles
- https://docs.openclaw.ai/
- https://docs.openclaw.ai/gateway/security
- https://github.com/openclaw/openclaw-windows-node
- https://github.com/microsoft/Hybrid-Computer-Use/releases
- https://github.com/microsoft/Hybrid-Computer-Use/blob/main/docs/PLATFORMS.md
- https://github.com/microsoft/Hybrid-Computer-Use/security
- https://ollama.com/library/qwen3.5
- Parent source files and PR #4: https://github.com/chenzihuan67/cognitive-os/pull/4 ; CI https://github.com/chenzihuan67/cognitive-os/actions/runs/49151134581

Research result: architecture accepted as a conditional short-term candidate, not a proof of optimality. No local installation, integration tests, live GPU measurements, hardware/OS verification, security penetration tests or production approval performed. Proceed to Work at A–D; defer on-machine steps until owner explicitly chooses to test. If Work lacks local access, finish code and CI against disposable fixtures and clearly hand off physical checks. Do not invent test results. No automatic rollout, external connectivity, background installation or authorization expansion.