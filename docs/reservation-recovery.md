# Persistent reservation recovery (Subtask 16.4)

The reservation journal migrates older schema-1 storage to schema 2. New official
intents use `gdg-official-v3`, with exact supported `gdg-official-v2` profiles for
historical work. Baseline-only v1 asset intents remain immutable and readable and
lack an official ID rendering contract. See [official rendering](official-rendering.md).

The coordinator remains a reservation/reconciliation service. Subtasks 16.6/16.7
extend persistence to schemas 3/4 and compose these operations with rendering,
confirmation, export and distribution through the connected official UI. See
[official-workflows.md](official-workflows.md). The coordinator performs in-memory
render preflight. Artifact staging, commit, export and distribution belong to
separate services.

## Storage, privacy and durability

`RecoveryJournal()` defaults on Windows to
`%LOCALAPPDATA%/GDGoC-BME/CertificateGenerator/recovery.sqlite3`, verified against
the native Windows Local App Data Known Folder. It fails closed
without a usable per-user local-app-data origin, or for repository/shared UNC/
recognizable cloud locations. No temp-directory fallback is used. Explicitly
inject an external path for tests. The production location was not created or
used during this implementation.

New Windows directories/files inherit the user's existing LocalAppData ACLs;
existing Windows permissions are not modified. Private 0700/0600 creation modes
also apply on systems supporting POSIX permissions. This does not independently
audit enterprise ACL changes, mapped drives, backup agents or every sync provider.
Operators must ensure the user profile/local directory is restricted appropriately.
This is ordinary SQLite, **not encryption at rest**. Another process running as
the user or an administrator can access the data. Stronger encryption/OS vault
integration is outside this phase; no encryption dependency was installed.

The journal contains names, delivery emails, source rows, event/display snapshots,
local asset paths and identifiers. It stores no password, access/refresh token,
publishable key, privileged key or raw exception response. Errors/reprs omit PII;
explicit record/mapping inspection returns PII to an authorized service caller.
Do not log those returned dictionaries. Transition diagnostics expose only safe
state/reason/timestamp metadata.

Choose a retention policy before production use. No unresolved operation is
automatically deleted, and no deletion API is supplied in this phase. History
retains prior mappings and therefore copies of PII. Deleting a database later is
not secure erasure: rollback journals, filesystem caches, backups, snapshots and
SSD behavior may retain copies. Full-disk protection and backup policy are separate
operator responsibilities; no secure-wipe claim is made.

The base reservation/render journal uses schema 2. The connected official
workflow uses schema 4 with confirmation, publication/export and outbound
delivery evidence. Operations store
immutable canonical intent JSON and digest, project/issuer binding, state/revision,
timestamps and last mapping/digest. Append-only transitions retain state and mapping
history. Intent/history SQL triggers prevent ordinary mutation of those fields.
Definitions/version are checked, quick_check runs at initialization, and reads
validate document shape/checksums, history continuity, associations and lifecycle.
Checksums detect accidental corruption, not an attacker able to rewrite the file.

Transactions use FULL synchronous durability and DELETE rollback journaling;
busy waits default to 1 second and are configurable only up to 5 seconds. Actual
durability depends on filesystem/hardware honoring flushes. Schema mismatch,
corruption, failed commits and locking raise sanitized JournalError. A damaged or
preexisting empty database is never replaced or silently initialized. There is
no automatic repair or migration of an unknown schema.

## Intent and rendering input contract

The historical baseline-only `build_intent(preparer, prepared)` calls the actual require_current interface before
and after metadata work, generates a batch UUID and one item UUID per participant,
and creates the exact `{batch_id,request}`-compatible intent. The final UTF-8 body
must fit 2 MiB. Names, email associations, source rows, formats, event and display
values are immutable. No truncation/splitting occurs. Journal recording precedes
all mutations. Identical unresolved preparation is transactionally deduplicated
while preserving its recorded UUIDs; changed intent cannot reuse a batch UUID.

Only the bundled `template_certificate_no_line.jpg` selection is currently
supported, matching the preparation UI. A custom-template catalog is not invented.
The real JPEG is verified, all four actual Latin/Arabic fonts are loaded for
validation, and SHA-256/size fingerprints cover the template, fonts and baseline
certificateEditor.py. Package versions (Pillow, arabic-reshaper, python-bidi),
FreeType/RAQM versions, Python/Unicode versions and current date locale are pinned.

