# Cognitive OS — Research history (Review 01–131)

This directory records the design evolution, including failed experiments, rejected alternatives and limitations. Historical research does not assert product implementation or production readiness.

**Current implementation baseline:** [Architecture v1.0, Review 46–50](review-46-50-architecture-v1.0.md).

| Reviews | Primary research record |
|---|---|
| 01–10 | [Research checkpoints](experiments/Review01-10/README.md) |
| 11–15 | [Context, behavior prediction and reset](experiments/Review11-15/README.md) |
| 16 | [Continuity and criteria](review-16.md) |
| 17 | [Attribution and motivation](review-17.md) |
| 18–23 | [Transfer, learning and continuity](experiments/Review18-23/README.md) |
| 24–30 | [Information loss, identifiability and sparse feedback](experiments/Review24-30/README.md) |
| 31 | [Independent transfer and recovery drill](experiments/Review31/START.md) |
| 32 | [Project access, independent production and exit](review-32.md) |
| 33 | [Storage and portable archive alternatives](review-33.md) |
| 34–40 | [Deployment alternatives and long-term tradeoffs](review-34-40.md) |
| 41–45 | [Existing components and learning evaluation](review-41-45.md) |
| 46–50 | [Approved phase-one architecture](review-46-50-architecture-v1.0.md) |

Quick retrospective digests: [01–15](review-01-15-digest.md), [18–31](review-18-31-digest.md). The primary reports, rather than digests, are authoritative for historical experiments.

## Archive status

- Twelve primary Markdown reports now cover all 50 reviews.
- Five original experimental bundles have been unpacked and preserved in a separate sanitized archive with original scripts, synthetic data, logs and per-file SHA-256 digests. The experiment attachments are **not yet fully imported into GitHub**; the historical instructions may reference files still pending import.
- Three PDF renderings duplicate the Markdown reports and are not included here.
- The archive operation did not rerun experiments or change product source code. Historical findings and test counts must not be described as new acceptance results.
- The public repository must not contain the owner's personal details, private instance, actual customer data or credentials.

## Future records

Append numbered review folders or Markdown documents. Record rationale, alternatives, evidence, limitations, implementation status and successor decisions. Keep experimental code and synthetic fixtures separate from product modules. Preserve superseded decisions and links to successors. Do not rewrite failed hypotheses as successes. Keep the research archive versioned with the implementation.

## Design supplement after v1.0

[Reviews 51–55: workbench, model registry, task lifecycle and resource scheduling](review-51-55.md). Includes a synthetic scheduler counterexample experiment and its output. No product implementation change.

[Reviews 56–60: interaction prototype, resource integration, routing and recovery](review-56-60.md). Includes offline demo, tests and recorded synthetic results. No production release.

[Reviews 61–65: actual local subprocess integration and verification](review-61-65.md). Includes Python/FFmpeg experimental source, 18 tests and recorded results; no production code change.

[Reviews 66–70: HTTP fixture integration, logical resource leases, real process interruption and legacy history migration](review-66-70.md). Includes standalone probe, 9 test groups and recorded results; no production code change.

[Reviews 71–75: storage ingestion, publication, faults and portable recovery](review-71-75.md). Independent synthetic probe, 21 tests and recorded results; no production code change.

[Reviews 76–80: metadata scaling, resumable intake and management history recovery](review-76-80.md). Synthetic 100,000-row benchmark, 12 tests and recorded results; no product change.

[Reviews 81–85: integrated A/B storage candidate](review-81-85.md). Independent candidate, 20 tests, recorded results and explicit integration/acceptance gaps; no product change.

