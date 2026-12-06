# Official artifact staging (Subtask 16.5)

This is the render-only service used by the connected Subtask 16.7 workflow; see
[official-workflows.md](official-workflows.md). Nothing is committed to the registry,
published to the selected output directory, exported, emailed or uploaded by this layer. Staged artifacts
are not confirmed issuance. The existing offline renderer and public interfaces
in certificateEditor.py remain unchanged.

## Profiles and visual contract

The official renderer draws `Certificate ID: <authoritative-code>` on the
3508x2480 JPEG in OpenSans Regular, dark gray
(60,64,67), at reference origin (115,1385), size 24, scaled from 2048x1447. Its
ink must fit reference bounds (90,1370,1080,1435). This footer is below the club
logo, left of the signatures and well below name/event/date areas. No email,
password, token or new issuance timestamp is drawn.

New work uses `gdg-official-v3-<SHA256>`, which fingerprints the official
placement and encoding contract, LF-normalized Python source, exact template and
font bytes, and runtime evidence. Supported historical `gdg-official-v2` retains
its original fingerprint and requires exact archived source and compatible local
assets and runtime. Historical snapshots execute the byte-exact archived
`certificateEditor.source` after verifying that the live editor matches it after
Python newline normalization. The live official compositor must also match its
archive under the same comparison. LF and CRLF checkouts preserve the v2 profile.
Unsupported or modified historical profiles fail closed.
See [profile compatibility](rendering-compatibility.md#profiles-and-source-evidence).

`ReservationCoordinator.prepare()` calls `build_official_intent()` with the
applicable profile. Historical `gdg-assets-v1` baseline intents remain readable
and lack an official ID drawing contract. Stored intent documents remain immutable.

Asset verification captures the exact template/font/baseline-source bytes into
memory and checks their sizes/hashes. The verified baseline source executes in
an isolated namespace with font loading redirected to verified in-memory bytes;
no global monkeypatch is used. Changing asset paths after capture cannot change
the rendered inputs. Official source fingerprints must match the loaded modules.
Missing/changed/unsupported assets are rejected rather than substituted.

## Rendering and format behavior

The service consumes the persisted authoritative reservation mapping, never UI
fields or a reread CSV. It validates the original issuer/project, current context,
same generation, reserved lifecycle, item coverage, profiles and snapshots. Blocked,
uncertain, abandoned/expired or completed observations cannot authorize rendering.
It performs no registry API request itself; callers establish current authorized
context and an authoritative reservation beforehand, and must reconcile when needed.

The unchanged baseline name layout preserves Arabic shaping, bidi/mixed script
handling and wrapping. Event titles retain the existing uppercase OpenSans behavior;
no broader multilingual event-title support is claimed. Display dates come from
the authoritative snapshot. Existing items preserve original code, certificate
identity, display data and issued_at metadata. The issuance timestamp is not drawn
or generated locally. Supported existing and new items may share a reserved batch.

JPG uses original template dimensions and quality 95. PDF uses the existing
3508x2480 image canvas, 300 DPI, centered padding without distortion/cropping,
quality 90, subsampling 0 and optimization. The ID is part of the image embedded
in the PDF. PDF page bounds are checked against that canvas at 300 DPI. Exact
PDF byte identity is not promised because encoder metadata may vary.

Actual file bytes are decoded to verify JPEG format/dimensions or the one-page
PDF/image structure, embedded JPEG dimensions and page box. SHA-256 and byte_count
are computed from finalized bytes. All requested formats must verify and persist
before an item/batch is manifest-ready.

## Staging and filesystem protection

Default staging is beside the per-user local journal under
`%LOCALAPPDATA%/GDGoC-BME/CertificateGenerator/staged/` with layout:

```
<SHA256-project-origin>/<issuer-UUID>/<batch-UUID>/<attempt-UUID>/<public-code>.jpg|pdf
```

No name/email is used as a directory identifier. Explicit external roots can be
injected for tests. Production artifacts never go into the repository or the
user-selected final destination. Windows extended local paths avoid requiring a
long-path policy change. Shared UNC paths, traversal and repository roots fail closed.

Every directory ancestor is opened with a read/list handle and no delete sharing,
then checked by handle for final path, directory type and reparse attributes.
Handles remain open during use to prevent rename/redirection. Files are rejected
when reparse points or hardlinks. Final files are pinned against modification or
replacement while verified and persisted. Tests exercise actual Windows directory
rename denial, file-write denial, junctions and hardlinks. Non-Windows staging is
explicitly unsupported, consistent with the current Windows font/runtime target.

Writes use an exclusive random temporary filename, flush/fsync and Windows atomic
rename with destination-exists failure. No os.replace or silent overwrite occurs.
Partial/orphan files are retained for explicit inspection; they are never assumed
complete or deleted to force a retry through. Hardware/filesystem durability still
depends on OS flush semantics, and missing files after a crash fail verification.

New local paths inherit the per-user directory's ACL; existing permissions are not
modified. Staging is ordinary unencrypted local data containing participant names.
It is not a security boundary against a compromised user account/administrator.
Official Gmail and Drive use confirmed publication evidence. Legacy distribution
checks staging and publication metadata, protected paths, official-code filenames
and detectable exact-byte copies. Files altered outside the workflow can escape
artifact recognition. See [distribution eligibility](official-workflows.md#central-eligibility-and-legacy-enforcement).

## Render persistence and restart behavior

Schema 1 is validated and migrated transactionally to schema 2. Original operation,
intent, mapping and transition rows remain byte-for-byte unchanged. Unknown schemas
or migration failures fail closed without replacing the database. New tables
`render_runs` and append-only `render_events` retain attempt, mapping hash/base
revision, staging directory, artifact associations, timestamps and progress.
These tables remain part of schema 4 in the connected official workflow.

Rendering states are rendering_started, partial_failure, interrupted,
verification_failed and manifest_ready. Identity fields/history are immutable;
artifact lists append without changing prior associations. Exact item/format
coverage is required for manifest_ready. SQLite revision CAS and a one-active-run
index complement an exclusive process-held batch lock. No transaction spans drawing
or filesystem verification. A crash releases OS locks without deleting lock files.

The render-start boundary commits before staging directories/artifacts are created.
Each finalized artifact is verified and journaled before further progress. Final
readiness commits only after all outputs verify, with another authorization/revision
check after commit. A session/context/generation/operation change interrupts progress.
No failure ever triggers a replacement reservation or automatic abandonment.

After process interruption, acquiring the exclusive OS lock permits recording the
old running attempt as interrupted. Resume reuses only journal-associated files
whose names, paths, bytes, formats and dimensions verify against the same mapping.
An orphan file, missing/tampered artifact, unexpected file or unsupported profile
blocks reuse. Explicit `new_attempt=True` rerenders into a new directory using the
same registry identities, without overwriting or deleting old artifacts.

If file finalization succeeds but journal persistence fails, no ready result is
returned. A lost SQLite acknowledgment may mean the update committed; reload and
verify instead of guessing. Unjournaled files remain orphans. A fresh same-issuer
login may resume, since ephemeral session revisions are not durable ownership.

## Interfaces for Subtask 16.6

```
renderer = OfficialRenderer(journal, auth, client, staging=ArtifactStaging(optional_root))
result = renderer.render(batch_uuid)  # resume safely where possible
result = renderer.render(batch_uuid, new_attempt=True)  # explicit non-overwriting rerender
result = renderer.manifest(batch_uuid)  # recheck authority and actual files
```

`RenderedBatch.manifest` contains exactly version, original server intent_hash,
and ordered artifacts with item_id, certificate_id, code_id, format, sha256,
byte_count and filename. `artifacts` separately includes local path references.
`item_metadata` preserves original code/kind/identity/issued_at. Returned properties
are defensive copies. Associations never depend on names or filename guessing.

For later consumers needing stable files while using the manifest:

```
with renderer.verified_manifest(batch_uuid) as result:
    # Files/directories/batch remain pinned here; no SQLite transaction is held.
    # The confirmation service owns durable commit dispatch and reconciliation.
    pass
```

The context protects files, not an eternal authorization grant. A later consumer
must recheck current session/generation and use registryClient's mutation fencing.
Exceptions in the consumer do not trigger retries, abandonment or guessed rollback.
A plain returned manifest is a verified snapshot, not a promise files stay unchanged
after return. No interface submits a commit, publishes, distributes or exports.

## Verification evidence and limits

Tests use real JPG/PDF files and SQLite, synthetic participants and mocked registry
responses only. They compare exact footer glyph pixels, code-dependent decoded JPG
and PDF pixels, dimensions, real hashes/counts, mixed-script layouts, partial failures,
restart reuse, orphan rejection, migration rollback, concurrent rendering and stale
authorization. PDF inspection uses Pillow's parser to extract the embedded image
and inspect the page box, not an external PDF viewer/OCR engine.

Synthetic mixed-script samples were visually inspected as JPG and extracted PDF
image. Their title explicitly states SYNTHETIC DEMO - NOT ISSUED. No hosted registry,
real issuance, commit, Google operation or production journal was used. This is not
the final independent Issue #16 review or multi-computer hosted acceptance.