`gdg-assets-v1-<SHA256>` is the deterministic profile of these actual inputs and
versioned manifest. Paths are excluded from profile identity but retained locally;
verification currently requires the same catalog paths as well as matching bytes.
The database template_sha256 is the real template byte hash, never a placeholder.
The local intent checksum is NOT the server's PostgreSQL jsonb intent_hash.

The connected workflow uses `build_official_intent()` with the versioned official
asset contract and rendering preflight. It verifies assets before dispatch and again
before rendering. The compositor requires the pinned profile and compatible
template, fonts, engine versions and locale. Unsupported historical assets block
rendering. Stored intents are immutable, and PDF metadata can vary on rerender.

## Local state machine

| State | Meaning / next actions |
| --- | --- |
| prepared | Immutable intent committed; initial explicit reserve may dispatch |
| reserve_dispatching | Dispatch committed before I/O; after crash treat as uncertain |
| reserve_uncertain | Mutation may have happened; reconcile, never blind retry |
| reserve_rejected | Definitive API rejection with no earlier unresolved dispatch. A verified missing response preserves this non-blocking state across generations. Exact-intent replay requires the original generation. |
| reserved | Authoritative mapping committed locally; not proof of issuance |
| blocked | Mapping/auth/generation/reconciliation cannot safely progress |
| abandon_pending | Explicit abandonment intent committed before I/O |
| abandon_uncertain | Abandonment may have committed; reconcile |
| retired | Authoritatively observed abandoned/expired; claims remain occupied |
| completed_observed | Authoritatively observed completed batch; no export capability implied |

`recoveryJournal.TRANSITIONS` is the legal transition table. Observation may resolve
pending/uncertain/blocked states to reserved/retired/completed_observed. Terminal
states never regress to reserved. Repeated identical observations are idempotent.
Completed history may require recovery validation and have empty issuance_rows;
that condition is retained, not interpreted as export/distribution eligibility.

Journal revisions use transactionally checked compare-and-set. Different instances
cannot dispatch the same revision twice or overwrite a newer observation. A
project/issuer guard blocks another local mutation while one is unresolved.
No transaction spans a network wait, and no process-owned lock survives a crash.
Reconciliation is always possible with fresh authority. Local guards do not replace
the registry's one-open-batch, uniqueness, idempotency and authorization checks.

## Coordinator interfaces

Construct `ReservationCoordinator(journal, auth, client)` with the existing matched
services. `RegistryClient.uses_auth(auth)` ensures the exact auth service is bound.

- `prepare(preparer, prepared)` builds and durably records intent without dispatch.
- `reserve(batch_id)` explicitly dispatches a prepared record; other uncertain
  states require reconciliation. A persisted reserved mapping is returned again
  without another mutation; later rendering must obtain current authority/status.
- `discover()` lists only the current project's original issuer's unfinished work.
- `reconcile(batch_id)` retrieves status, validates it and commits the observation.
- `replay_missing(batch_id)` requires current authorization, matching generation,
  a fresh validated HTTP 404 `BATCH_NOT_FOUND` envelope and no acknowledged
  mapping. The UI requires confirmation and reuses the batch and item UUIDs,
  immutable intent and rejection history. A rejected request alone cannot establish
  missing status. Already reserved or completed batches follow reconciliation.
- `abandon(batch_id)` explicitly checks current status, persists abandonment intent,
  then calls abandonment. Completed batches are refused. No failure/restart invokes
  this automatically.
- `inspect_reserved()` returns a bounded first page of own reserved summaries;
  `inspect_remote(batch_id)` inspects authorized own history without inventing
  local intent or asset information.

Use journal `get(batch_id, project, issuer)`, `unfinished(project, issuer)` and
`history(batch_id, project, issuer)` for deterministic scoped inspection.
Records are frozen and dictionary access returns copies. The connected UI
provides a separate abandonment eligibility review and explicit confirmation.

Mapping validation checks exact batch/client-item coverage/order/source rows,
unique server IDs and codes, original generation, formats, name/email identity,
new/existing kind, lifecycle, snapshots and pinned prior IDs/hash/timestamps.
New snapshots must match submitted values. Existing snapshots retain original
delivery/rendering values; unknown historical template/profile metadata is stored
but blocks rendering readiness rather than being overwritten.

Snapshots omit event_id and issuer_id, so the coordinator verifies authenticated
list_batches summaries too. Searches are bounded by the actual 10000-offset API
limit; unavailable metadata blocks reconciliation rather than assuming an event.
The server's first intent hash is trusted only with validated full mapping and
event/issuer evidence, then pinned for subsequent observations. The client does not
pretend to reproduce PostgreSQL jsonb canonical hashing.

