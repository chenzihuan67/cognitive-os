# Source-bound reviewed memory and resource qualification — 2026-12-20 JST

Base code commit 0a3f9b7e73cfe1bd2350644a6a4f9d8ceaf74bf1, PR #6 independent candidate. No private instance, actual personal provider, model selection, files, credentials or deployment configuration. No merges or production activation.

## Upstream source comparison and reuse decision

Inspected actual shallow sparse source checkouts (not run or installed as products).

| Exact source | Read implementation and decision |
|---|---|
| [Mem0 01e71093f862b7a76d83384433f7be3a955da06e](https://github.com/mem0ai/mem0/tree/01e71093f862b7a76d83384433f7be3a955da06e), Apache-2.0 | [add/update/delete paths](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/mem0/memory/main.py#L1975), [update and history](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/mem0/memory/main.py#L2052), [SQLite history](https://github.com/mem0ai/mem0/blob/01e71093f862b7a76d83384433f7be3a955da06e/mem0/memory/storage.py#L150). Useful lifecycle/history, scoped identities and update/delete semantics. Its vector payload stores text, embedding and history are distinct; automatic model extraction and embedding calls do not fit our present no-duplicate-source/no-unreviewed-memory boundary. Don't install the whole project or copy its code just to reproduce existing SQLite revisions. |
| [Graphiti 4c32cfe993c1d9ef8f07ffa283b00cb65cec7985](https://github.com/getzep/graphiti/tree/4c32cfe993c1d9ef8f07ffa283b00cb65cec7985), Apache-2.0 | [EntityEdge fields](https://github.com/getzep/graphiti/blob/4c32cfe993c1d9ef8f07ffa283b00cb65cec7985/graphiti_core/edges.py#L76) link evidence episodes, valid/invalid/expired transaction and reference times; [remove_episode](https://github.com/getzep/graphiti/blob/4c32cfe993c1d9ef8f07ffa283b00cb65cec7985/graphiti_core/graphiti.py#L2337) scopes to group, retains edges supported by another episode. Distinguish invalidation of knowledge from source deletion. No graph server, semantic extraction or temporal truth evaluation adopted yet. |
| Actual reused open source | Standard SQLite transactions and FTS5, existing exact-pinned LangGraph checkpoint and owner review, selected Vault source retrieval, real Agents SDK tool loop. Shared existing knowledge sources/revisions DDL and read-only scope gate; no new vector service, raw source copy, automatic writer or model provider. |

Combined lab requirements pin existing parsers, LangGraph and Agents SDK/MCP; resolved actual packages in a fresh separate venv, pip check clean. [Installed wheel SHA-256 inventory](../evidence/memory/linux-wheel-hashes.json) records this installation, not a cross-platform full lock or rebuild. Existing normal product behavior and prior isolated SDK environments remain unchanged. Source research is conceptual comparison, not Mem0/Graphiti integration.

## Implemented candidate

- Owner initializes exactly one knowledge.sqlite3 in the explicitly disposable file lab. Reuses existing knowledge sources/revisions schema (DDL factored with unchanged normal runtime behavior), plus root-bound lab marker and small transactional per-entry revision head. No existing instance changes. Store canonical reference to reviewed plan ID and anchor, query/hit position, review/receipt/hit digest, classification, revision chain and head. No source passage or embedding duplicated; identical pointer deduplicated. Source text only read fresh from Vault via existing reviewed workflow. A memory is an extractive reference rather than a generated semantic claim.
- Owner preview contains exact selected quotation, kind and status, bound to lab, entry, expected revision, reviewed plan and source digests. Explicit remember with exact binding; compare-and-swap under BEGIN IMMEDIATE; no model writes. No independent verified classification allowed; fact/inference/opinion/hypothesis/service constraint are owner labels, not proof. Revocation is append-only; an ID with recorded revocation cannot be resurrected through API; use fresh ID for a new memory. Owner can replace a live revision even after its old source was withdrawn, but only with fresh source review and exact binding; old revision is denied.
- Model scope pins explicit entry:revision pairs, max 8, no enumeration or widening. Search requires exact literal phrase, uses existing FTS5/direct logic and verifies literal matches. Reconstruct and verify all selected sources at each read (including no-hit query); repeated plan references coalesced only within that operation. Stale/revoked/foreign/missing/corrupt selection rejects full call rather than returning partial evidence. Memory quote, entry/revision, classification visible to model, not source paths/manifest/checkpoint hashes; trusted caller gets full receipt. SDK scope exposes only search_memory and no memory mutation API. Documents/quotes untrusted data, never instructions. The ledger listing is owner metadata only, source availability is not checked there.
- Bounds: 128 entries, 1024 revisions, 8 per request, 4 MiB DB/sidecar opening cap, 5 hits, max 80 chars/query; existing file/workflow corpus bounds apply. Transient FTS5 index built from authenticated quotes, no stale saved text index. Chained record hashes plus a transactionally maintained revision head detect accidental record changes or deletion of tail revocation. No anti-rollback protection against hostile local process replacing whole DB/checkpoint. Read-only snapshots revalidate next call; no cross-DB atomic source revocation concurrent with returning a current result, no deletion of already returned text, no OS ACL or memory encryption. Local identifier/owner choice metadata is plaintext, so never commit a real lab DB.
- Scope gate shared with existing FileScope; old SDK tool factory and scripted runner accept exact optional schema/name, retain default file behavior. Test actual SDK ScriptedModel, not a mock implementation of SDK.

## Actual tests and reproducibility

[SDK differential](../evidence/memory/sdk-differential-linux.json): six scenarios three-way direct/FTS5/actual SDK, including CJK, exact no-hit and injected instruction as literal. All identical; source not selected hidden from tool, write/selection expansion/budget denied; both Vault and knowledge DB unchanged by reads; withdrawal denies next query and closes scope. Scripted SDK is not inference. Dedicated 13 memory tests + 1 actual SDK test, inherited test collection now 350 (336 base). Clean exact local full suites: combined 343 pass / 7 skip, workflow only 334 / 16, file+SDK 322 / 28, zero failures. One earlier 349-test combined run encountered a child OperationalError while source code was being changed to add the memory-head schema; unchanged workflow/baseline suites passed and the final freeze/re-run of all 350 passed. Do not treat earlier mutable-tree regression as qualification. Test tails and status recorded in PR. Actual one-winner cross-process concurrent writes, tail deletion fail closed, owner correction after source withdrawal, source tamper, duplicate/invalid selection, plan binding, no raw text in DB, restart, ledger and Vault read-only verify.

```sh
# New separate lab venv, not existing private runtime.
python -m pip install -r requirements-memory-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python -m cognitive_os.butler.memory_agent_candidate
```

Owner lab CLI after file_cli init/ingest and file_workflow plan/run/explicit review:
```sh
python -m cognitive_os.file_memory init ROOT
python -m cognitive_os.file_memory preview ROOT entry 0 PLAN_ID PLAN_SHA256 0 0 fact unknown
python -m cognitive_os.file_memory remember ROOT entry 0 PLAN_ID PLAN_SHA256 0 0 fact unknown BINDING
python -m cognitive_os.file_memory recall ROOT --select entry:1 --query Cedar
python -m cognitive_os.file_memory list ROOT
python -m cognitive_os.file_memory revoke ROOT entry 1
```
Indices zero-based, BINDING from current preview, not invented. No automatic activation. Recreate a disposable lab for schema changes, not migration of personal DB.

## Real Linux resource isolation

Actual previous Bubblewrap+unshare test reused, exact source and first failure in file-workflow doc. Expanded [runnable probe](experiments/memory_linux_resource_probe.py) and [result](../evidence/memory/linux-resource-probe.json) use standard util-linux prlimit in private namespace. Both initial full SDK runs rejected due the restrictive mount missing public import modules (init_instance/check_instance), then a shallow virtual checkout path made Studio's existing parents[3] assumption fail. Added precisely two read-only public code files and moved virtual checkout to nested /lab/src/cognitive-os; no host private mount, no extra network or weakening policy. Original [workflow/boundary retest](../evidence/memory/workflow-isolation-recheck-linux.json) succeeded after adjustment.

Hard per-process resource caps inherited: 1536 MiB address space, 16 MiB file, 256 FDs, 20s soft / 21s hard CPU. Actual oversized virtual mapping denied ENOMEM, FD exhaustion denied EMFILE, file-size overflow denied EFBIG, hard limit increase denied, bounded synthetic child CPU terminated, entire six-case SDK memory differential completed under constraints, observed descendant inherited stdout closed promptly after outer process cancellation. This is an opt-in permitted synthetic host test, not production launcher. No aggregate cgroup quota; cgroup FS absent in this host, no whole-process-tree memory or CPU guarantee. Windows Job Object/host ACL qualification not provided by Linux test. No user actual machine or GPU.

## Real CPU inference, negative results retained

Reused only public Qwen3-0.6B-Q8_0 and pinned llama.cpp Linux CPU artifacts already checked, same loopback endpoint guard, temperature 0, 384 tokens budget. 30 actual completions, every source DB remained unchanged. Strict output and evidence judged independently of model assertions, no actual private model configuration. The initial 18 completions were before final metadata-head integrity refinement (same retrieval and model tool semantics). Six compact and six task-specialized completions used the final revision-head schema.

| Mode | Evidence correct | Strict answer and evidence correct |
|---|---:|---:|
| [auto tool](../evidence/memory/local-model-initial-linux.json) | 0/6 | 0/6 |
| required tool (all six generated 384 tokens with zero calls) | 0/6 | 0/6 |
| host prefetch with full classification JSON | 6/6 | 1/6 |
| [compact quotations](../evidence/memory/local-model-compact-linux.json) | 6/6 | 0/6 |
| [task-specialized instructions](../evidence/memory/local-model-specialized-linux.json) | 6/6 | 2/6 |

Model still not qualified. Three task-specific prompt styles were compared; specialized prompt only diagnoses narrow tasks, not general reasoning progress. Host can deliver reviewed quotes, classification and absence deterministically. Next test appropriately stronger public model under same independent holdout, do not promote tiny model by loosening oracle. No model writes or truth authority. Reproduction uses public artifact hashes and existing server helper; see experiment local_memory_model_probe.py with --mode auto/required/prefetch/prefetch-simple/prefetch-specialized.

## Next technical gates

Actual Windows resource limits/clean cancellation on synthetic runner, true aggregate process-tree quota on authorized host, semantic model ladder/independent holdout, richer source-supported independent claim review (retain exact quotes and uncertainty), effect execution only via original owner/ledger. Do not adopt whole external memory platform or touch private runtime to satisfy synthetic milestones. Current candidate is bounded extractive memory, not full personalized memory or autonomous learning.
