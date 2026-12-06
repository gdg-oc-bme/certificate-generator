# Official preparation and offline mode (Subtask 16.3)

Later service boundaries are implemented in [reservation-recovery.md](reservation-recovery.md)
and [official-rendering.md](official-rendering.md). This document describes the
preparation-only compatibility window. The separately connected Subtask 16.7 UI
is documented in [official-workflows.md](official-workflows.md).

The main window provides offline drafts and previews, with guarded legacy
distribution. Opening the app, previewing, or creating a draft performs no
registry request. The **Official mode — preparation only** menu action opens
the compatibility pane for validation. Use the separate **Official issuance,
recovery and distribution** window for issuance, recovery and delivery.
Both official entry points require the Windows source installation.

## Authentication UI

Sign in with individual issuer email/password after configuring the existing
REGISTRY_PROJECT_URL and REGISTRY_PUBLISHABLE_KEY settings. No config is read at
offline startup. Missing/invalid configuration is reported on sign-in and does
not affect offline work. Password input is masked and cleared before every sign-in
attempt. Authentication and registry authorization are shown separately.

Supabase login is followed by registry context retrieval. A user may be signed in
but unauthorized for the registry. Explicit **Refresh session** rotates tokens and
reloads context; **Revalidate context** reloads it without token refresh. Expired
sessions fail closed and require an explicit action. No retries are automatic.
**Sign out locally** immediately clears/detaches services; it does not guarantee
remote revocation. Closing the pane also clears its in-memory session.

`RegistryController` runs network actions in daemon workers, serializing logical
auth actions. Workers communicate through a queue and never call Tk. Tk's main
thread polls results. Ticket fencing rejects old or queued results after logout,
closure or replacement; cancelled work checks its ticket before starting and
clears its isolated auth state on completion. Already-running network requests
cannot be cancelled, but cannot restore UI authorization. No worker is joined on
the UI thread. No credentials, participant records or prepared data are persisted.

## Participant data

`participantData.Participant(full_name, original_email, source_row=None)` is frozen.
It retains original email, trimmed delivery `email`, lowercase `email_identity`,
Unicode name and CSV row association. Names follow existing initial-uppercase
presentation; no transliteration is performed. Reprs omit names and emails.

Mailbox validation mirrors SQL migration 6 and handler limits: ASCII syntax,
ASCII-space btrim, local/domain checks, lengths 254/64, lowercase identity. No
provider-specific dot/plus rewriting, IDNA conversion or Unicode casefolding is
introduced. Names reject controls and invalid Unicode and respect handler UTF-16
length bounds. Distinct emails may have identical names.

`read_official_participants(path, checked_in_only=True)` uses the same pandas CSV
defaults as existing readers, including UTF-8 BOM support. It returns a frozen
`ParticipantDataset(records, problems, ineligible_rows, total_rows)`.
`require_valid()` either returns all accepted records or raises `ParticipantError`.
Every invalid eligible row blocks official preparation. Problems contain safe
reason codes and row references, with original-row references for duplicates.
Eligibility is checked first: a nonempty check-in value qualifies, matching the
existing behavior. Intentionally excluded rows are reported separately. Row
numbers remain parsed record index + 2, including with multiline CSV fields.

`single_participant(name, email)` applies the same rules without a source row.
CSV names require both first and last columns; single input accepts a nonempty
full name. The existing GUI/distribution CSV interfaces remain untouched.

## Events, formats and display overrides

Choose a registered event by UUID. Labels include title/internal label, date,
state and full UUID, so identical names remain distinguishable. Closed events
cannot prepare new issuance. The connected window's explicit existing-certificate
regeneration can use an eligible closed event. See [regeneration](official-workflows.md#explicit-existing-certificate-regeneration).

Empty catalogs prevent event selection. Truncation is shown explicitly: only
listed events may be chosen; no pagination endpoint is invented. Contact an
administrator if the desired event is missing. Context mode, certificate type,
supported formats, batch limit, configured daily ceiling and annual capacity
are checked. Context does not expose remaining daily usage, and capacity can
change concurrently; these are preflight checks, never reservation guarantees.

PDF maps to ('pdf',), JPG to ('jpg',), Both to ('jpg','pdf'). Display title/date
overrides are separate from event identity. Blank overrides use event defaults;
dates must be valid DD/MM/YYYY and become ISO YYYY-MM-DD. Empty event date is
retained as None. No offline date behavior was changed.

## Interface for Subtask 16.4

`IssuancePreparer(auth, client)` consumes the existing matched auth/client pair:

- `event_choices()` returns `(uuid,label)` pairs; `catalog_truncated` reports scope.
- `select_event(uuid)` selects an available active event.
- `prepare(records, certificate_type='participation', output_format='PDF',
  display_title='', display_date='', template_key='template_certificate_no_line.jpg',
  output_directory=None)` returns frozen `PreparedIssuance`.
- `prepare_single(name,email,**options)` shares the same validation.
- `invalidate(selection=False)` must be called on relevant input changes.
- `require_current(prepared)` must succeed immediately before later consumption.

PreparedIssuance retains user/generation/session/context/input revisions, event
UUID, participant tuple, type/formats, resolved display fields and selected template
and output directory. It contains no password/token, final batch or client-item
UUIDs, hashes, render profiles or manifests. The preparation-only pane keeps
the output directory optional. The connected issuance window requires a writable
output directory, and validates rendering inputs before enabling issuance.

`RegistryClient.context_version` is a new read-only monotonic local fence. Even
revalidation returning identical data invalidates previous preparation. Expiry,
logout, account replacement, context invalidation and input edits fail closed.
The reservation coordinator supplies stable item identifiers, immutable intent
and durable journaling, and checks current authority and serialized request bytes
before dispatch. Preparation uses a conservative 2 MiB wire-size
allowance for known strings plus later item metadata; it never truncates/splits.

Tests are synthetic and mocked. No hosted service, actual Google auth or issuance
was exercised. Native visual/manual acceptance and live multi-computer acceptance
remain future authorized work, not evidence claimed by this subtask.
