# Issuance confirmation and authoritative CSV (Subtask 16.6)

This document describes the service contracts implemented in Subtask 16.6.
Subtask 16.7 connects them through the separate official issuance UI; see
[official-workflows.md](official-workflows.md) for current actions and distribution
safeguards. The preparation-only compatibility window remains disabled for issuance.
Tests inject synthetic registry/Google transports; hosted acceptance is not established.

## Components and public interfaces

- `issuanceEvidence.py`: completed-status eligibility, exact issuance-row checks,
  reservation/commit association validation and SQL commit fingerprint v1.
- `issuanceJournal.py`: explicit schema-3 capability, immutable commit documents,
  append-only confirmation history and independent delivery receipts.
- `issuanceConfirmation.py`: `IssuanceConfirmation(journal, auth, client, renderer)`;
  `confirm(batch_id, csv_destination=..., publication_destination=None)`,
  `reconcile(batch_id, ...)` and **explicit** `replay(batch_id, ...)`.
- `issuanceFiles.py`: `ArtifactPublisher(journal, auth, client).publish(batch_id,
  output_directory)`; returns safe state/count and separately accessible paths.
- `issuanceCsv.py`: `IssuanceCsvService(journal, auth, client).export(batch_id,
  output_directory)`, shared by automatic export and manual re-export;
  `list_completed(limit=25, offset=0)` uses the actual bounded list endpoint.
- `issuanceWorkflow.py`: `IssuanceWorkflow(journal, auth, client, staging=...)`;
  `start(preparer, prepared, csv_destination=..., publication_destination=None)`
  composes existing preparation/reservation/rendering with confirmation/delivery;
  `resume(batch_id, ...)` resumes the original durable operation.

Use `IssuanceJournal(optional_path)` when opting into issuance. It retains the
existing per-user LOCALAPPDATA default and privacy rules. `journal.issues(project,
issuer)` inventories commit operations, including confirmed batches with pending
delivery. `deliveries(project, actor, batch_id)` returns scoped receipts.
The official UI obtains a current authorized identity before inventory and
inspection. Returned properties are defensive copies. Reprs omit documents,
file paths and row data.

`ConfirmationResult.confirmed` indicates durable authoritative evidence, with
independent `publication` and `export` stage results. A delivery failure cannot
turn confirmed issuance into unissued state. Direct service exceptions have safe
codes; composed stage failures expose safe state/count, never raw exceptions.
`WorkflowError` gives the stopped stage and original batch UUID and can retain
safe structured reservation error classification. Use that UUID for resume.

Repeated `start` on the same live preparation resumes its associated batch,
including after delivery failure. After restart, use durable inventory and
`resume(original_batch_id)`. Identical unresolved preparation reuses its
recorded UUIDs. Changed preparation cannot recover the original operation.
Replay of a missing reservation or a still-reserved sealed commit requires its
own confirmed action. A previously unsent prepared reservation uses the
separate explicit **Continue prepared reservation** action.

## Schema, immutable evidence and states

New base `RecoveryJournal` users still initialize schema 2; `IssuanceJournal`
transactionally upgrades validated schema 2 to schema 3. Schema 1 follows the
existing validated 1-to-2 migration, then 2-to-3. The official workspace uses
`DistributionJournal`, which upgrades to schema 4 for outbound delivery.
Base readers recognize schema 4. Prior reservation and render history is preserved. Failed
migrations roll back; incompatible/damaged schemas fail closed, never recreate.

Schema 3 adds `issuance_intents`, `issuance_events`, `delivery_receipts` and
`delivery_events`, plus immutable-identity/history triggers. Existing SQLite
FULL synchronous, bounded locking, parameterized queries and short transactions
remain. No SQLite transaction spans rendering, filesystem verification or HTTP.