## Recovery and failures

Durable identity is project origin + original issuer UUID + original generation;
tokens and ephemeral session/context revisions are never persisted. A fresh login
or refresh by the same issuer can reconcile. Another issuer cannot list/load/resume
operations, including an administrator. Publishable-key rotation for the same
project does not change durable identity.

Current auth revisions/context versions fence each in-flight action. Stale mutation
results remain ambiguous and never imply cancellation. Historical status is readable
under current context; historical generations never become request generations.
Generation changes block mutation replay and abandonment. Recovery/maintenance
controls are never overridden. Missing previously acknowledged history cannot be
recreated locally; it requires operator investigation.

A fresh, validated `BATCH_NOT_FOUND` response preserves an existing
`reserve_rejected` record when the journal proves every dispatch was definitively
rejected and there is no acknowledged mapping. The record remains non-blocking
even after a generation change, and preservation leaves the journal history
untouched. Restoring a record that earlier reads left blocked still requires a
validated missing response in its original generation and the same proof of
definitive rejection. That restoration appends a schema-4 history transition.
Older application versions that do not recognize the transition fail closed on
such a journal. Exact-intent replay still requires the original generation.

An earlier ambiguous dispatch remains unresolved even if a later replay is
rejected. The issuer guard checks this history for older journals that recorded
a replay rejection as `reserve_rejected`. Observing an existing batch follows
the authoritative lifecycle. Only authoritative abandoned or expired evidence
records retirement of a remote reservation.

### Remaining stale-generation restriction (R2-02)

An ambiguous reservation with no acknowledged mapping that remains missing after
a generation change has no supported local exit. The affected issuer may remain
blocked on that computer. The issuer must preserve the journal and contact the
registry administrator. Administrators must never instruct issuers to alter,
reset, or delete the journal.

The registry checks the current generation under a transaction lock. Its
privileged recovery function can select an older generation UUID, and a desktop
missing response cannot verify the externally recorded recovery history.
Administrators can investigate the original batch and any exposed claims under
the registry runbook. While the batch remains missing, the desktop conflict
guard stays in force. See [Registry operations](../infrastructure/supabase/OPERATIONS.md#guarantee-boundaries).

The proposed Phase 1 merge decision is to retain this fail-closed restriction and
defer additional recovery functionality. This disposition requires explicit
project-owner acceptance before merge. Administrator-attested local closure or
backend proof of generation history may be considered separately in future work.

Remote success followed by persistence failure raises instead of exposing an
unpersisted mapping. The original intent and dispatch state remain recoverable.
If SQLite committed but its acknowledgment was lost, reload and reconcile. Read
failures following a mutation also remain uncertain. Year-rollover rejection may
mean committed retirement; it is recorded as blocked/observed, never rollback.

The connected workflow uses this journal for safe reservation recovery, and
separate durable render, commit, CSV export and delivery stages. Discovery and
reconciliation never replay reservations automatically. Local and hosted evidence
are distinct, and the desktop suite uses synthetic data and injected responses.
# Controlled sealed abandonment (16.8.2A.2)

The reviewed abandonment service/UI now supports sealed commits only when the latest
dispatch has durable, validated EVENT_UNAVAILABLE/409 rejection evidence and fresh
same-generation authorized status remains reserved. The event need not be reopened.
Uncertain/in-flight commits, other codes and old generic rejection records remain
ineligible. An explicitly reviewed exact replay may obtain new definitive evidence;
reading reserved status alone cannot do so.

The immutable manifest is never unsealed, replaced or deleted. Existing append-only
issuance events retain versioned rejection/review evidence; review and abandonment
dispatch persist atomically. No schema migration is required (schema 4 unchanged).
Normal commit replay is prohibited once abandonment dispatch has begun. A reserved
response or failed read does not resolve abandonment uncertainty; explicitly review
same-batch retry or reconcile authoritative terminal/completed status.

Backend commit and abandonment take the same transactional registry-state lock.
Commit-first means abandonment must reject completion; abandonment-first means a
delayed commit cannot issue. A completed race needs full manifest/confirmation
validation, not local inference. Retired reservations are never exported/published/
distributed. Existing issued regeneration claims remain issued; only applicable
reserved claims are permanently retired. Another computer is outside local locks.
See [critical recovery details](critical-recovery-remediation.md) for source-contract
analysis, eligibility restrictions and the distinction between simulated ordering
tests and PostgreSQL integration evidence. Hosted acceptance remains outstanding.

