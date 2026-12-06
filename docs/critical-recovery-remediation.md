# Critical correctness and recovery remediation (16.8.2A)

These notes document the timestamp, rendering preflight, abandonment and
retirement contracts. See [rendering compatibility](rendering-compatibility.md)
for the profile and packaging remediation. Hosted acceptance remains outstanding.

## Timestamp identity

Lookup and issuance CSV rows use SQL's UTC `to_char(...SS.US...Z)` representation.
Reservation items include raw PostgreSQL timestamptz JSON values. Regeneration
identity validation compares valid, timezone-aware values as UTC instants, including
all six microsecond digits. Naive, malformed, overprecise or different instants fail
closed. It never rewrites lookup records, reservation snapshots, journal history or
CSV strings. CSV still exports the exact authoritative six-digit UTC string.

## Rendering preflight

`renderPreflight.preflight_prepared()` checks current preparation and frozen verified
template/font/rendering assets, then calls the actual official compositor in memory
for every recipient. Nothing is encoded, staged or allocated. It checks authoritative
historical snapshots for explicit regeneration. Normal/mixed preparation performs
bounded per-recipient event/email lookups; a failed lookup is not a missing result.
Discovered unsupported historical profiles/assets, layout failures and identity
conflicts block intent creation. A name conflicting with an existing certificate's
immutable name requires explicit regeneration using the authoritative snapshot.

`build_official_intent()` enforces this before recording new intent. The reservation
coordinator repeats verified-asset/layout checks and identity/generation fences before
initial dispatch and explicit same-UUID replay. The official controller runs this work
on its worker. Existing reservations retain strict post-reservation validation.

Lookups and reservation are separate transactions: this is not an atomic existing-only
guarantee. A concurrent issuance, asset replacement or server change can still cause a
later rejection or blocked mapping. No replacement batch is allocated automatically.

Preflight uses the applicable official compositor and profile without rewriting
stored intents. Baseline-only historical records remain readable. Supported
historical v2 requires its exact verified assets and unsupported profiles fail closed.

## Explicit abandonment of unsealed reservations

In the official window, select the original local batch UUID and choose **Check safe
abandonment eligibility**. The check performs only remote reads. If the original
reservation response was lost, it durably records the verified reservation locally
before offering abandonment. The actual abandonment control is shown
only after a successful check for the selected batch/current session. Its confirmation
explains that reserved code claims are permanently retired and cannot be reused.
Cancelling dispatches nothing. A timeout is uncertain, not cancellation; resume the
original batch to observe authoritative status.
Repeated reserved-status observations or failed reads do not clear an uncertain
abandonment into a renderable reservation. An explicit reviewed action or authoritative
terminal/completed evidence is still required.

`ReservationCoordinator.abandonment_eligibility()` returns a session/revision/hash-bound
`AbandonmentPlan`. `abandon(batch_id, plan=...)` rechecks eligibility before persisting
the dispatch boundary and sending. It requires the original issuer and project,
current normal authorized context, matching current generation, fresh authenticated
owner/event list evidence, reserved status and any previously pinned intent hash.
An administrator account cannot adopt another issuer's local operation. Unknown
remote reservations cannot be reconstructed. No failure/restart automatically abandons.

Rendering fields need not be usable to exit a known unsealed reservation. A separate
`get_batch_lifecycle()` view of the existing status endpoint validates only lifecycle
metadata. Combined with ownership/event evidence it may authorize abandonment or
recognize terminal retirement. It grants no rendering, confirmation, export or
distribution eligibility and introduces no new backend endpoint.

### Controlled sealed recovery (16.8.2A.2)

The reviewed action also permits a sealed reservation whose latest dispatched commit
has durably recorded `EVENT_UNAVAILABLE` HTTP 409 rejection evidence. No other code
is allowlisted. The evidence is versioned, request-ID/generation/manifest-bound and
validated on every load. Fresh ownership, same-generation reserved status and current
authorization are still required. The UI identifies the sealed rejected commit and
requires explicit confirmation; it never unseals or replaces the original manifest.

Review evidence and the abandonment dispatch boundary are written in one SQLite
transaction. Original manifest, reservation intent, every dispatch/rejection and
terminal observation remain immutable. Schema 4 is unchanged: validated version-1
rejection/review payloads use existing append-only issuance event evidence columns.

In-flight, ambiguous, malformed-response, timeout, SERVICE_UNAVAILABLE and nonallowlisted
rejection histories are ineligible. Reserved status alone never upgrades uncertainty
to definitive rejection. An explicit exact-manifest replay can obtain a new definitive
EVENT_UNAVAILABLE response; that does not mean an older request was cancelled.
Legacy generic rejection records without a trustworthy code also need such explicit
replay or operator investigation. No mutation is automatically retried.

Commit replay is blocked after an abandonment dispatch boundary. If status remains
reserved, keep reconciliation blocked; the issuer can explicitly review another
same-batch abandonment attempt when eligible. Completed status must pass full original
manifest/confirmation validation; expired/abandoned status records retirement, not
issuance. Publication/export/distribution eligibility is never granted by retirement.

The actual backend serializes both mutations using the registry-state FOR UPDATE
lock acquired by `authorize_reservation` (migration 2). Migration 6 checks completed
state before abandonment and permits commit only for reserved/completed batches.
Thus a competing remote commit can win, causing abandonment rejection and requiring
strict completion reconciliation. If abandonment wins, a delayed commit cannot issue.
Applicable reserved claims retire permanently; existing issued regeneration claims
remain issued. Local locks do not synchronize another computer. Desktop tests simulate
these orderings; no PostgreSQL/hosted integration was executed for this remediation.

## Terminal remote recovery

Both reservation recovery and sealed commit reconciliation recognize freshly verified
`expired`/`abandoned` lifecycle states. UI resume reports **retired**, never successful
issuance. The local reservation stops blocking new unrelated issuance. Immutable
reservation/commit records and earlier mappings remain preserved. A retirement
observation does not export, publish, distribute, reissue or automatically abandon.

Recognition of terminal historical batches does not require their original generation
to equal the current context generation. Ownership, event, original batch generation,
batch UUID and pinned hash must still agree. Inaccessible/conflicting status fails
closed. Current-generation fencing continues to apply to mutations.

Schema 4 remains unchanged. A distinctly tagged, versioned lifecycle-only JSON
projection can be appended to existing transactional history when artifact mappings
are unusable. Its proof binds project, issuer, event, original intent digest and
observed context generation. Full mapping validators reject this projection. Original
history is never rewritten. Revision guards and a shared per-batch OS lock protect
reservation/abandonment against rendering/commit conflicts. Locks release on process
exit; no SQLite transaction spans network I/O. Confirmed issuance cannot be retired
locally, and a retired operation cannot be revived by a stale completion/dispatch.

Journal privacy and durability limitations documented in `reservation-recovery.md`
still apply. Local retirement observations require remote evidence; a timeout alone
never releases the issuer lock. Registry-side retired claims remain unavailable.
