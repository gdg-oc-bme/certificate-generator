# Issue #16 — Release candidate scope and readiness

Official issuance, regeneration, recovery and delivery require the verified Windows source application. The Windows executable supports Offline generation and guarded legacy distribution. Keep journals, staging and Official publication directories on local NTFS outside cloud sync, redirected paths and network shares. The candidate uses the existing requirements and PyInstaller spec.

## Accepted scope

- The [synthetic hosted registry run](hosted-development-acceptance-16-8-5.md) reconciled the initial six permanent claims. It used the documented workaround to retire the uncertain reservation. The fix for durable same-generation abandonment reconciliation, current journal review and pre-dispatch classification has local regression evidence. A live test of the corrected path remains open.
- [Google acceptance](google-service-acceptance-16-8-6.md) covered frozen Offline Gmail and source Official Gmail and private Drive delivery. The disposable acceptance project ended disabled at seven claims, six issued, one retired and zero reserved. Delivery journaling and duplicate checks do not guarantee exactly-once Google delivery. Reconcile ambiguous outcomes before any explicitly authorized retry. Legacy Offline Drive can reuse the first matching folder by name and add an `anyone` reader permission even when that folder was private. Avoid legacy Drive for existing folders or personal data pending separate remediation. Use Official Drive for the private controlled workflow.
- The [compatibility record](compatibility-acceptance-16-8-7.md) records 7/7 frozen Offline mixed-DPI passes on three physical monitors. Independent second-computer compatibility, cross-computer hosted regeneration, live same-issuer write races, physical OneDrive placeholders, authenticated Official mixed-DPI and native non-Windows acceptance are unverified.
- Broader synthetic Auth session revocation is unverified. Registry-role revocation and local sign-out are separate controls. Frozen-specific Gmail OAuth cancellation remains deferred. Official source Gmail cancellation was exercised.

## Independent review and production decisions

Any recorded abandonment attempt blocks further issuance for that batch, including when the client stopped before dispatch. Resume can reconcile the original batch without rendering, sealing or committing it. If the registry confirms that an unsealed batch is still reserved in the original generation, obtain fresh abandonment eligibility and explicitly confirm retirement of that batch. Existing sealed cases require qualifying definitive `EVENT_UNAVAILABLE` rejection evidence for the sealed abandonment path. Otherwise retain the journal and reconcile authoritative status under the existing recovery rules. Preserve a verified terminal outcome and leave an ambiguous or generation-mismatched outcome unresolved. A definitive rejection, a failure before dispatch and an ambiguous outcome have distinct status messages. The earlier hosted workaround exercised a different path.

The targeted independent re-review passed 277 existing tests and six new probes, verified all 187 reviewed candidate files and the executable identity, and returned **Verdict A** for merge preparation subject to the owner decisions and production restrictions below. The final corrected complete application suite recorded **923 passed, 1 failed, 924 total**. `test_official_home_navigation_and_authorization_views` failed before application assertions while initializing Tcl with `invalid command name "tcl_findLibrary"`. The test passed in isolated diagnostics and independent review. The intermittent root cause remains unknown.

### Owner decisions accepted on 2026-12-06

- **R2-02 availability.** Accept the fail-closed behavior and defer an administrator-attested resolution mechanism. Preserve unresolved journals and evidence. Reconcile unresolved operations across issuer computers before planned generation rotation. Keep inconclusive operations blocked and never bypass recovery protections.
- **Auth revocation.** Use issuer deactivation as the primary registry access revocation control. Broader Auth session revocation remains unverified.
- **Legacy Offline Drive privacy.** Restrict legacy Drive uploads until separately remediated. Reuse by name can make a matching private folder and its contents public by link.
- **Cross-computer compatibility.** Restrict Official use to verified Windows computers with local NTFS storage. The deferred compatibility scenarios remain unverified.
- **Unsigned executable.** Permit controlled distribution with verification against an independently published SHA-256 checksum.
- **Intermittent Tcl initialization.** Retain the actual failed complete-suite result. The root cause remains unknown.

These decisions authorize source merge preparation. Both existing registry gates must stay disabled. Production issuance remains blocked until disposable hosted validation of the corrected abandonment path, production-owned infrastructure and operator roster, verified Auth/gateway/database grants, protected backup with a validated isolated restore, independent generation custody, reviewed recovery procedures and verified operator computers are all in place. Disposable development exceptions do not transfer. [Deployment](../infrastructure/supabase/DEPLOYMENT.md) · [Operations](../infrastructure/supabase/OPERATIONS.md) · [Production readiness](../infrastructure/supabase/READINESS.md)

Retain the archived raw v2 rendering sources, v3 and historical profile regressions, SQL JSONB commit golden assertion and timestamp equivalence tests. A small database-generated synthetic commit fixture would make the desktop/PostgreSQL fingerprint check permanent and independently reproducible. Keep original hosted journals, receipts and mailbox-related evidence out of Git.

## Pre-existing public repository data

A tracked attendee CSV and certificate PDF predate this change. Their contents were not inspected and the files were excluded from the release candidate. An owner-led privacy assessment and remediation are required separately. Candidate exclusion does not remove either file from the public repository or its history.
