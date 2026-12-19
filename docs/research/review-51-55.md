# Cognitive OS — Review 51–55
2026-12-13 · design supplement, not implementation acceptance

Baseline: [Architecture v1.0](review-46-50-architecture-v1.0.md), product commit 6c07e30. The existing public branch remains unchanged. This round examines the user-facing workbench and execution subsystem, not the identity or learning algorithm. All examples and resource quantities are synthetic.

## 51 — Interaction model

Compare the documented UI and architecture of Open WebUI (chat, project folders, configurable model presets), ComfyUI (native graph, queue and history), Dify (node-level inspection, workflow releases), n8n (triggers and execution history), LiteLLM (deployments and groups), Temporal (durable workflow/activity distinction), Ray (logical resource admission). See references below. These are capabilities described by upstream; no installation, runtime interoperability test, usability study or comparative performance benchmark was performed.

Decision: a project-centric personal workbench plus a universal quick-action input, global search and durable task inbox. Do not make chat history the project database. Do not reproduce specialist editors: open them as native applications or authenticated local interfaces, and receive typed output manifests. A single owner-facing UI aggregates the authoritative state; external UI state is not automatically authoritative.

Proposed navigation (not final pixel design):
- Home: quick action, recent projects, pending decisions and errors, disk/backup state.
- Projects: goal, inputs, scope, deliverables, attempts, retention and exit. The same task may be opened from chat, project, or task center by ID.
- Library: inbox, batches, file/occurrence search, source, versions, protection and recovery state. No AI or search server required for basic browse/export.
- Tasks: scheduled definitions vs individual runs, queue, timeline, dependencies, cancellation, output validation and external receipt.
- Resources: models, engines, services, tools, workflows, devices and credentials references; detailed GPU and health status belongs here.
- Experience and subjects: candidates, validated methods, versions, counterexamples, inherited state and independent branches.
- Settings: owner rules, authorization, backups, migration, external access, resource policies.
Progressive disclosure: everyday interaction uses automatic or manual capability choice, contextual attachments and status; advanced configuration exposes model version, execution environment, budget and decision trace. A user can pin a model, run a single step, stop a workflow, repeat with same inputs, or compare alternative outputs. Destructive actions, out-of-scope access and unknown external delivery are separately identified. Keyboard navigation and accessible state labels are release acceptance criteria. Do not rely on color alone or a fictional progress percentage.

Alternatives: chat-only UI is fast but hides projects and task recovery; a global node editor gives transparency but burdens casual work; independent application dashboards do not provide coherent asset/authorization/receipt state. Hybrid is the working design, to be tested against real usage. First retain existing Python/browser entry points; frontend framework and embedded vs separate specialist UI remain decisions for implementation. No automatic remote exposure.

## 52 — Model and tool registry

Do not equate a model with an engine, deployment, preset, skill or subject. Separate stable IDs:
- artifact: provider, model name, immutable digest/revision if obtainable, format, provenance and license status;
- deployment: engine and version, device, endpoint, health, available capabilities, configuration revision, observed residency and credential reference;
- preset: model selection or group, parameter/profile version, tool bindings, applicable skill references;
- tool/workflow: typed input/output, version, run/cancel/status contract, permissions, side effects and resource envelope;
- subject: owner-defined/branch identity, experience history and goals; independent from deployments.

Model discovery is not authorization. Capability declarations are claims until probed using synthetic inputs. Registered, reachable, tested, authorized, loaded, busy and degraded are different states. A changed digest invalidates applicability of prior evaluation unless revalidated. Cloud API models may expose only provider identifiers and time; do not invent immutable weights or reproducibility. Secrets remain in local credential storage, not public registry or prompt/log.

Pipeline: hard filter by owner policy, project scope, privacy/network, capability, available resource and budget; then rank eligible candidates by task-specific evaluation, observed cost/latency, load cost and user preference. Owner-selected hub(s) or a planner may suggest a candidate only from the eligible set; validate again before dispatch. Recheck authorization and deployment/config revision after queue delay. Persist the actual executor, reason, failures, usage and unknown fields. Explicit manual selection uses the same constraints. No remote fallback unless already permitted for the exact input and destination. A failed model is not evidence that all models fail. Compare fixed preferred model, rule-only selection, and model-assisted selection; use held-out tasks and measure actual quality, time, tokens, cost, correction and unsafe/out-of-scope selections. No invented scores or measurements.

Reuse existing Ollama adapter, local A1111 adapter, owner_control and model_router, preserving manual selection and owner-controlled hubs. Add ComfyUI API adapter for native graph workflow; retain graph, dependency versions, seed and output digest where available. MCP can negotiate tools/capabilities but does not grant authority or GPU control. LiteLLM is an optional adapter for compatible LLM endpoints, not the media or task authority. Do not install a gateway just to wrap the existing local model. Candidate external tools may run outside the platform; their process success and output must be assessed separately.

