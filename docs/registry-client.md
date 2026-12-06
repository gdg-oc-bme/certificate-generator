# Desktop registry client (Subtask 16.2)

Subtask 16.3 adds a separate official-preparation Tkinter pane; see
[issuance-preparation.md](issuance-preparation.md). Offline startup does not require
registry configuration. Registry credentials/sessions are not persisted. The
connected Subtask 16.7 issuance/recovery/distribution UI and separate Google
authentication boundaries are documented in [official-workflows.md](official-workflows.md).

## Constructing services

```python
from registryConfig import RegistryConfig
from registryTransport import RequestsTransport, RegistryError
from registryAuth import AuthService
from registryClient import RegistryClient

# Supply deployment settings explicitly. These are synthetic placeholders.
config = RegistryConfig('https://project.example.test', 'sb_publishable_placeholder')
transport = RequestsTransport()
auth = AuthService(config, transport)
client = RegistryClient(config, auth, transport)
```

Alternatively call `RegistryConfig.from_environment(mapping)` with a mapping
containing `REGISTRY_PROJECT_URL` and `REGISTRY_PUBLISHABLE_KEY`. The caller chooses
when to read environment variables; no .env or credential files are read. Only
modern `sb_publishable_` keys are accepted; legacy anon JWT and service/secret keys
are deliberately unsupported. Configurations are immutable and redacted in repr.
Changing project/key requires a new matched config/auth/client pair. Mismatched
configurations are rejected before forwarding tokens.

## Authentication lifecycle

`auth.sign_in(email, password)` replaces old local state and returns an immutable
SessionLease (user_id, expires_at, revision, hidden access_token). Passwords are
never retained by the service. Failed sign-in leaves no old session behind.
`auth.lease()` raises authentication/expired_session before I/O if unavailable or
within 30 seconds of expiry. Tokens remain only in memory; callers must not log
leases' access_token, injected transport calls, or response data.

`auth.refresh()` explicitly rotates the refresh token. Concurrent refreshes share
the same successful rotation; replacement/sign-out fences stale results. A failed
refresh clears only its affected session. Every successful refresh changes the
revision and invalidates the client context, even for the same user.

`auth.clear_session()` clears locally, including pending results.
`auth.sign_out()` clears locally first, then attempts local-scope server logout.
A network/logout failure is reported but never restores local state. Neither
method erases token copies already retained by callers or guarantees remote
revocation during a network failure. No method automatically retries.

Authentication alone is not issuer authorization. Call `client.get_context()`
after sign-in/refresh. Only a verified issuer/admin context in normal mode enables
other client operations. The client keeps tokens in memory. The connected
official UI and recovery journals use separate layers and never persist registry tokens.

## Registry interfaces

All methods return defensive copies of validated dictionaries without converting
authoritative IDs, hashes or timestamp strings. Caller-provided dictionaries are
copied for dispatch. The transport interface is
`request(method, url, *, headers, body=None) -> Response(status, data, request_id)`;
injected transports should raise sanitized RegistryError rather than raw errors.

| Method | Request |
| --- | --- |
| `get_context()` | GET /context; replaces cached context |
| `lookup_certificate(query)` | POST /certificates/lookup; code or event/email/type |
| `reserve_batch(batch_id, request)` | POST /batches; wraps batch_id and request |
| `list_batches(limit=25, offset=0, state=None)` | GET /batches with bounded query |
| `get_batch_status(batch_id)` | GET /batches/{id} |
| `commit_batch(batch_id, manifest)` | POST /batches/{id}/commit; direct manifest |
| `abandon_batch(batch_id)` | POST /batches/{id}/abandon; {} |

`context` is a defensive copy or None when invalid. `invalidate_context()` clears
the fence explicitly. All routes use the configured publishable key and user JWT;
all except context use the current context generation. No Origin header is sent.
This layer never allocates batch/item UUIDs, builds artifact manifests, reserves
implicitly, exports CSVs, distributes files, or retries requests.

Nested responses are checked against local SQL contracts: snapshot-only reserve
and abandon results differ from extended status/commit results. Nullable source_row,
display_date, item issued_at and pending completion metadata are supported.
display_title is NOT NULL in SQL and accepts an empty string. Historical batch
registry_generation remains provenance and never replaces the request fence.
Completed historical status is accepted, including recovery-required completed
history with empty issuance_rows. A completed state alone does not establish
export/distribution eligibility. Only extended validated results with completed
state, recovery_validation_required=false and authoritative rows are eligible for
later orchestration; actual file validation remains that later layer's duty.

## Errors and uncertain outcomes

RegistryError exposes category, safe code, status, request_id, ambiguous and
side_effect_possible. Stable known handler codes are retained; unknown codes and
raw response messages are not echoed. Request IDs are sanitized. Categories cover
configuration, authentication, expired_session, forbidden, invalid_request,
conflict, allocation_limit, maintenance, recovery_required, generation_changed,
connectivity, timeout, malformed_response, unexpected_response, server_failure,
context_required and session_changed.

`ambiguous=True` on a mutation means the later recovery layer must reconcile the
original batch UUID. Timeout/connectivity failures, malformed success responses,
unknown errors, SERVICE_UNAVAILABLE and unexpected server failures can follow a
committed transaction. The registry client uses the explicit code/status rejection
allowlist in `registryClient.py`. HTTP 401 is also a definitive authentication
rejection when it has no registry envelope. The gateway can reject before the
handler runs, and the handler itself returns 401 for authentication failures
before any registry RPC. Either form of 401 invalidates the current context.
Reservation recovery uses only a
validated `BATCH_NOT_FOUND` HTTP 404 envelope as missing-status evidence for
exact-intent replay. A year-rollover rejection sets `side_effect_possible=True`
because retirement may already be committed.

Changing session/context while a mutation is in flight produces an ambiguous
session_changed outcome. It does not cancel the remote transaction. Old responses
cannot update or invalidate newer context. Generation/recovery errors invalidate
only the context belonging to that request; callers must explicitly acquire fresh
context and reconcile, never adopt a new generation and replay automatically.

## Transport limits and testing

RequestsTransport uses verified TLS, redirects disabled, environment-derived
proxy/netrc authentication disabled, and no retries. Defaults: 5-second connect,
15-second read timeout, 30-second practical elapsed budget, 2 MiB response limit.
Bytes are bounded while reading 8192-byte chunks, not after full buffering.
Elapsed checks run after connection and between chunks. DNS, socket blocking and
requests internals can overrun the elapsed budget: this is not a strict absolute
wall-clock deadline. Bounded JSON rejects duplicate keys/nonfinite numbers.
Transport errors suppress sensitive exception chains; no request/body logging is
implemented. External instrumentation/debuggers can still inspect process memory.

All automated client tests use synthetic injected transports or mocked sessions;
they establish no hosted Auth/Edge/gateway interoperability claim. The production
Auth shape uses email/password token grant, refresh-token grant and local-scope
logout. Hosted acceptance remains separately authorized future work.

Use the existing `.venv` with `PYTHONDONTWRITEBYTECODE=1` and
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. Run
`python -B -m pytest -p no:cacheprovider --basetemp <fresh-external-directory> tests`
to collect only the desktop suite.
