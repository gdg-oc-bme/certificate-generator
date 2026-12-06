# Official issuance, recovery and distribution — Issue #16

Start from the [source entry points](../README.md#running-the-application).
The chooser opens **Offline mode** for drafts, previews and guarded legacy
distribution, or the compact **Official mode** sign-in window. Offline drafts
do not have registry confirmation. Offline startup and generation need no
registry settings or login.

After authorization, **Overview** shows registry data and shortcuts. Use the
sidebar to open the following pages.

- **Generate** prepares new issuance from a single participant or a CSV batch.
- **Regenerate** validates existing public codes and displays the authoritative certificate information before review.
- **Issuance history** lists authorized completed batches, filters the loaded page by event or batch, exports authoritative CSV and retries confirmed publication.
- **Distribution** has separate Gmail and Google Drive sections for the selected batch.
- **Advanced recovery** discovers unfinished operations and offers eligible reconciliation, replay and abandonment actions.
- **Settings** shows the registry role, user ID and project URL. **Refresh session** and **Revalidate context** request updated registry authorization. **Connection details** provides static setup and recovery guidance. **Rendering profile diagnostics** checks the local profile. **Sign out locally** returns to the compact sign-in window.

The sidebar and account header stay in place as workflow content scrolls.
Use the mouse wheel, scrollbar, or Page Up and Page Down in the content
area. Tab moves between controls. Switching pages does not dispatch an
operation. The batch selection is available in Issuance history, Distribution
and Advanced recovery. Output controls appear with their workflow.

**Switch mode** returns the authorized window to the chooser. The sign-in
and Offline windows have **Back to mode selection**. On Windows, transitions
use the active window's monitor, its available work area and the relevant
display scaling. The workspace reflows and scrolls when space is limited.
Physical multi-monitor acceptance has been recorded. The automated checks
mock Windows monitor results and cover negative coordinates and fallback
placement. Frozen Offline passed the owner's three-monitor mixed-DPI checks.
Authenticated Official mixed-DPI remains unverified. See the
[compatibility record](compatibility-acceptance-16-8-7.md).

The official workflow requires a verified Windows source installation. The
packaged executable supports offline drafts and guarded legacy distribution.
Desktop regressions use synthetic data and mocked registry and Google responses.
See the [release readiness record](release-readiness-16-8-8.md) for separate hosted
and Google acceptance. Use local NTFS for journals, staging and Official
publication directories, outside OneDrive and other sync or redirected paths.

## Configure and prepare

Configure REGISTRY_PROJECT_URL and REGISTRY_PUBLISHABLE_KEY as described in
[registry-client.md](registry-client.md). Only HTTPS/project publishable credentials
are supported. Never configure service-role/database secrets. The window does not
connect on startup. Sign in explicitly with an individual issuer email/password.
Passwords are masked and cleared after attempts; registry sessions remain in memory.
Supabase authentication alone is insufficient: authorized registry context must
load successfully. Maintenance, recovery, expiration or missing configuration
blocks official work while leaving offline drafts available. Refresh/revalidation
are explicit, clear stale preparation, and never retry mutations.

Choose a registered event, a single participant or a CSV batch, a supported
JPG/PDF/Both format and an explicit output directory. **Additional options** holds
CSV eligibility, certificate type and optional display title and date overrides.
Closing Additional options keeps the chosen values. Existing
CSV check-in eligibility, Unicode names, row associations and validation rules
apply. Invalid eligible rows block the whole batch. Output access and supported
template/font/profile contents are verified in a worker before enabling issuance.
New issuance uses `gdg-official-v3`. Supported historical `gdg-official-v2`
regeneration uses the byte-exact archived baseline editor, verified equivalent
live sources, exact template/font assets and a compatible runtime. Both LF and
CRLF live checkouts can pass those checks.
Unsupported or unavailable historical profiles fail closed. See
[rendering compatibility](rendering-compatibility.md).

Select **Review certificates** to validate the inputs. After validation succeeds,
select it again to review the recipient count, selected options and output settings.
The confirmation includes the authoritative registered event name and UUID
and the certificate display title. Generate retains its explicitly selected event
when Regenerate looks up a certificate from another event. Leaving either review
page discards its preparation. If the registry context changes, reselect an
available Generate event and validate again. Issuance requires explicit
confirmation. An input change requires fresh validation, and the worker checks
authorization and the prepared data again before starting.

## Issuance, local results and recovery

The workflow reuses existing immutable reservation, rendering, commit, publication
and CSV services. Progress distinguishes preparation, reservation, rendering,
confirmation pending/uncertain, authoritative confirmation, publication and export.
JPG/PDF artifacts render from server snapshots with exact public codes. Staged
files or rendering completion are not official issuance. No failure falls back
to the offline renderer, invents a new batch, or automatically abandons codes.

Publication and CSV export follow durable authoritative confirmation. Their results
are independent: registry issuance stays confirmed even if copying files or
exporting CSV fails. Retry those local stages separately; do not issue again.
The output root contains a dedicated non-PII batch folder and deterministic batch
CSV, without silently overwriting existing files. CSV remains exactly
`code,email,issued_at`, UTF-8 without BOM, sourced only from fresh authoritative
issuance_rows. UTC timestamps retain six fractional digits and original issuance
times during regeneration. See [issuance-confirmation.md](issuance-confirmation.md).

**Discover local operations and remote reservations** shows only the current
authorized project/issuer. Discovery performs no mutation. Select the original
batch UUID, then explicitly review **Resume / reconcile**. Valid reserved work
can continue rendering/confirmation; uncertain commits first query status.
Completed status restores confirmation without issuing again. A still-reserved
commit requires the separately confirmed exact-manifest replay action. An
authoritatively completed batch observed without a local commit record may use
manual CSV export when current status grants eligibility. Local publication and
official distribution still require durable local confirmation and file evidence.

The UI distinguishes a definitive rejection from a reservation with an unresolved
outcome. For `ISSUER_BUSY`, use **Discover local operations and remote reservations**
to find the existing work. For uncertain results, reconcile the original UUID.
Year rollover can retire code claims. Confirm terminal status through reconciliation.
Identical unresolved preparation reuses its recorded batch and item UUIDs. If a
fresh, validated status response reports the original reservation missing and it
has no acknowledged mapping, the UI points to **Replay missing reservation**.
Explicitly confirm exact-intent replay. The worker rechecks current authorization,
generation, status and rendering inputs before dispatch. An accessible reservation
that has appeared in the meantime follows normal reconciliation.
**Continue prepared reservation** explicitly dispatches a previously unsent intent.

Changed preparation cannot replace an unresolved operation. Inaccessible,
conflicting or recovery-restricted status blocks dispatch. Missing acknowledged
history requires operator investigation. Discovery reports remote reservations
without local intent, which cannot be reconstructed.

Use **Check safe abandonment eligibility** for an explicit review of an unsealed
reservation or a sealed reservation whose latest commit was definitively rejected
with durable `EVENT_UNAVAILABLE` evidence. Fresh authorized, same-generation
reserved status is required. The abandonment action requires a separate
confirmation. Uncertain commits remain ineligible. Acknowledged expiration or
abandonment is shown as terminal retirement. Applicable reserved claims remain
unavailable, existing issued regeneration claims remain issued, and retirement
does not authorize publication or export. See [recovery details](critical-recovery-remediation.md).

Worker threads own network, file parsing, rendering, journal and delivery I/O.
Tk widgets update only through main-thread polling. Duplicate actions are disabled.
Registry session/context revisions fence stale results and clear old view data.
Sign-out/closure prevents old workers from restoring UI state, but **does not
cancel a dispatched remote mutation**. Closing while busy warns about reconciliation.
Reopen, authenticate as the original issuer, discover and recover the original batch.

## Manual CSV re-export

Use **List authorized completed batches (first page)** and **Next completed-batch
page** (25 per page; only server next_offset is used). Choose a batch from the table
or selector, set the output directory and choose **Export CSV**.
Fresh status must expose valid, nonempty, unique authoritative
rows with no recovery-validation restriction. No local artifact files or originating
journal are required where SQL grants current issuer/admin access. An administrator
does not adopt another issuer's local operation. No reservation/commit/regeneration
is needed just to re-export. Collisions are reported without overwrite.

## Explicit existing-certificate regeneration

Open **Regenerate**, enter public codes separated by commas, and set the format
and output directory. Choose **Validate regeneration** to look up the records,
then **Review and regenerate certificates** to review and confirm the operation.
Lookups use the supported code endpoint and infer the
authoritative registered event. All selected certificates must belong to one event
available in the bounded current catalog. Unsupported/missing historical assets or
profiles block preparation. Snapshot names/emails/title/date/profile are retained;
mutable name/CSV/override fields do not substitute for them.

Regeneration creates a version-2 **local intent document** carrying immutable lookup
evidence; the backend reservation body is unchanged. Version-1 documents remain
readable and immutable. Before every reservation/replay, fresh authorized code
lookups must exactly match recorded identities/snapshots/timestamps. The returned
mapping must consist of those existing certificate/code identities. No new-kind
mapping is accepted as regeneration.

Only this explicit preparation supports closed registered events and bypasses
new-code capacity/daily allowance estimates. Current batch limits/types/formats,
authorization and generation fencing still apply. Ordinary preparation still
rejects closed events; SQL rejects any new allocation for them, including mixed
batches. Existing-only batches preserve original codes, identities and issued_at,
use the same render/commit services and publish into a distinct batch directory.
No silent historical asset substitution or byte-identical PDF guarantee is made.

## Official Gmail delivery

Connect Google explicitly and separately from registry authentication. Existing
Google OAuth entry points are reused; no new token store is introduced. The
existing Google integration may retain its legacy OAuth files; this change does
not convert them to an OS credential vault. Never share those files. No real
Google authentication was performed during development/testing.

Choose a confirmed batch and edit **Subject** and **Message** in the Gmail section.
The multiline editor shows about ten lines, wraps words, scrolls independently,
and preserves whitespace and line breaks. Choose **Preview official Gmail delivery**
to see the prepared subject, body, connected sender, authoritative recipients and
exact attachments. Close the preview and review the plan before selecting
**Confirm reviewed delivery plan**. PDF is preferred when both formats exist; JPG/PDF may be explicitly
selected. Each certificate has one attachment. Recipient names never match files:
the service uses authoritative item/certificate/code IDs, delivery emails and
committed artifact associations. Identical names with different certificates are
independent recipients. Subject/body are plain text; legacy rich-text/template
behavior remains available in legacy mode.

Confirm sending explicitly. More than ten recipients additionally requires typing
the exact count. A mismatch shows the prepared count and cancels sending.
Previously successful matching deliveries are excluded by default.
**Explicitly reviewed retry/resend** is separate and warns about duplicates. Editing
delivery fields after preview requires a fresh preview. Sender changes invalidate
the plan. Each attachment is pinned and verified, and current registry authorization
and eligibility are rechecked before every send.

Durable duplicate identity includes project, original issuer, certificate/code,
canonical recipient hash, connected sender hash, format, artifact SHA-256 and channel.
The per-attempt record adds original batch/item and message-content digest. Registry
timestamps/identity are not changed by sending. A regenerated artifact with different
bytes is a distinct attachment fingerprint, still subject to explicit user review.

Dispatch state is committed before Gmail. Successful message IDs are stored only
after a validated response and local persistence. Documented rejected 400/401/403/404
requests are recorded as rejected. Timeouts, unknown errors, lost responses and
server failures are uncertain. A send followed by journal failure leaves an unresolved
dispatch. Restart never automatically resends it. The user must review current
Gmail state and explicitly request retry/resend; the service provides no exactly-once
guarantee or invented Gmail idempotency/reconciliation endpoint. Partial recipient
success is preserved; no raw Google bodies, email content or tokens are journaled.

## Official private Drive delivery

Connect Drive separately, enter an **existing My Drive folder ID**, then preview
and confirm the connected owner, destination ID and exact verified upload inventory.
Only eligible committed JPG/PDF associations are uploaded. There is no recursive
scan and no upload of CSVs, journals, credentials, manifests or temporary files.

The official path accepts only proven owner-only destinations and ancestors up to
the authoritative My Drive root. It checks ownership, permissions, shared/trashed
flags, parents and add-children capability. Other users/groups/domain/anyone access,
unsuitable inherited access, shared drives, missing metadata, cycles or unbounded
permission results fail closed. Required visibility that cannot be established
blocks upload. It does not create folders or any sharing permissions, and never
changes existing remote permissions. Broader official sharing requires a separate
explicit policy decision. Legacy Drive's existing sharing behavior is unchanged;
its upload path remains restricted to non-registry-confirmed artifacts.

Same-name files are not assumed equivalent. Size and comparable remote SHA-256
are checked; where only Drive's binary MD5 is available, it is compared to locally
computed **MD5**, never to SHA-256. Missing/inconsistent checksums or multiple
same-name results are conflicts. MD5 is weaker than SHA-256 and is not a new
cryptographic authenticity proof. Remote file privacy/parent associations are
verified too; files are never silently replaced.

Outbound intent precedes create. A successful create immediately records a
`created_unverified` receipt with available file ID, size and checksums. Content,
parent, file privacy and destination privacy must then verify before delivery is
counted as successful. A failed post-upload check shows creation with verification
pending and stops further uploads in that run. The receipt survives restart.
After an unknown create outcome, a new reviewed action first searches for existing
content. Missing content requires explicit review before any repeat create. A
known-created file that is missing, inaccessible or conflicts with the recorded
file ID requires reconciliation or operator investigation. The app neither deletes
remote files nor changes permissions to resolve a delivery. External delivery is
not exactly-once, and remote visibility and content can change after a check.
Google API calls use `num_retries=0`. Deadlines depend on the Google client.

## Central eligibility and legacy enforcement

Official delivery requires current authorized project/original issuer, fresh eligible
completed status, validated commit fingerprint/rows, same-issuer confirmed local
evidence, complete publication receipts and actual files matching committed SHA-256,
size, format/dimensions and IDs. Historical completed generations remain usable only
where current SQL validation allows them. Lifecycle, filename or receipt alone is
insufficient. Published files/directories remain pinned through attachment/upload
use; per-batch and per-delivery OS locks plus SQLite CAS prevent conflicting workers.
Authorization failure stops further delivery. No transaction spans network I/O.

Legacy distribution uses the native Windows inventory location and metadata-only
projections of render and publication paths, hashes and sizes. Nonrecursive Gmail
selection can use a parent folder if its direct attachments are eligible.
Recursive Drive selection rejects protected directories and their ancestors.
Drive uploads only its prevalidated list, with revalidation before opening upload
media. Direct attachment handling rejects protected paths, official-code filenames,
detectable exact-byte copies, unsafe aliases, reparse points and hardlinks.
Legacy Gmail checks every required attachment before sending. One missing or unsafe
attachment can block the entire send operation. An absent ordinary attachment is
reported separately. Corrupt, inaccessible, inconsistent or indeterminate required
inventory fails closed. Verified absence of
inventory permits ordinary offline drafts. See [legacy guard details](rendering-compatibility.md#legacy-distribution-availability-and-boundaries).
Frozen legacy Gmail and Drive use [per-user Google OAuth files](../README.md#google-authentication-files).
Official mode continues to use its source-install policy.

This is an application enforcement boundary, not DRM: arbitrary files renamed,
re-encoded/modified or created/copied outside recorded operations cannot always be
recognized. It does not stop a person using Google directly or arbitrary code.
Filesystem pins and fresh registry checks do not make an external delivery atomic
with registry state. Revocation can race an already dispatched Gmail/Drive request.

## Persistence, privacy and remaining acceptance

DistributionJournal transactionally upgrades schema 3 to schema 4, preserving
schema-1/2/3 reservation/render/commit/delivery histories. Base readers recognize 4
without downgrading; new base callers still create schema 2, and IssuanceJournal
still opts into schema 3 until distribution capability is requested. Outbound
identities and append-only attempt events use revision guards, bounded SQLite locks
and FULL synchronous durability. No damaged journal is silently recreated. Crashed
processes release OS locks; unresolved attempt records are not automatically deleted.

Issuance, publication, CSV export, Gmail and Drive outcomes are independent. Google
failure never causes replacement issuance. The per-user LOCALAPPDATA journal and
staging still contain participant PII, public identities and local paths. Added
recipient/sender hashes are pseudonymous, not encryption. SQLite, staged/published
files and exports are not encrypted at rest; backups/free pages/SSD storage limit
secure deletion. No automatic retention/deletion policy is implemented. Existing
Google OAuth credentials and in-memory sessions require appropriate local protection.

Independent two-computer and native non-Windows acceptance remain outstanding.
The hosted run exercised registry-generated commit fingerprints on the production
client. The desktop fake server uses the client fingerprint implementation, and
the retained JSONB golden fixture is handwritten. A portable PostgreSQL-generated
synthetic vector would make this comparison independently repeatable offline.
See [test storage isolation](test-storage-isolation.md) and
[Windows executable verification](rendering-compatibility.md#verification-record).