## 53 — Task semantics

Existing code inspection at 6c07e30: queue.py uses SQLite BEGIN IMMEDIATE, at most one running job, FIFO pending row, stores argv, process result and separate manual task review; only pending cancellation. worker.py has per-session approved IDs, no durable auto-run approval; model_router.py supports local completion models, owner hubs and executors, validated output names and no implicit owner-policy fallback on invalid proposal; owner_control.py uses content digest and model evaluation digest matching. Preserve these properties in compatibility adapters, not their current global concurrency restriction.

Suggested task definition includes goal, expected deliverables, scope and input revisions, priority/deadline, cost and resource ceilings, retry/cancel policy, learning/retention choice. A scheduled definition generates distinct run IDs; each run owns a versioned plan (small DAG or single node) and attempt IDs. A planner may propose revisions, not directly execute arbitrary commands, alter permissions, or increase budgets. Ready nodes require satisfied dependencies; loop is bounded by explicit time/attempt/cost/stop condition. Manual workflows and dynamic agent plans use one run contract. Long tasks checkpoint externally visible progress and durable artifact references; never promise resuming an engine's internal state if it has no checkpoint API.

State axes, not one misleading success flag:
- control: draft, queued, waiting dependency/resource/approval, running, cancel requested, reconciling, stopped;
- execution attempt: not started, running, completed, failed, timed out, unknown;
- delivery: unverified, valid, partial, invalid, sent confirmed, external outcome unknown;
- learning: not requested, candidate, evaluated, accepted/rejected.
A task may have completed process but invalid output; a timeout can still deliver. Retrying a pure computation is unlike repeating an external side effect. Persist operation ID and attempt ID, use external idempotency keys when supported, reconcile unknown deliveries before retry, and keep manual resolution when there is no reliable receipt. Cancel requested is not cancelled; retain resources until exit/reconciliation confirmed. On restart reconcile live processes/engine requests rather than blindly reset running. Queue operations use short atomic transactions and fencing tokens; an old worker cannot publish after losing authority. Fencing does not kill a live process. Review 46–50 publish rules remain the authority for long-term assets. Progress is measured by verified stages or known totals, otherwise indeterminate.

Use existing SQLite queue as migration source, with separate durable definitions, runs, steps and attempts; no deletion of old history or automatic re-execution of old records. Dify/n8n can be optional workflow tools; LangGraph/Temporal are optional execution engines if complexity warrants. Do not introduce a mandatory broker, cluster or workflow server in phase one. Advance to durable external workflow infrastructure when multi-day, multi-worker failure handling exceeds the local manager's demonstrated capability. One formal writer does not imply one execution slot.

## 54 — Resource scheduling

Use a resource inventory and local admission controller before starting or dispatching a job. Distinguish logical reservation from physical capacity. Include device ID, CPU, system RAM, VRAM, disk temporary space, engine-specific concurrency and exclusive resources. Ollama already exposes loaded model memory and keep_alive; ComfyUI already manages its own graph queue and model residency. Do not duplicate those internal schedulers. The platform manages admission across engines. NVML/nvidia-smi may report unavailable fields; treat unknown as unknown. Windows Job Objects may control owned process trees and memory limits; they do not partition GPU memory or isolate arbitrary external services.

For an initial implementation: conservative exclusive GPU slots for managed GPU-heavy engines; permit independent CPU/I/O tasks within limits; compatible GPU concurrency only after measured peak envelopes and driver/engine tests. Retain ownership of process lifetime, do not stop unrelated services. Reconcile external GPU occupancy, loaded models and lease state before admission. Count actual residency once; account for additional context/concurrency and possible transient peaks. A logical lease is not an enforceable VRAM partition. Never free a lease merely because a timer expired if a job might still be running. On OOM, record actual failed attempt, release only confirmed resources, allow approved smaller settings or defer; do not silently change deliverable or send to cloud.

Candidate user presets: responsive (reserve capacity for short interactive work where feasible), production (allow an exclusive non-preemptive GPU task, explicitly display expected interactive delay), background (run only within idle resource policy), manual override. Scheduler priority can change pending order but does not preempt active non-checkpointable GPU work. Age waiting jobs or present explicit mode conflict; do not impose fixed headroom forever. CPU and disk admission must also guard the UI and ingestion. Interactive tasks may choose an authorized CPU/remote alternative only if it meets task requirements and privacy/budget. Schedule based on measured workload, not model download size.

### Small counterexample experiment
See [scheduler_probe.py](review51-55/scheduler_probe.py) and [results.txt](review51-55/results.txt). Python standard library; four constructed workloads, 20 logical GPU units and 8 CPU units, deterministic unit-time loop, no actual models or hardware. Compare global FIFO, resource admission, hard 4-unit interactive reserve and reserve relaxed after 10 waiting ticks when no interactive job is ready. No claim that these numbers represent real seconds or GiB. Each tick checks logical resource bounds; the fixed reserve intentionally triggers the 1000-tick guard for full-capacity jobs.

