# Proposal editing and Word export

Approved scope: edit human annotations on an immutable generated proposal, retain
revision history, and export the selected revision as a traceable Word document.
All acceptance fixtures are synthetic and isolated from the primary dataset.

## Contract

Base path: `/api/consultations/{thread_id}/proposals/{run_id}`.

- `GET /document?revision_id=...`: original when omitted; returns `thread_id`,
  `run_id`, `base_created_at`, `proposal`, `fields`, `revision_id`,
  `revision_number`, `created_at`, `latest_revision_id`, `revisions`.
- Editable `fields`: `title`, `customer_name`, `author`, `summary`, `notes`,
  `selected_offering_id`. All strings; selection must match a snapshot candidate
  or be empty. No computed or source fields can be overwritten.
- `POST /revisions`: `{base_revision_id, fields}`. Appends a revision; initial
  base is `generated`. A stale base returns 409. Unknown/scoped IDs return 404.
- `GET /export.docx?revision_id=...`: exports exactly the requested revision,
  original by default. No current catalog or pricing reads during export.
- Revision summaries: `revision_id`, `revision_number`, `created_at`; includes
  `generated` with number zero, then saved revisions in ascending order.
- `/proposal?thread_id=...&run_id=...`: editor and read-only snapshot preview.
  Original plus saved versions selectable; explicit save creates a revision.
  Dirty edits must be saved or discarded before downloading a selected version.

## Tasks

- [x] Add append-only revision storage and validation with focused failing tests.
- [x] Add Word builder including requirements, costs, provenance and limitations.
- [ ] Add API routes and connect consultation history to the editor.
- [ ] Add editor with revision, dirty, loading, conflict and error states.
- [ ] Exercise isolated synthetic acceptance cases and inspect rendered Word pages.
- [ ] Run regression checks, review, update documentation and restart primary app.

## Verification

Cover persistence/reload, two-tab conflict, thread/run ownership, payload
tampering, original immutability, historical prices after dataset activation,
no-match/missing-price/budget-exceeded exports and safe text. Browser-check edit,
save, reload, revision switch, download and responsive layouts. Open every page
of the rendered sample before claiming document layout verified.