A commit document seals the exact version-1 manifest, separate staged file
associations, original reserved snapshot, render attempt/base revision, dimensions
and initial output selections. Immutable SQL triggers, canonical-document hashes,
full nested validation and revision compare-and-set protect it. A different
manifest cannot replace it, including after an uncertain outcome. Sealing also
blocks rerendering and conflicting reservation dispatches for that operation.
The controlled sealed abandonment path requires the latest durable
`EVENT_UNAVAILABLE` commit rejection and fresh authorized, same-generation
reserved status. See [controlled sealed recovery](critical-recovery-remediation.md#controlled-sealed-recovery-1682a2).
Dispatch atomically requires the original reserved operation revision/snapshot
as well as the commit revision. A competing local reservation-state change blocks
the stale worker before POST; it cannot silently rebind the sealed document.

Commit states are `commit_intent`, `commit_dispatching`, `commit_uncertain`,
`commit_rejected`, `confirmation_blocked` and sticky `confirmed`. Dispatch may
only follow a sealed intent or explicitly reconciled replay; no second worker
can take over a live dispatch. Confirmation requires validated evidence in the
same transaction as its history. Confirmed state cannot transition backwards.
A later conflicting registry response blocks delivery and raises rather than
reporting unissued status. The original reservation is then marked
`completed_observed`, releasing its issuer reservation guard. If that separate
acknowledgment fails, confirmed evidence remains and reconciliation repairs it.

Rendering states remain separate. Before sealing only, fresh reservation status
may append a local reservation revision; resumption then uses a new private
non-overwriting render attempt with the same registry identities. Old files and
history remain. Verification-failed artifacts require explicit renderer recovery,
not automatic replacement. Once sealed, no new render attempt is allowed.

Each delivery has `pending`, `failed` or `complete` state independent of issuance,
with append-only history and revision guards. File finalization must precede its
complete receipt. Later integrity failure may mark delivery failed; it does not
erase historical successful receipt events or authoritative issuance.

## Confirmation contract and generation fencing

Within `renderer.verified_manifest(batch_id)`, all staging directories/files and
the process-held batch lock remain pinned through sealing, dispatch, response
validation and confirmation persistence. Current authorization is checked again
before POST. The request body is the manifest itself, exactly
`{version: 1, intent_hash: ..., artifacts: [...]}`; each artifact has only item_id,
certificate_id, code_id, format, sha256, byte_count and filename. Original batch,
intent hash and every association must match the persisted reservation.

Completion validation checks endpoint structure, lifecycle, complete unique rows,
recovery validation, identities/snapshots/formats, new versus existing items,
timestamps and the SQL fingerprint. New items must share the logical confirmation
time; regeneration retains original issued_at and authoritative rendering data.
No local issuance timestamp is constructed. Previously recorded completion pins
its fingerprint, confirmation time and exact authoritative rows.

`commit_fingerprint` mirrors the restricted v1 JSONB contract in
`20261109000600_batch_access_and_limits.sql`: UUID values normalized, hashes lower,
server ordinal added, artifacts ordered by ordinal/format, JSONB key order and
spacing, SHA-256 over UTF-8. It is **not** a general PostgreSQL JSON serializer.
An independently spelled ASCII golden fixture checks its wire representation.
No live PostgreSQL/hosted interoperability test was performed.

Project origin and original issuer UUID scope local recovery; session revisions
and context versions fence in-flight work but are not durable ownership. A fresh
same-issuer session can resume. An administrator cannot adopt another issuer's
local operation. Mutating replay requires the original generation and a current
valid reservation/year. Historical completed batches can be read/exported under
the current generation only when current SQL validation exposes eligible rows;
their historical generation never becomes the current request fence.

## Ambiguous outcomes and restart

Dispatch state commits before POST. A crash there is potentially ambiguous even
if the socket had not yet sent data. Timeout, malformed success, unknown/server
failure and SERVICE_UNAVAILABLE do not prove rollback. Existing registry-client
classification determines definitive rejections. Rollover may commit retirement
while returning a rejection, so it blocks confirmation instead of assuming rollback.
Stale session/context responses never establish cancellation.

`reconcile` performs GET on the original batch UUID. Valid completed status can
restore evidence without local artifact files or another commit. A reserved
status leaves reconciliation required; it does not automatically replay. Missing,
inaccessible, conflicting, retired or recovery-blocked status cannot confirm.
`replay` explicitly checks fresh reserved status, same generation/year, original
manifest and original pinned files before dispatching the identical manifest.
Completed replay uses GET reconciliation instead of another POST. No automatic
abandonment, replacement UUID or replacement manifest is provided.

## Filesystem publication and delivery recovery

Publication requires fresh eligible authoritative status, same-issuer local
confirmed evidence, the committed manifest, and verified staged files. It hashes
actual source bytes, checks byte counts/type/dimensions and pins all source files
through copying. Missing or modified local files block publication while leaving
authoritative CSV eligibility independent.

An explicit output root contains a dedicated directory
`gdg-issuance-<12-character-project-hash>-<batch-uuid>` with exact public-code JPG/PDF
filenames. CSV uses `issuance-<12-character-project-hash>-<batch-uuid>.csv` in its
selected root. No participant names/emails are path identifiers. Destination
syntax rejects traversal, UNC, repository paths, alternate streams, device names
and Windows aliases. Pinned ancestor handles reject reparse points/path changes;
pinned files reject hardlinks and deny write/delete sharing. Services are Windows
specific, matching the existing staging contract.

A scoped receipt first records the expected association/hash/count and observed
target absence, **before directory creation or writes**. A random exclusive
temporary file is flushed/fsynced, then renamed without overwrite on Windows.
The finalized file is pinned and compared to exact expected bytes before receipt
completion. Unknown existing files are collisions even when their bytes match.
Recovery reuses only files whose prior absent-target receipt, association and
exact integrity match. If finalization succeeds but receipt acknowledgment is
lost, reload, verify and finish that receipt. Partial publication retries reuse
verified receipt-owned outputs and copy remaining files without another commit.

Temporary/orphan files and staged artifacts are never automatically deleted.
SQLite and file fsync do not provide one atomic cross-resource transaction or
guaranteed survival of faulty hardware/power loss. Pinning protects active
operations, not files after handles close. Destination filesystem semantics and
ACLs remain the operator's responsibility. This is not encryption at rest or
protection against a malicious process running as the same Windows user.

## CSV contract and manual re-export

Every export retrieves fresh authorized batch status, validates completed metadata,
`recovery_validation_required == false`, nonempty issuance_rows, exact coverage,
unique certificate/code identities and consistency with item snapshots. Where
local evidence exists for that issuer, it must also be confirmed and match the
immutable commit. An unrelated admin's local operation is never adopted.

The only format is standard csv.writer output, UTF-8 without BOM, LF records,
with exactly these columns in this order:

```csv
code,email,issued_at
```

Values and row order come exclusively from authoritative issuance_rows. There is
one row per certificate, independent of JPG/PDF count. Delivery email is retained
exactly; timestamps retain UTC `Z` and all six fractional digits emitted by SQL
`US`, including original regeneration times. Invalid/duplicate/inconsistent rows
fail rather than being deduplicated or reconstructed from local participants,
filenames or reservation data. Correct quoting does not neutralize spreadsheet
formula interpretation: permitted email punctuation may begin with `=`, `+`, `-`
or `@`. Consumers should import as text; the interchange format deliberately
does not prefix or alter registry values.

Automatic export follows durable authoritative confirmation, independently of
publication outcome. Failure leaves issuance confirmed; reconcile/export can
retry without reservation or commit. Manual `.export` uses the same format and
fresh authorization, even without a local reservation/render journal, where SQL
permits the requesting issuer or registry administrator access. This trusts
authorized SQL status; without a local manifest it cannot independently recompute
the batch's artifact fingerprint. No unsupported endpoint is invented. Listing
limits remain 1..100 and offsets 0..10000, with server next_offset.

`samples/certificate_issuance_sample.csv` contains reserved-domain synthetic data
and six-digit UTC precision. It is not evidence of real issuance.

## Privacy and verification boundaries

Commit evidence/journal contains participant PII and output selections, not tokens,
passwords or raw sensitive errors. Existing per-user local storage restrictions
apply. Published artifacts, CSVs and interrupted temporary files also contain
personal data; explicit destinations need appropriate access/retention controls.
Deleting a SQLite row/file is not assured erasure from SQLite free pages, backups,
filesystem history or SSD storage. No automatic retention/deletion is implemented.

The official UI uses worker threads and explicit recovery actions. Official
Gmail and owner-only Drive delivery revalidate issuance, local publication
evidence and files. SQLite, staging and exports are unencrypted. External
delivery has no exactly-once guarantee. See [official workflows](official-workflows.md).

The desktop fixture server in `tests/test_issuance_confirmation.py` computes
the fingerprint with the desktop implementation. The JSONB golden fixture in
`tests/test_issuance_evidence.py` was handwritten. A later isolated
PostgreSQL-generated fingerprint comparison is required. Hosted interoperability,
actual two-computer acceptance and native non-Windows acceptance remain outstanding.

Original Subtask 16.6 verification: 90 focused tests passed and full regression
confirmed 566/566 passing (all previous 476 plus 90 new; zero failed/skipped/errors).
Tests use real temporary SQLite/JPG/PDF/CSV files with mocked registry transports,
including lost responses, persistence failures, races, partial publication,
historical generation, regeneration and manual export without local artifacts.
The existing Windows .venv ran with bytecode, pytest cache and third-party plugin
autoload disabled and fresh writable external --basetemp directories.
