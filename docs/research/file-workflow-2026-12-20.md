# Durable selected-file review — executable candidate, 2026-12-20 JST

## Decision and scope

Reuse LangGraph's real state graph, synchronous checkpointing, SQLite saver and interrupt/resume to advance the Butler from a single read-only request toward a durable multi-step task. Do **not** replace the Vault, grants, owner authority, action ledger or scheduler; checkpoint progress is not permission to execute effects. This is an optional deliberately isolated file lab, not a production default. The only nodes are bounded read-only retrieval and review of evidence digests. No model, provider, network, host filesystem discovery, or live/private data was needed. No external paid services. Windows/Linux CI qualifies synthetic fixtures, not a user's machine or hostile isolation.

## Actual upstream source inspection

Installed real public packages with pinned top-level versions (separate lab environment, `pip check` clean); inspected exact upstream revisions and byte-compared these seven installed `.py` files to corresponding tagged source files (all seven identical). The upstream projects are MIT licensed; no project source copied into Cognitive OS. The package inventory and Linux wheel SHA-256 values are in [evidence](../evidence/workflow/linux-wheel-hashes.json). Transitive versions are recorded for this installation, not guaranteed fully locked cross-platform.

| Component / exact source | Inspected implementation | Decision |
|---|---|---|
| [LangGraph 1.3.5](https://github.com/langchain-ai/langgraph/tree/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph) | `langgraph/graph/state.py`, `langgraph/pregel/main.py`, `langgraph/types.py` | Use StateGraph, compile, conditional edges and sync checkpoint commits; interrupt resumes by rerunning node, so no side effects before interrupt. |
| [Checkpoint 4.4.1](https://github.com/langchain-ai/langgraph/tree/af4c30515ad5aca88394c1845cf81a5245355b84/libs/checkpoint) | `langgraph/checkpoint/serde/jsonplus.py`, `_msgpack.py` | Trusted checkpoint only. Explicit strict msgpack allowlist defaults, disable pickle fallback and JSON custom module loading; tracing disabled. Never accept arbitrary imported checkpoint files. |
| [SQLite saver 3.2.0](https://github.com/langchain-ai/langgraph/tree/09f3f583a0e3acaf57bb9733b2fe888d7f88160e/libs/checkpoint-sqlite) | `langgraph/checkpoint/sqlite/__init__.py`, `utils.py` | Local WAL-backed checkpoints; separate SQLite immediate-transaction lease serializes per-plan commands. Not a distributed scheduler nor an effect ledger. |
| Existing Vault and FTS5 file candidate | `file_retrieval.py`, `file_cli.py` | Retain authority and provenance; reconstruct scoped retrieval each time, compare pinned plan selection and recheck completed evidence digests. No model-defined grant. |

## Implemented

- Owner CLI accepts a disposable, explicitly populated file lab only. Register at most eight unique queries and at most eight selected file occurrences; creates a canonical plan bound to the lab, immutable plan digest and exact selected source fingerprints. No work begins on registration.
- A real graph collects bounded query receipt digests, `durability="sync"`; `--step` pauses after one completed collection node. `run` resumes using the same checkpoint ID. Fresh retrieval validates selection and completed receipts before each operation. `evidence` obtains exact excerpts from current Vault rather than a stale checkpoint.
- The dynamic review interrupt emits a binding tied to the plan and all receipt digests; explicit owner `reviewed`/`rejected` (not approval to carry out writes) is stored. Wrong binding, wrong plan, reused decision, withdrawn source, archive tamper, missing checkpoint and concurrent lock are rejected. All commands are authority `none`.
- No source excerpts or owner credentials in checkpoint payload by design; canary bytes checked in real checkpoint files. Plan queries are in plaintext in the separate lab; not encrypted. CLI blocks Python socket connection/DNS via audit hook and disables tracing; this is not OS sandboxing, host ACL, or an airtight guarantee against arbitrary libraries/native code. Trusted local lab paths only. A hostile local process could edit/rollback its databases, and a manually replaced empty DB could lead to read replay. No exactly-once effect or anti-rollback claim.

## How to reproduce in a disposable lab

```sh
python -m pip install -r requirements-workflow-lab.txt
python -m pip check
python -m unittest discover -s tests -p 'test_file_workflow.py' -v
python docs/research/experiments/file_workflow_probe.py
```

After `cognitive_os.file_cli` initializes and ingests copies of known files into the lab, `python -m cognitive_os.file_workflow plan ROOT --select first:1 --query Cedar --query Pine` prints an ID and SHA-256. With those exact values, `run ROOT ID HASH --step`, `status ROOT ID HASH`, `run ROOT ID HASH`, then `evidence ROOT ID HASH` and `review ROOT ID HASH BINDING reviewed` form the complete workflow. `rejected` is also supported. The review is never an authorization. Use the actual occurrence returned by the file lab, not an invented path. No unattended execution, no real private files, no default application change.

## Executed evidence

[Process probe](../evidence/workflow/process-probe-linux.json) uses 13 distinct child processes. It observes one checkpointed collection, then abrupt process exit 77 after a second actual read, verifies the durable cursor stays 1, resumes to three query digests, gets exact owner evidence, denies wrong and duplicate review, records explicit review, denies resume/review after source withdrawal. Vault byte hash unchanged before the explicit withdrawal. Checkpoint source canaries absent. No inference or OS isolation verification. The dedicated test module includes crash recovery, replay/review, independent process execution, lease contention, malformed input and source revocation cases. GitHub `Durable file workflow candidate` runs full tests and this process probe separately on Windows and Linux.

## Next evidence gates

The prior selected-file SDK differential, file extraction and local-model evidence remain independent of workflow qualification. Keep the deterministic retrieval fallback: model output literal matching does NOT prove semantic answer correctness. Model/tool integration into a persisted graph needs a bare-data boundary, revocation and effect-idempotency tests, separate host enforcement and failure recovery. General knowledge/memory remains source-linked, revocable and owner-reviewed; no autonomous durable write capability or migration of personal memories has been granted here. Exact operating-system isolation, real host permission enforcement, actual hardware resource limits, and personal corpus acceptance are not proven by synthetic CI. Do not promote this candidate into the default runtime or enable external side effects on this evidence alone.