[Reviews 86–90 (partial): candidate CLI integration](review-86-90.md). 28 locally passing candidate checks; [test log](review86-90/results.txt). Development candidate [4b40963](https://github.com/chenzihuan67/cognitive-os/commit/4b40963f03c8005570cd1bbf01a0a80fb79601cd); separate CI commit [725cb22](https://github.com/chenzihuan67/cognitive-os/commit/725cb224805e8c990d7498100b225c9045a0f549). No confirmed full product regression yet. No merge.

CI follow-up: [81-test Linux regression and common CLI smoke](review86-90/ci-evidence.txt), run 49108215560, passed. Remaining storage gates are not waived.

[Reviews 91–95: version lineage and transactional management history](review-91-95.md). Candidate 03c98d7, [101-test CI evidence](review91-95/ci-evidence.txt). No production release.

[Reviews 96–100: initial live storage workbench](review-96-100.md). Actual 108-test regression evidence and browser CI status; candidate only.

[Reviews 101–105: incremental vault exports and joint isolated recovery](review-101-105.md). Candidate b8a99fb, [123-test and browser CI evidence](review101-105/ci-evidence.txt). Full-instance backup and active restore remain incomplete.

## Research continuation — 2026-12-18 (Reviews 106–111)

Documentation-only continuation; no product code change, dependency installation, migration, new regression run or hardware acceptance. Public archival editions retain technical evidence and limitations, omitting non-technical personal/organizational context.

- Reviewed implementation baseline: [`work/cognitive-butler` at `21bc154`](https://github.com/chenzihuan67/cognitive-os/tree/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0). Research and development branches remain distinct. Historical CI is not a new test run.
- Historical research baseline: [`048ebd6`](https://github.com/chenzihuan67/cognitive-os/commit/048ebd6d348b52de25ff36fd4ab136fff64f832e). Original records 01–105 remain intact.

| Review | Primary record | Status |
|---|---|---|
| 106 | [接手续航与基线核验](review-106.md) | Read-only handoff / historical evidence |
| 107 | [长期架构与技术生态](review-107.md) | Desk research / proposed design |
| 108 | [认知连续性与记忆技术](review-108.md) | Desk research / proposed design |
| 109 | [主动服务与工作台工程](review-109.md) | Desk research / proposed design |
| 110 | [多模型协作与能力验收](review-110.md) | Desk research / proposed design |
| 111 | [可替换架构与受控成长](review-111.md) | Desk research / proposed design |

Append subsequent Cognitive OS research here as numbered, evidence-linked records before implementation. Keep hypotheses, external claims, historical tests, and actual new acceptance distinct. Changes to runtime code require separate explicit authorization. Do not include personal identifiers, private instances, credentials or unauthorized organizational data in this public archive.

## Review 112 — 2026-12-18

[智能伙伴身份连续性、行为演化与跨设备主权协同](review-112.md): distinguish logical companion identity, evolving preferences and behavior from execution authorization; review recent longitudinal personalization and persona-drift evidence, companion UI and voice frameworks, device/workload identity and sync conflict limitations. Proposed continuity and offline/revocation acceptance scenarios only. Product baseline remains `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`; continuation of Review 111. No product development, installation, migration or new test execution.

## Review 113 — 2026-12-18

[多模态感知、时序世界状态与受控具身演进](review-113.md): read-only implementation comparison and ecosystem research on structured event sources, local multimodal providers, temporal evidence, bounded media flow, resource-adaptive capability tiers, permission revocation, active assistance and independently authorized future devices. Proposed contracts and synthetic acceptance matrix only; no product development, installation, migration, real capture or new test execution. Product baseline remains `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 114 — 2026-12-18

[终身经验学习、能力巩固与可撤回成长](review-114.md): fixed-baseline lesson/evidence review, 2026 continual-learning evidence (including recent VEL), skill-versus-episode baselines, causal contribution, composition/retention/transfer evaluation, budgeted offline learning, provenance and revocation. Proposed scope and synthetic acceptance scenarios only; no runtime code, installation, training, data collection, migration or new test execution. Product baseline remains `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 115 — 2026-12-18

[自主议程、后台认知与有界开放式研究](review-115.md): research-only comparison of the existing heartbeat/queue/owner/engine boundaries, current hypothesis-driven and open-ended research evidence including RECTHRY and ResearchWorld, persistent agenda and scoped hypothesis/evidence/checkpoint contracts, finite budgeted research slices, stopping criteria, foreground priority, and interruption-aware delivery. Proposed synthetic acceptance only; no product development, scheduler installation, background job execution, training, migration or new tests. Product baseline remains `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 116 — 2026-12-18

[多层认知、动态推理预算与可替换智能上限](review-116.md): 认知职责分层、现有路由差距、任务级风险与质量门槛、动态预算、选择性校准、异构资源退化与持续替换；研究提案，未实施或实测。

## Review 117 — 2026-12-18

[可信情境状态、因果世界模型与隔离式行动预演](review-117.md): static source comparison, current world-model research, bitemporal evidence and local state projections, action-conditioned prediction and causal limits, read-only evidence acquisition, isolated hypothetical rollouts, real-world receipt reconciliation, and proposed synthetic acceptance. Documentation only; no implementation, dependencies, training, collection, migration or new tests.

## Review 118 — 2026-12-18

[前瞻记忆、可修订长期目标与可撤销任务承诺](review-118.md): prospective memory evidence (PM-Bench/PIS), dynamic user goal revision, December Yimao and DriCo research, goal/intent/commitment/grant separation, dependency-aware invalidation, event and time activation, interruption and receipt reconciliation, portable checkpoints and proposed synthetic acceptance. Documentation-only; no runtime implementation, scheduling, new dependencies, training, migration or test execution.

## Review 119 — 2026-12-18

[可组合技能、能力编译与跨运行时的可验证复用](review-119.md): skill uptake and attribution (December 2026), semantic capability IDs, bounded skill discovery and composition, version-locked binding, semantic pre/postconditions and permission/dependency closure, compilation versus authorization, supply-chain revocation, skill solidification costs and proposed synthetic acceptance. Documentation only; no runtime implementation, installation, training, execution, migration or new tests.

## Review 120 — 2026-12-19

[可检验的元认知、自我能力地图与精准求助](review-120.md): version-bound capability evidence, availability/authority separation, diagnosis and precise escalation; synthetic acceptance proposed only. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 121 — 2026-12-19

[持久认知执行、崩溃恢复与未知外部效果](review-121.md): failure windows, durable effect intent and receipts, idempotency constraints, cancellation/compensation/reconciliation, checkpoint evidence. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 122 — 2026-12-19

[跨世代兼容：从可备份到可迁移、可恢复、可替换](review-122.md): archive coverage, stable checkpoint identity, behavioral/version compatibility, isolated migration and rollback, revocation on restore. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 123 — 2026-12-19

[从长期研究到最小可验收开发路线](review-123.md): reverified historical CI/PR counts, existing test inheritance, evidence levels, minimal authorized development gates and research continuation. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 124 — 2026-12-19

[十年可用性：认知老化、维护、失真诊断与长期健康证据](review-124.md): longitudinal memory and skill regression diagnosis, source revision and derived state health, maintenance/retention counterexamples. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 125 — 2026-12-19

[低成本常驻与弹性算力：认知待机、唤醒经济性和可退出资源控制](review-125.md): demand-runtime audit, cold/warm/active states, energy/latency/ownership accounting, interruption and conservative resource release. Documentation only; no runtime implementation, installation, real-data access, inference, migration or new tests. Fixed product baseline `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 126 — 2026-12-19

[数据主权、用途限制与可验证遗忘](review-126.md): purpose-bound data, provenance closure, derived-memory deletion, independent restrictions on restore and bounded deletion evidence. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 127 — 2026-12-19

[交互主权与注意力预算](review-127.md): decision inbox, precise escalation, scoped continuation, independent work while blocked, non-duplicated notices and attention-cost acceptance. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 128 — 2026-12-19

[跨框架、跨语言、跨设备的能力接入](review-128.md): protocol-versioned adapters, transport versus semantic validity, independent authority/receipts and differential conformance. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 129 — 2026-12-19

[本地主权的真正边界](review-129.md): defensive threat model, real OS isolation versus path checks, scoped authority, supply-chain admission, synthetic negative evidence. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 130 — 2026-12-19

[轮子采购清单的收敛](review-130.md): rechecked Hermes/OpenClaw release facts, candidate adoption/exit gates, reuse of existing components and matched acceptance. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.

## Review 131 — 2026-12-19

[Cognitive OS 阶段性研究结论与未来开发接续总门](review-131.md): consolidation, invariant and risk register, authorized minimal increment sequence, exact handoff, evidence gates and development hold. Documentation only; no implementation, new test execution, installation, private data access, model inference, migration or external actions. Product reference `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`.
