# Rendering compatibility and packaging

This guide records the rendering profiles, packaging and legacy distribution
guard. Independent two-computer and native non-Windows acceptance remain
outstanding. Desktop regressions use injected synthetic responses. Separate
hosted and Google acceptance is recorded in the [release readiness record](release-readiness-16-8-8.md).

## Profiles and source evidence

Future official preparation uses **gdg-official-v3**. Its UTF-8 source fingerprints
replace CRLF with LF before hashing and counting bytes. No other whitespace,
comments, tokens or source semantics are discarded. Binary templates/fonts remain
byte-exact. Paths are retained as local references but excluded from identity.
`.gitattributes` sets LF for the three rendering sources and disables all text
conversion for historical `.source` files; no repository-wide normalization was run.

v3 retains full Python patch version, Unicode version, Pillow/arabic-reshaper/
python-bidi versions, FreeType, RAQM availability/version and LC_TIME. It additionally
records JPEG/zlib encoding versions, Python implementation, machine architecture
and byte order. These can affect shaping, glyph metrics, date text or artifact bytes;
they are not removed to force compatibility. Python comments still conservatively
change the profile. Matching evidence is required; it is not proof of byte-identical
PDF regeneration (PDF metadata can vary).

The template, fonts, sources and engine evidence are reverified before snapshots.
Drawing uses captured font/template/baseline bytes, including the unchanged name
layout, Arabic reshaping/bidi, ID placement and encoding settings. Current loaded
official source must match its import-time evidence. No unrelated working-directory
source or unchecked generated manifest is accepted.
Font-role associations come from the verified local catalog, never from mutable
stored path references. Identity still verifies every persisted role's actual hash
and size; relocation does not permit swapping regular/bold fonts under one profile.

**gdg-official-v2** retains the exact raw-byte identities in
`rendering/official-v2/`. The archived `certificateEditor.source` supplies the
renderer bytes for the historical manifest and is compiled into the verified
in-memory AssetSnapshot. Its filename is bound to the trusted local catalog so
the captured fonts resolve correctly. The original profile/AssetSnapshot code is
compiled only after verifying its archived bytes. The live editor and live
compositor must each equal their archive after UTF-8 validation and CRLF-to-LF
normalization. Either checkout representation can satisfy that comparison.
Original v2 template and font bytes, package and engine versions, and date locale
must still match the stored profile.
The verified original local v2 identity is:
`gdg-official-v2-9dfe619fd15b539480ad090a788c8e997d63a1dd2502316ff73d36c42ae36921`.

Other v2 source/environment combinations are not promised. Missing/modified archives,
fonts, templates or incompatible runtimes fail closed. Baseline-only gdg-assets-v1
intents remain readable; they still lack an official ID contract and cannot render
official certificates. Nothing rewrites stored intents, snapshots, certificate IDs
or issuance timestamps. Mixed-profile batches require separate explicitly prepared
work; a current v3 asset set is never substituted for a v2 historical snapshot.

The backend accepts render_profile as bounded nonempty text (handler limit 128).
The v3 identifier fits that existing contract; no backend changes are required.

## Fonts and environment reproduction

Retained typography: bundled Open Sans Bold/Regular for Latin, installed
`C:\Windows\Fonts\arialbd.ttf` and `arial.ttf` for Arabic and mixed names. Actual glyph-mask checks show bundled Open Sans
does not provide Arabic Alef while installed Arial does. No replacement font was
selected, downloaded or copied. No Arial binaries are redistributed; redistribution
rights have not been established. Obtain matching fonts only through appropriately
licensed Windows installations. Bundled Open Sans is OFL-licensed and the executable
includes its existing OFL notice.

Verified SHA-256 font evidence (not font binaries):

| Role | SHA-256 | Bytes |
|---|---|---:|
| Open Sans Bold | bc73c45e5810a0971ebeaef4eb6c35dec84607dbe02da6757f9f43d958b6da5f | 130860 |
| Open Sans Regular | 6530480277da62efde047eb26e78a7e532d1cfaeec91603e68d63876b9669f0d | 130832 |
| Arial Bold | e8f4e3baf6cc35fed6fcce3a540e8b39e8f6cda1d22a28f2ec8f526fef7a43f5 | 989780 |
| Arial Regular | b3658eadae55e682b5f69eb64c439c1ecc8f196c0bb8d4756d145d13bc86476a | 1045720 |

Run `python -B officialProfile.py` from the source installation for safe compatibility
JSON: it contains no credentials, participant data, project/issuer identity or paths.