Mixed: serial mean interactive wait 62.2 ticks, admission and guarded 0, makespan 90 vs 60. Contention: admission mean 14.4, max 23, makespan 44; guarded 0, makespan 60; adaptive mean 3, max 15, makespan 44. Full GPU: hard reserve cannot run the job; relaxed reserve permits it, but late-chat case increases wait from 48 to 58 compared with simple admission. Thus neither reservation nor aging is universally optimal. The simulator does not model real memory, cache reuse, engine overhead, deadline fairness or interruptions; the adaptive heuristic is not an approved production algorithm. Need trace replay, actual hardware profiling and fault injection before selecting final policy. The default conservative single GPU lease is a starting safety constraint, not a claim of optimal throughput.

## 55 — Integration and acceptance

Proposed structure: workbench -> local owner/authorization and task contract -> planner/router and execution admission -> adapters/external engines -> output verification -> published project/asset record; optional learning candidate evaluation is asynchronous relative to delivery but must obey retention. The core remains a modular local application, and the formal publishing boundary from architecture v1.0 is unchanged.

Illustrative day: drag mixed materials into library, get receipt and protection state. Create project and choose relevant copies; submit task with no external transfer. UI shows selected workflow, actual model, pending GPU, dependencies and blocked reasons. Run and inspect outputs in native tool; verify expected files, format, digest and business criteria. Deliver approved output; later accept or reject learning candidate, close project and clear copies as specified. Reopen only via new authorization. No specialist engine can publish private library or owner preferences directly.

Acceptance before implementation sign-off:
1. Library import/export works with models/optional engines shut down; old code data is not lost; no automatic execution of old tasks.
2. Same model name changed digest, engine down, incompatible capability, stale credentials, unknown provenance and policy changes during queue wait; correct states and refusal to silently switch scope.
3. DAG invalid cycle, missing dependency, duplicate trigger, duplicate attempt result, valid exit but missing output, restart mid-task, cancellation during external processing, stale worker, unknown delivery; no false success or repeat side effect.
4. Large GPU job, concurrent CPU task, externally occupied GPU, missing metrics, OOM, long queue starvation, restart with uncertain lease; no admission past agreed bounds, no unrelated process termination, clear wait/override UI.
5. UI walkthrough: one-click project/asset/task navigation; accessible status, failure explanation and recovery; no permanent obligation to manage terminals; responsive while engine runs; actual browser and Windows tests still needed.
6. Independently verify upgrade/downgrade, export, restore and permissions from architecture v1.0; do not permit unique personal assets until A/B real acceptance. Record evidence and degradation list.

Decisions proposed for first implementation: keep existing Python/local browser and SQLite; build a minimal common registry + run contract, resource admission and UI projections, reuse native specialist applications. Do not build universal graph editor, distributed cluster, mandatory LLM gateway, or autonomous multi-agent society upfront. Final UI design and performance policy require prototype/usability and hardware evidence. Research 51–55 can proceed alongside storage implementation; no new product code was changed.

## Upstream reading (official documentation)
- [Open WebUI workspace](https://docs.openwebui.com/features/workspace/) and [project organization](https://docs.openwebui.com/features/chat-conversations/chat-features/conversation-organization/)
- [Open WebUI model presets](https://docs.openwebui.com/features/models/)
- [ComfyUI](https://github.com/Comfy-Org/ComfyUI) and [server routes](https://github.com/Comfy-Org/docs/blob/main/development/comfyui-server/comms_routes.mdx)
- [Dify workflow studio](https://dify.ai/workflows) and [provider configuration](https://github.com/langgenius/dify-docs/blob/main/en/cloud/use-dify/workspace/model-providers.mdx)
- [n8n queue mode](https://github.com/n8n-io/n8n-docs/blob/main/docs/deploy/host-n8n/configure-n8n/scaling/enable-queue-mode.md)
- [LiteLLM groups](https://docs.litellm.ai/docs/router/learn/deployments_and_model_groups) and [reliability](https://docs.litellm.ai/docs/router/learn/reliability)
- [Temporal activity definition](https://docs.temporal.io/activity-definition), [error handling](https://docs.temporal.io/develop/python/best-practices/error-handling)
- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Ray logical resources](https://docs.ray.io/en/latest/core/scheduling/resources.html)
- [Ollama FAQ](https://docs.ollama.com/faq) and [running models](https://docs.ollama.com/api/ps)
- [MCP lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
- [NVML](https://docs.nvidia.com/deploy/nvml-api/latest/index.html), [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

Reading was selective, not exhaustive. No license approval for embedding code or claiming dependency compatibility. Recheck licenses, API versions and deployment assumptions before integrating.
