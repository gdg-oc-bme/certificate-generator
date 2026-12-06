"""In-memory Supabase email/password sessions, independent of Google authentication.

Refresh is explicit. No request is replayed automatically. Revisions fence all
in-flight authentication results. Passwords and tokens are never persisted.
"""
from dataclasses import dataclass, field
import math
import threading
import time
from uuid import UUID

from registryTransport import RegistryError


@dataclass(frozen=True)
class SessionLease:
    user_id: str
    expires_at: float
    revision: int
    access_token: str = field(repr=False)


class AuthService:
    def __init__(self, config, transport, *, clock=time.time):
        self._config, self._transport, self._clock = config, transport, clock
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._revision, self._session, self._refresh_token = 0, None, None

    @property
    def config(self):
        return self._config

    @property
    def revision(self):
        with self._lock:
            return self._revision

    def _clear(self):
        self._revision += 1
        self._session = self._refresh_token = None

    def clear_session(self):
        """Local-only sign-out; also fences pending sign-in and refresh results."""
        with self._lock:
            self._clear()

    def lease(self):
        """Obtain current immutable session; raises before I/O when expired."""
        with self._lock:
            if self._session is None:
                raise RegistryError('authentication', 'UNAUTHENTICATED')
            if self._session.expires_at <= self._clock() + 30:
                raise RegistryError('expired_session')
            return self._session

    def _headers(self, token=None):
        headers = {'apikey': self._config.publishable_key, 'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        return headers

    def _parse(self, response):
        if response.status != 200:
            raise RegistryError('authentication' if response.status < 500 else 'server_failure',
                                status=response.status, request_id=response.request_id)
        try:
            data = response.data
            user_id = data['user']['id']
            UUID(user_id)
            access, refresh, expires = data['access_token'], data['refresh_token'], data['expires_in']
            if (not all(isinstance(t, str) and t and not any(c.isspace() for c in t)
                        for t in (access, refresh)) or data['token_type'].lower() != 'bearer'
                    or type(expires) not in (int, float) or not math.isfinite(expires) or expires <= 30
                    or data['user'].get('is_anonymous') is True):
                raise ValueError()
            expiration = self._clock() + expires
            if not math.isfinite(expiration):
                raise ValueError()
            return user_id, access, refresh, expiration
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise RegistryError('malformed_response', status=response.status,
                                request_id=response.request_id) from None

    def _publish(self, expected, parsed):
        with self._lock:
            if self._revision != expected:
                raise RegistryError('session_changed')
            user, access, refresh, expires = parsed
            self._revision += 1
            self._session = SessionLease(user, expires, self._revision, access)
            self._refresh_token = refresh
            return self._session

    def sign_in(self, email, password):
        """Replace existing session; failed/newer attempts cannot expose an old login."""
        with self._lock:
            self._clear()
            revision = self._revision
        if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
            raise RegistryError('authentication')
        response = self._transport.request('POST', self._config.auth_url + '/token?grant_type=password',
            headers=self._headers(), body={'email': email.strip(), 'password': password})
        return self._publish(revision, self._parse(response))

    def refresh(self):
        """Serialize refresh-token rotation; never republish over a changed session."""
        with self._lock:
            expected = self._revision
            if self._session is None:
                raise RegistryError('authentication')
        with self._refresh_lock:
            with self._lock:
                if self._revision != expected:
                    # A concurrent refresh may have succeeded; a sign-in replacement
                    # is not that refresh and must never be mistaken for one.
                    if (getattr(self, '_refreshed_from', None) == expected and self._session
                            and self._session.revision == expected + 1):
                        return self.lease()
                    raise RegistryError('session_changed')
                token = self._refresh_token
                user = self._session.user_id
            try:
                response = self._transport.request('POST', self._config.auth_url + '/token?grant_type=refresh_token',
                    headers=self._headers(), body={'refresh_token': token})
                parsed = self._parse(response)
                if parsed[0] != user:
                    raise RegistryError('malformed_response')
                with self._lock:
                    lease = self._publish(expected, parsed)
                    self._refreshed_from = expected
                    return lease
            except RegistryError:
                with self._lock:
                    if self._revision == expected:
                        self._clear()
                raise

    def sign_out(self):
        """Clear immediately, then attempt remote local-scope logout without retries."""
        with self._lock:
            token = self._session.access_token if self._session else None
            self._clear()
        if token:
            response = self._transport.request('POST', self._config.auth_url + '/logout?scope=local',
                headers=self._headers(token))
            if response.status not in (200, 204):
                raise RegistryError('authentication', status=response.status)
