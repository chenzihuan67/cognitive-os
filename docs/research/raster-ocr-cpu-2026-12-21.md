# Owner-selected raster OCR candidate (2026-12-21 JST)

Independent increment after exact `0f9f0515b9308aaeeb454550be13d75f1c8f00d1` accepted by 12/12 actual Windows/Linux jobs. User wants a file-processing assistant that remains viable on a fixed desktop, not a permanent GPU service. Existing PDF text extraction is not OCR; this is an explicit PNG/JPEG first step, not automatic OCR of all sources or scanned PDFs.

## Actual open-source reuse and choice

- Inspected [tesserocr v2.13.0 / fa31d7e2eed28f98d9f9ebf7131de21892decaa0](https://github.com/sirfz/tesserocr/tree/fa31d7e2eed28f98d9f9ebf7131de21892decaa0), MIT. Actual [PIL image to in-process native pix implementation](https://github.com/sirfz/tesserocr/blob/fa31d7e2eed28f98d9f9ebf7131de21892decaa0/tesserocr/tesserocr.templ.pyx#L1874-L1902), [result iterator](https://github.com/sirfz/tesserocr/blob/fa31d7e2eed28f98d9f9ebf7131de21892decaa0/tesserocr/tesserocr.templ.pyx#L2454-L2465), [BoundingBox](https://github.com/sirfz/tesserocr/blob/fa31d7e2eed28f98d9f9ebf7131de21892decaa0/tesserocr/tesserocr.templ.pyx#L663-L686), actual Tesseract 5.5.4 / Leptonica 1.87.0 observed in Linux wheel. Downloaded actual CPython 3.13 Windows x64 wheel (contains Tesseract and Leptonica DLLs, not traineddata), so in-process native worker fits existing Windows one-process Job Object better than launching an external EXE. No new system service, no GPU, no PATH discovery or executable path from model. Reuse existing worker_limits.py (Linux address space/CPU, Windows job assignment/commit/process count); actual OCR child is the same bounded parser pattern, not arbitrary native executables.
- Actual [Tesseract tessdata_fast 87416418657359cb625c412a48b6e1d6d41c29bd](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd), Apache-2.0; downloaded and verified English, Japanese, Simplified Chinese. Exact SHA/size pinned in `ocr_worker.DATA`, independently fetched twice (git source and explicit downloader).
  - eng 4,113,088 B, SHA256 `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`.
  - jpn 2,471,260 B, SHA256 `1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d`.
  - chi_sim 2,469,156 B, SHA256 `a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730`.
- Actual pinned tesserocr 2.13.0 + Pillow 13.0.0 in separate venv, pip check passes; use mature decoder and OCR, no new normal runtime dependency. Public language files only 9,053,504 bytes total, not committed. Dedicated downloader known files/revision only. Synthetic images are our own text rendered with available Noto Sans CJK; saved compact base64 fixtures solely for identical pixels across platforms, no actual personal source or private font/model configuration.

## Implementation, resource and integrity limits

- Owner lab explicitly opts into `file_cli ingest --ocr-image`, flat selected PNG/JPEG only max 4 MiB/file, 8 files and 32 MiB batch. Existing normal file formats/1 MiB and streaming TXT lane remain separate. `file_cli ocr --select BATCH:N --language eng|jpn|chi_sim --public-tessdata DIR` exactly one explicit occurrence. Archive source SHA/manifest/history verified, no arbitrary source path, no service, no auto remote model. Source stored by existing Vault and no new OCR copy/index after retrieval; OCR is ephemeral returned text and pixel box, not stored fact.
- Native isolated parser process only Linux/Windows, 512 MiB existing per-worker resource limit (Linux AS / Windows commit), existing 10 CPU seconds, 20 wall seconds, OMP thread options 2 (not exclusive OS CPU cap). Uses stripped temp environment, -I, exact public data directory/pinned hashes before inference, 8 million pixels max, no animation/multi-frame or EXIF orientation change, explicit format matching. Image content input max 4 MiB, response max 1 MiB, up to 512 lines / 65,536 total characters / 2048 chars per line, validated bounds and engine confidence. Reject malformed/unsupported images, timeouts, over-limit or altered source; no partial false success; no model tools, network/ACL or hostile-host OS isolation qualification. Input screenshots still may contain arbitrary untrusted text; do not execute their instructions.
- OCR text is a *candidate transcription*, not exact document truth. Pixel bounding box and engine confidence (not probability of truth) are separate from original source SHA/manifest. Empty lines after processing mean no text detected, not verified blank image. Original medical/legal/financial or other high-consequence text cannot be assumed correct. Scanned PDF rasterization/multipage/rotation/form layout, language auto-detection, real device/image corpus and automatic integration are deliberately not included; old exact retrieval/structured lookup unchanged.

## Real synthetic results (Linux, same pixel fixtures)

[Initial actual results](../evidence/ocr/initial-linux.json), [final actual results](../evidence/ocr/final-linux.json). Full explicit lab ingest -> owner selected OCR -> raw output and coordinates -> separate CLI differential, Vault DB unchanged -> withdrawal refused. Three-language actual native engine, plus JPEG, strong blur/downsample, malformed image, wrong declared format, oversized dimensions. Cleared bad input negative gates. First and final samples agree.

| Language | Clean PNG exact raw string | Whitespace-only normalized comparison | JPEG | Severely blurred/downsampled |
|---|---|---|---|---|
| English | yes | yes | same clean text | no text |
| Japanese | no (extra spaces) | yes | same spaced text | no text |
| Simplified Chinese | no (extra spaces) | yes | same spaced text | no text |

Actual engine outputs not normalized for the owner; whitespace normalization used only as an explicitly limited test oracle. Three clean requests around 244–359 ms on lab CPU including worker startup and source validation. Final observed Linux waited children peak RSS 79,720 KiB (incl CLI child process; not physical device measurement or global resource cap). Blurred samples' empty output is **failure to recover text**, not three correctly read blank images. Keep negative evidence. No claim of OCR production quality based on three simple fixtures.

## Reproduce

```sh
python -m pip install -r requirements-ocr-lab.txt
python -m pip check
python -m docs.research.experiments.fetch_public_ocr /tmp/new-public-tessdata
python -m docs.research.experiments.ocr_probe /tmp/new-public-tessdata --output ocr-synthetic.json
python -m unittest discover -s tests -p test_file_ocr.py -v
python -m cognitive_os.file_cli init /tmp/butler-files-lab-ocr-demo
# Owner copies a known synthetic PNG or JPEG into the disposable inbox.
python -m cognitive_os.file_cli ingest /tmp/butler-files-lab-ocr-demo image --ocr-image
python -m cognitive_os.file_cli list /tmp/butler-files-lab-ocr-demo image
python -m cognitive_os.file_cli ocr /tmp/butler-files-lab-ocr-demo --select image:1 --language jpn --public-tessdata /tmp/new-public-tessdata
```

Separate CI native OCR Windows/Linux actual wheels + public data download/hash validation + synthetic probes + full inherited regression. Only synthetic result JSON artifact. Exact head, conditional skips, Windows/Linux actual results and risks recorded in PR #6; no main/product merge, real local/GPU model or existing instance work.

## Scanned-only PDF extension (after raster baseline 99b07e1)

The actual raster-only baseline passed both Windows and Linux native OCR jobs: [Windows](https://github.com/chenzihuan67/cognitive-os/actions/runs/50646574124/job/156278425512), [Linux](https://github.com/chenzihuan67/cognitive-os/actions/runs/50646574124/job/156278425810). Retained [Windows raw synthetic report](../evidence/ocr/ci-99b07e1-windows.json) and [Linux report](../evidence/ocr/ci-99b07e1-linux.json) from actual job logs. Same clean 3/3 whitespace-normalized / only English raw exact, all 3 degraded images failed to recover. Windows clean ~257–289 ms, Linux CI ~196–211 ms. This establishes native worker execution on the runner, not actual personal hardware or OCR quality on real documents.

Then actually checked out [pypdfium2 5.15.2 / a618c900bc03ab071e5ee8aea3c196a935cfa8a7](https://github.com/pypdfium2-team/pypdfium2/tree/a618c900bc03ab071e5ee8aea3c196a935cfa8a7), Apache-2.0/BSD-3-Clause wrapper, PDFium BSD-style with bundled component notices. [Document accepts in-memory bytes and optional password](https://github.com/pypdfium2-team/pypdfium2/blob/a618c900bc03ab071e5ee8aea3c196a935cfa8a7/src/pypdfium2/_helpers/document.py#L57-L90); [render creates a bitmap at given scale, with forms/annotation options](https://github.com/pypdfium2-team/pypdfium2/blob/a618c900bc03ab071e5ee8aea3c196a935cfa8a7/src/pypdfium2/_helpers/page.py#L353-L480). Actual Linux wheel pypdfium2 5.15.2 / PDFium 159.0.8149.0. Reuse true native PDFium in the same worker and existing tesserocr, **no shell renderer or whole-document raster loop**. The first integration attempt hit PdfPage context-manager TypeError; corrected to explicit closing page/bitmap and actual successful native worker. Pin pypdfium2 in OCR-only venv, plus existing exact pypdf 6.21.4 to assert absence of text layer and create synthetic negative PDFs. Pillow/Tesseract/PDFium are still normal-runtime optional.

- New `--ocr-pdf` explicit disposable flat batch of PDF only, 4 MiB/file, 32 MiB total; ordinary PDF text extraction not changed. Owner must provide `--page N` 1-based; 1–32 pages per document, only requested in-range page rasterized, nominal scale 2 / 144 DPI for standard PDF points, dimensions checked finite and bounded to 8 Mpx before render. As upstream notes, custom PDF user-units may alter physical DPI interpretation; coordinates are pixels of the rendered page, **not source PDF point positions or verified exact text**. No forms initialization, annotation drawing disabled, no password provided; even empty-password encrypted documents refused using actual security-handler revision check. Both page number and count returned and validated against request.
- Existing trusted owner lab/whole object hash/history/withdrawal, existing same 512 MiB worker resource mode and 10 CPU seconds/20 wall seconds remain. No automatic rasterizing all pages, no generated OCR facts or backing persistent index; real scanned PDFs with complex layout/rotations, very heavy or protected/encrypted documents, quality thresholds and host ACL/network isolation not qualified.
- Actual Linux [scanned 3-page PDF probe](../evidence/ocr/pdf-linux.json): synthetic PDFs rebuilt from the three identical images; pypdf independent parser confirms all pages lack embedded extractable text; actual selected page 1/2/3 via PDFium→Tesseract normed language text 3/3, raw CJK spaces still present. 212–239 ms/page sample, 85,048 KiB waited-child RSS high water (lab only). Separate actual CLI on selected page 2, source DB unchanged, exact same source SHA in all page receipts, withdrawn PDF denied, seven invalid/protected/overrange cases refused (missing/zero/out-of-range page, empty-password encrypted PDF, oversized geometry, 33 pages, invalid PDF). Three badly blurred raster cases still failed and retained.
- Explicit local reproduction after using previous OCR model/data setup:
  ```sh
  python -m cognitive_os.file_cli ingest ROOT scan --ocr-pdf
  python -m cognitive_os.file_cli list ROOT scan
  python -m cognitive_os.file_cli ocr ROOT --select scan:1 --page 2 --language jpn --public-tessdata /tmp/new-public-tessdata
  python -m docs.research.experiments.ocr_probe /tmp/new-public-tessdata --output ocr-synthetic.json
  ```
  Normal runtime does not import pypdfium2. Existing OCR CI now tests raster and native scanned PDF, full actual results for this later exact SHA in PR #6.