Two-computer checklist (acceptance has **not** been performed):

1. Use Windows source installations of the same application revision. Preserve the
   historical byte-exact archives; compare canonical rendering-source diagnostics.
2. Match CPython **3.12.8**, AMD64/little-endian, Unicode **15.0.0** for this reference
   environment. Match the existing requirements file; rendering packages here are
   Pillow **13.0.0**, arabic-reshaper **3.0.0**, python-bidi **0.6.7**.
3. Match FreeType **2.14.3**, RAQM **unavailable/null**, JPEG **8.0**, zlib
   **1.3.1.zlib-ng**, and LC_TIME **C**. Do not hide an engine difference.
4. Compare all four font fingerprints above and the bundled JPEG fingerprint
   `534e552a24f713e3629762878faa82e550e3082b36db11e97b82feb5e362f69c` (996113 bytes).
5. Compare complete diagnostics and the expected v3 profile in the verification
   record below. Fail closed on differences; do not edit historical records to match.
6. In later approved acceptance, compare real Latin/Arabic/mixed/long-name JPG/PDF
   layout and perform authorized recovery/regeneration tests. Unit tests using
   alternate directories/newlines do not replace this acceptance.

Reference v3 identity for these exact sources and this environment:
`gdg-official-v3-c2998ae89340a08289eb2466dee2bc563b4bd40629f86c1baf1c43c5146c2fcf`.
Canonical source SHA-256 values:

| Source | SHA-256 | Canonical bytes |
|---|---|---:|
| certificateEditor | 105d16247390dcb7ddf8df942b1f3070ddf78a2a430ff3b8490bb862222bf6be | 18451 |
| officialRenderer | 4adbfa7ffea47fdf8251994daf98ab12a5f18723f5158c63b5c9840388f16da7 | 15815 |
| officialProfile (implemented by `officialProfileV3.py`) | 8c53febbda36721ef9e02cc4e83ce09db92cd121bed35a8d0284f3f8751db98a | 8823 |

The existing v3 implementation moved byte-for-byte to `officialProfileV3.py`.
`officialProfile.py` dispatches historical verification to its v2 path and
delegates v3 verification to the preserved source. Absolute file paths remain
installation references outside the profile identity.

JPG preserves the 3508 x 2480 template. PDF uses the existing 3508 x 2480 canvas at
300 DPI. Multilingual event-title support has not been expanded.

## Legacy distribution availability and boundaries

Legacy filesystem guards no longer import official rendering/staging modules.
Windows inventory discovery uses the native Known Folder location, independently
of mutable LOCALAPPDATA. Unsetting that variable cannot hide the standard journal.
Official default journal creation rejects redirects away from that OS identity;
explicit injected journal paths remain a testing/service interface, not a UI bypass.
Historical manually relocated/custom journals require explicit inventory/operator
handling; arbitrary unknown external locations cannot be inferred from a filename.

Missing official configuration or LOCALAPPDATA alone does not block an ordinary
draft if native inventory absence can be safely established. Existing missing,
inaccessible or corrupt required metadata fails closed. A staging-only directory
without its journal also fails closed. Known staging/publication roots, official-code
filenames and detectable exact-byte copies remain blocked. Windows native handle
pins retain alias/reparse/hardlink and replacement protections.

Official issuance remains Windows-only. On unsupported platforms, legacy operations
are allowed only when native account-home inventory locations are safely absent and
the filesystem provides the required no-follow directory/file primitives. Known
official inventory on such a platform blocks legacy delivery. POSIX helpers reject
symlinks/hardlinks; actual native POSIX execution has not been accepted in this task.
Simulated alternative-platform tests on Windows are labelled as simulations.
Unknown externally renamed/modified official files cannot always be recognized;
these checks are an application boundary, not DRM or atomic registry distribution.

Gmail folder selection is nonrecursive. A parent may be selected when its direct
attachments are eligible and no protected descendant is accessed. Drive checks
each directory before listing its children and rejects recursive selections that
would enter staging or publication roots. It uploads only its prevalidated paths
and rechecks inventory before opening upload media. Missing ordinary Gmail
attachments and official guard errors have distinct presentation.

