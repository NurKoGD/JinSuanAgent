# Data and Knowledge Ingestion Implementation Plan

> Execute inline with superpowers:executing-plans; use tests before each behavioral change. User approved this milestone on 2026-11-29. Work in the existing independent JinSuanAgent repository; do not commit or alter the old application.

**Goal:** Import company knowledge with physical-page citations and replace business datasets through validated, previewed, immutable versions.

**Architecture:** Store import previews and immutable dataset payloads in SQLite. Activate pointers transactionally. Bind every run (including interrupted continuations) to one version; keep proposal snapshots separately. Existing Catalog serves an immutable version and continues supporting legacy fixtures. PDFs remain knowledge, never catalog or prices.

**Tech Stack:** Existing Python/FastAPI/Pydantic/LangGraph/SQLite; pypdf for text pages, openpyxl for XLSX input, standard csv/Markdown parsing, local browser UI.

## Contracts and Files

- `jinsuan/ingestion.py`: named byte uploads; CSV/XLSX table parsing, canonical-to-source field mappings, PDF/Markdown provenance and bounded chunks. Formula cells rejected. Physical PDF page starts at 1. Image-only pages fail the batch and request OCR. Normalize Unicode compatibility characters for search while preserving verbatim source text.
- `jinsuan/datasets.py`: SQLite previews, sources, version payloads, active pointers; whole-batch validation and source-kind isolation. Same dataset cannot change source kind. Every import is a complete replacement, never merge fallback. Empty/missing prices allowed with explicit warning; expired/overlapping/unsupported supplied prices rejected. Revalidate validity at activation.
- `jinsuan/data.py`, `models.py`: evidence hash/page/classification/conflict metadata; version-aware catalogs; at most three compared candidates to stay within the existing eight-tool budget, retain additional candidates separately.
- `jinsuan/service.py`, `agent.py`, `model.py`: run version pinning, legacy migration, dynamic provenance labels, immutable proposal history, source conflict notice.
- `jinsuan/api.py`, `static/data.*`, `static/app.js`, `static/index.html`: data page for uploads/mappings/preview/activate/restore, dataset selection, citation source downloads and history.
- `demo/expanded/`: eight offerings/prices, twenty FAQs, six synthetic compatibility notes, twelve consultation examples, replacement pack and invalid examples. Preserve old three-offering fixtures.
- `scripts/seed_company.py`: explicitly ingest the two user PDFs into a new synthetic business snapshot; preserve originals and archive source bytes in SQLite. Never read company PDFs into price fields.

## Tasks

- [x] 1. Add failing import tests: mapped CSV and XLSX, PDF physical pages/hash, scanned PDF rejection, malformed/duplicate IDs, invalid unit, expired/overlapping price, source-kind mismatch, complete replacement isolation.
- [x] 2. Implement parsers and immutable SQLite store; run targeted tests after observed failures. Verify preview cannot mutate active state and invalid batch cannot activate.
- [x] 3. Add failing service tests: price 6 to 7 yields new 1120 vs old 960, interrupted resume retains old version, restart/restore works, enterprise data never borrows demo. Implement run pinning and proposal history.
- [x] 4. Expand synthetic assets independently and validate all records, expected counts and scenario expectations. Include all candidate records while comparing at most three per run.
- [x] 5. Add API tests and implement bounded uploads, previews, activation, source retrieval and history. Add data UI and consultation dataset/version indicators.
- [x] 6. Ingest original PDFs locally, verify page counts and source hashes, inspect key citations/conflicting dates. Run real-model source and cost smoke tests.
- [x] 7. Browser-check upload/preview/activation/restore and citation flow at desktop/mobile sizes. Run full tests, dependency check; save reports/screenshots and update README/progress with actual outcomes and limits.

Completed 2026-11-29: 113 automated checks, six live-model smoke cases, isolated HTTP/browser import and citation workflow, eight responsive layouts, JavaScript syntax and dependency checks. Evidence and limits are recorded in `docs/progress.md`; this does not constitute the later 30-case three-round evaluation.

## Verification Examples

`pytest tests/test_ingestion.py tests/test_datasets.py -q` must reject wrong unit and synthetic-to-company relabeling.

`pytest tests/test_data_versions.py -q` must prove a new run calculates `1 * 8 * 20 * 7 = 1120.00` while stored old proposal remains `960.00`, even after restart and restoring the previous active pointer.

`pytest -q` must keep the existing 35 checks passing. Browser checks use separate labeled test data and avoid leaving an experimental dataset active for the user.

## Acceptance and Limits

Shared company background is included only explicitly in each snapshot and visibly classified as company material, independent from synthetic service/price provenance. Import classification is a declared origin, not third-party authenticity verification. No OCR, arbitrary pricing rules, vector service, Word export or completed internship narrative in this milestone. Dates in company source text are source claims; conflicting schedules are cited together and left unresolved.
