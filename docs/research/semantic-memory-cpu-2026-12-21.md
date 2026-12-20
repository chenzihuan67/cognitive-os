# Fixed-resource semantic memory candidate — actual public CPU model (2026-12-21 JST)

Parent `134ba1f6bca46e230f142077d9914f7c26eeb509` was verified 10/10 Actions on Windows/Linux; see PR #6. The purpose is to find related owner-reviewed quotes when literal text does not coincide, without converting relatedness into truth/authorization. Remains disposable, owner-selected, explicit only. No provider, account, private device, private model, existing instance or real source file is accessed.

## Real upstream reuse and artifact verification

- Actually fetched [Qdrant/FastEmbed v0.10.0 / f4cf05edae68311f28cbc279ae5dad5384791112](https://github.com/qdrant/fastembed/tree/f4cf05edae68311f28cbc279ae5dad5384791112), Apache-2.0. Read [supported pooled model and attention-mask mean pooling](https://github.com/qdrant/fastembed/blob/f4cf05edae68311f28cbc279ae5dad5384791112/fastembed/text/pooled_embedding.py#L51-L66) and [model selection and local_files_only/specific_model_path/thread/session options](https://github.com/qdrant/fastembed/blob/f4cf05edae68311f28cbc279ae5dad5384791112/fastembed/text/text_embedding.py#L95-L160); [ONNX session CPU provider and thread options](https://github.com/qdrant/fastembed/blob/f4cf05edae68311f28cbc279ae5dad5384791112/fastembed/common/onnx_model.py#L310-L350). Use the actual packaged library, not a reimplementation, with ONNX Runtime CPUExecutionProvider, 2 threads, no CPU arena, batch size 4, padded-token budget 512, no parallel model workers, no automatic download. Compare to existing literal search, not replacement.
- Public [original multilingual MiniLM-L12-v2 e8f8c211](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42), Apache-2.0; actual Qdrant quantized [public artifact faf4aa4225822f3bc6376869cb1164e8e3feedd0](https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/tree/faf4aa4225822f3bc6376869cb1164e8e3feedd0), Apache-2.0. Exact ONNX 235,052,644 bytes, SHA-256 `634d0f66c29dc934c8fa72b8a4fe91dd4d420a22f1d82a241058d4316e659a99`; six real files independently checked against registry LFS SHA or Git blob ID, [actual full SHA-256 manifest](../evidence/semantic/public-model-artifacts.json). No weight/model binaries added to git.
- Actual separate env: fastembed 0.10.0, onnxruntime 1.32.0, numpy 2.5.5, tokenizers 0.23.3, existing pinned workflow/memory/SDK; pip check succeeded. Rebuild uses [optional requirements](../../requirements-semantic-lab.txt), no normal runtime dependency. No AVX512-only public artifact, no CUDA. CPU fixed-thread options are not OS scheduler or RAM caps.
- Explicit dedicated public model directory must contain exactly six hash/size-verified regular single-link artifacts. Existing verified standard library SHA, Vault workflow source/revision/owner classification, no persisted vectors. Reuse existing narrow 8-record limit; plain 384-D cosine over at most 8 already checked quotes is simpler than a new DB service/HNSW. Any future large vector index needs actual scale/revocation/source equivalence qualification first. Do not introduce unscoped ANN or automatic knowledge ingress.

## Implemented

`file_memory.checked_units` factors the existing read-only query transaction; existing exact recall semantics remain unchanged. `file_semantic` ranks explicit known entry:revision selection only. Source/review validation before inference and after, no partial output on missing/revoked/superseded sources, no model-chosen path, no memory writes, no model-authority change. Maximum 8 records + query, per text 512 chars and exact tokenizer 128 tokens (reject rather than silently truncate), finite nonzero vectors and stable cosine order, top 3. A high score is **not** a calibrated probability or factual answer. Result has candidate scores and original quotations/owner review references; never reports exact match, never automatically applies a record, no Agent tool or default behavior. User may decline all returned candidates.

The probe and owner CLI explicitly activate the existing Python network audit guard in a dedicated process (no OS/network sandbox qualification); the model library also receives local-only path/CPU provider. Actual model artifact download is a separate explicit test-only command fixed to one public revision. Real device resource profile, concurrent work with other services, GPU inference and private usage still need independent owner-side verification.

## Actual CPU experiments (Linux, synthetic)

Read both corpora and queries before measuring. Two independent corpora (distinct topics and closely related data). No thresholds chosen from the first experiment, no tuning or retries selecting best results. The literal system does not claim semantic retrieval; 0 exact full-phrase matches on intentionally paraphrased queries is expected, not proof it is a poorer exact system.

| Metric | Distinct topics | Closely related holdout |
|---|---:|---:|
| Selected reviewed quotes | 7 (+1 unselected) | 8 |
| Positive reformulations (Chinese/Japanese/English) | 14 | 12 |
| Exact lexical related hits | 0 | 0 |
| Semantic correct related top 1 | 14/14 | 9/12 |
| Semantic correct related top 3 | 14/14 | 10/12 |
| Unsupported/contradictory questions ranked anyway | 6/6 | 4/4 |
| Explicit CPU model load | 2468.51 ms | 2292.00 ms |
| Median ranking incl. source revalidation | 213.305 ms | 222.49 ms |
| Process high-water RSS | 997,156 KiB | 996,680 KiB |
| Actual separate CLI agrees, source DB hashes unchanged, withdrawal denied | yes | yes |

Linux peak RSS includes the full parent process and workflow stack, not GPU, not measured per model nor a bound on other systems/children. Timing sampled during isolated synthetic lab, no actual personal hardware claim. Initial and final separate full probes both agree in counts, retained for reproducibility rather than best-score selection:
- [initial distinct](../evidence/semantic/initial-distinct-linux.json), [initial hard](../evidence/semantic/initial-hard-linux.json)
- [final distinct including actual CLI](../evidence/semantic/distinct-linux.json), [final hard including actual CLI](../evidence/semantic/hard-linux.json)

Important negative results: related train entries with wrong time can have cosine ~0.955877; mismatched battery charge/discharge entries ranked first (two positive failures), so **not truth-qualified, no automatic filtering of contradictions, no automatic use in answers**. The model is a low-GPU-cost suggested source finder only. A stronger independent holdout, relevant candidate abstention, numeric/temporal contradiction robust grounding and evidence selection must be qualified separately prior to any automatic mode; prioritize existing exact source/structured lookup and independent truth gates.

## Reproduction and actual CI

```sh
# Dedicated clean disposable venv (not installed into existing instance).
python -m pip install -r requirements-semantic-lab.txt
python -m pip check
python -m docs.research.experiments.fetch_public_semantic /tmp/new-public-minilm
python -m docs.research.experiments.semantic_memory_probe /tmp/new-public-minilm --check-probe --output semantic-distinct.json
python -m docs.research.experiments.semantic_memory_probe /tmp/new-public-minilm --hard --check-probe --output semantic-hard.json
python -m unittest discover -s tests -v
```

After creating a disposable file lab and explicitly reviewing/remembering source evidence via the previously documented workflow:
```sh
python -m cognitive_os.file_semantic ROOT --public-model-dir /tmp/new-public-minilm --select entry:1 --query "related phrase"
```

CI adds separate Windows/Linux CPU jobs with direct explicit verified public download, both independent probes, read-only CLI differential, conditional skip of optional packages in base runtime, full regression; upload only synthetic result JSON, never model files. Probe minimum top-3 checks are smoke floors, not release/truth qualification; negative candidate behavior is deliberately preserved in assertions. Actual SHA-specific CI status recorded separately in PR #6. Independent model/device with actual real private context is not part of this qualification.

### Exact head 0f9f051 verified across platforms

[12/12 successful jobs](https://github.com/chenzihuan67/cognitive-os/pull/6/checks) for `0f9f0515b9308aaeeb454550be13d75f1c8f00d1`; actual [Windows CPU job](https://github.com/chenzihuan67/cognitive-os/actions/runs/50645664957/job/156275577361), [Linux CPU job](https://github.com/chenzihuan67/cognitive-os/actions/runs/50645664957/job/156275577625). Persisted actual reports from job logs: [Windows distinct](../evidence/semantic/ci-0f9f051-windows-distinct_topics.json), [Windows hard](../evidence/semantic/ci-0f9f051-windows-closely_related.json), [Linux distinct](../evidence/semantic/ci-0f9f051-linux-distinct_topics.json), [Linux hard](../evidence/semantic/ci-0f9f051-linux-closely_related.json); both platforms exactly reproduced 14/14 distinct top1, 9/12 hard top1, 10/12 hard top3 and all 10 unsupported queries still ranked. Windows process peak working set 917,312 / 916,524 KiB; Linux runner parent RSS 1,004,540 / 1,004,372 KiB. No private local/GPU qualification.