An inventory snapshot lives only for a single legacy selection or delivery
operation. The reader checks SQLite `data_version` on the same read-only
connection and checks journal file metadata. A change reloads and validates the
schema, integrity and metadata projection in a short read transaction. Verified
absence is checked again on subsequent attachment boundaries. On Windows the
inventory handle denies replacement while sharing reads and writes with SQLite.
Attachment handles still deny writes and replacement. No SQLite transaction
spans a Google call. Corruption, unreadable inventory or failed lock acquisition
blocks affected work.

## PyInstaller

The spec and README command include the application logo, the offline JPEG template, bundled Latin fonts
and their OFL notice. They do not bundle credentials, tokens, journals, private CSVs
or system Arial. When generating a spec outside the source directory, pass absolute
source asset paths: PyInstaller resolves relative data paths against the spec folder.
Use isolated external spec/build/dist/cache directories; do not clean preexisting
directories. PyInstaller was already installed; nothing was installed or downloaded.

Frozen executables support offline drafts and guarded legacy distribution.
**Official issuance/recovery is intentionally unavailable in frozen builds**, with
a GUI explanation before official imports or network calls. Adding loose .py files
or a sidecar hash manifest does not enable it. Source/packaged official equivalence
is not claimed: no verified binding of such sidecars to frozen bytecode is implemented.
Missing official source evidence cannot disable legitimate legacy startup/delivery.

The frozen application uses its extraction directory for bundled resources.
Legacy Gmail and Drive obtain configuration from
`GDGoC-BME\CertificateGenerator\GoogleOAuth\config\client_secret.json` under
the Windows Local AppData Known Folder. Their separate mutable tokens live in
the sibling `tokens` directory. The executable never searches its extraction
directory or imports a source-install token. See the [OAuth setup instructions](../README.md#google-authentication-files).
Real OAuth, including cancellation and timeout behavior, remains unverified.

An Offline installation can have a `GoogleOAuth` directory before an Official journal
exists. The distribution guard recognizes that layout only when `GoogleOAuth` is
the sole entry and is a safe local directory. Official journal initialization leaves
a separate marker so a missing journal in an initialized profile still blocks
Offline distribution. The guard does not read OAuth files to make this decision.

`GUI.py --offline-smoke <previously-nonexistent-external-directory>` is a
bounded synthetic diagnostic, also available in the executable. It redirects
Windows inventory discovery to fresh synthetic storage and blocks socket
connections and DNS. It navigates the production chooser and Offline form,
invokes certificate preview and single/CSV-batch JPG/PDF generation, returns
to the chooser, and closes it through its normal window-close callback.
In the executable, it also checks both Official entry controls and the source
runtime restriction. With only `GoogleOAuth` present, it matches a generated PDF
to a synthetic CSV recipient through the Gmail UI, checks the simulated message's
attachment bytes and rejects a protected certificate filename. It also checks
missing OAuth configuration and token lookup across synthetic extraction paths.
File selection, the preview viewer, and both Google services are simulated.
The command writes `smoke-result.json` with the last stage and a sanitized error
type on failure. A failed smoke exits with code 1, an invalid report directory
with code 2, and the 60-second in-process timeout with code 124. The launcher
also bounds the process wait to 90 seconds to cover failures before Python starts.

## Verification record

Actual Windows, simulated checkout/platform/frozen tests and actual executable smoke
are reported separately. The owner passed 7/7 frozen Offline mixed-DPI checks on
three physical displays. See the [compatibility record](compatibility-acceptance-16-8-7.md)
for the remaining independent computer, Files On-Demand and Official UI checks.

The PyInstaller 6.19.0 one-file Windows rebuild exited successfully in the
actual executable smoke. The Tk form started, and the JPG and embedded PDF
images were 3508 × 2480. The single PDF page had MediaBox
`[0, 0, 841.92, 595.2]` at 300 DPI. A synthetic schema-4 inventory, mocked
Gmail attachment, Gmail and Drive guard rejections, and the official frozen
GUI restriction all passed. The executable archive had the expected assets and
guard modules and contained no operator credential files, private journals,
issuance CSVs or system Arial resources. Build, cache and smoke files stayed
outside the repository.

Pre-existing fixture updates are intentional: the default-storage test now
injects the native Known Folder alongside its synthetic user home (assertions remain
unchanged), and the synthetic lookup fixture uses the current v3 catalog for newly
issued data. The unavailable-inventory test now injects failure of the native
inventory resolver, rather than an unrelated official-mode storage policy; its
fail-closed assertion is unchanged and a complementary empty-inventory test proves
that official-mode unavailability cannot block an eligible draft. Explicit v2
identity/regeneration/history regressions preserve the
historical contract rather than silently converting it.
