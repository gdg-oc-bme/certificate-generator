from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from registryConfig import RegistryConfig
from registryTransport import RegistryError, Response
from registryAuth import AuthService

USER = '11111111-1111-4111-8111-111111111111'
CONFIG = RegistryConfig('https://example.test', 'sb_publishable_synthetic')


def tokens(user=USER):
    return dict(access_token='synthetic-access', refresh_token='synthetic-refresh',
                token_type='bearer', expires_in=3600, user=dict(id=user))


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        result = self.responses.pop(0)
        if callable(result):
            return result()
        if isinstance(result, Exception):
            raise result
        return result


def signed_in(*responses, clock=lambda: 100):
    fake = Fake(Response(200, tokens()), *responses)
    auth = AuthService(CONFIG, fake, clock=clock)
    auth.sign_in('issuer@example.test', 'synthetic-password')
    return auth, fake


def test_signin_expiry_and_redaction():
    now = [100]
    auth, fake = signed_in(clock=lambda: now[0])
    lease = auth.lease()
    assert lease.user_id == USER and lease.expires_at == 3700
    assert 'synthetic-access' not in repr(lease)
    assert fake.calls[0][1].endswith('/token?grant_type=password')
    now[0] = 3690
    with pytest.raises(RegistryError, match='expired_session'):
        auth.lease()


@pytest.mark.parametrize('payload', [{}, {'access_token': 'private'}, tokens(user='bad'),
    {**tokens(), 'expires_in': -1}, {**tokens(), 'token_type': 'other'}])
def test_bad_signin_clears_old_session(payload):
    auth, fake = signed_in(Response(200, payload))
    with pytest.raises(RegistryError):
        auth.sign_in('issuer@example.test', 'private')
    with pytest.raises(RegistryError):
        auth.lease()


def test_failed_auth_safe_and_unauthenticated():
    auth = AuthService(CONFIG, Fake(Response(400, {'error_description': 'PASSWORD PRIVATE'})))
    with pytest.raises(RegistryError) as caught:
        auth.sign_in('issuer@example.test', 'PASSWORD')
    assert caught.value.category == 'authentication'
    assert 'PASSWORD' not in str(caught.value)


def test_refresh_and_signout():
    auth, fake = signed_in(Response(200, tokens()), Response(204, None))
    old = auth.revision
    auth.refresh()
    assert auth.revision != old
    assert fake.calls[-1][2]['body'] == {'refresh_token': 'synthetic-refresh'}
    auth.sign_out()
    assert fake.calls[-1][1].endswith('/logout?scope=local')
    with pytest.raises(RegistryError):
        auth.lease()


def test_failed_logout_stays_cleared():
    auth, _ = signed_in(RegistryError('timeout'))
    with pytest.raises(RegistryError):
        auth.sign_out()
    with pytest.raises(RegistryError):
        auth.lease()


def test_refresh_cannot_restore_signed_out_session():
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(200, tokens())
    auth, _ = signed_in(delayed)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(auth.refresh)
        assert entered.wait(5)
        auth.clear_session()
        release.set()
        with pytest.raises(RegistryError):
            future.result()
    with pytest.raises(RegistryError):
        auth.lease()


def test_failed_stale_refresh_does_not_clear_replacement():
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(400, {})
    auth, _ = signed_in(delayed, Response(200, tokens()))
    with ThreadPoolExecutor() as pool:
        future = pool.submit(auth.refresh)
        assert entered.wait(5)
        auth.sign_in('other@example.test', 'replacement')
        revision = auth.revision
        release.set()
        with pytest.raises(RegistryError):
            future.result()
    assert auth.revision == revision and auth.lease().user_id == USER


def test_concurrent_refresh_has_one_network_operation():
    entered, release, waiting = Event(), Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(200, tokens())
    auth, fake = signed_in(delayed)
    original_lock = auth._refresh_lock
    class ObservedLock:
        def __enter__(self):
            if entered.is_set():
                waiting.set()
            original_lock.acquire()
        def __exit__(self, *args):
            original_lock.release()
    auth._refresh_lock = ObservedLock()
    with ThreadPoolExecutor() as pool:
        first = pool.submit(auth.refresh)
        assert entered.wait(5)
        second = pool.submit(auth.refresh)
        assert waiting.wait(5)
        release.set()
        assert first.result().revision == second.result().revision
    assert len(fake.calls) == 2


def test_refresh_expired_session_and_failure_clears_tokens():
    now = [100]
    auth, _ = signed_in(Response(200, tokens()), Response(400, {}), clock=lambda: now[0])
    now[0] = 5000
    assert auth.refresh().expires_at == 8600
    with pytest.raises(RegistryError):
        auth.refresh()
    assert auth._session is None and auth._refresh_token is None


def test_oversized_expiration_is_safe_and_refresh_clears_old_session():
    auth, _ = signed_in(Response(200, {**tokens(), 'expires_in': 10**400}))
    with pytest.raises(RegistryError, match='malformed_response'):
        auth.refresh()
    assert auth._session is None


@pytest.mark.parametrize('action', ['clear', 'replace'])
def test_stale_successful_signin_cannot_restore_or_replace_state(action):
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(200, tokens())
    fake = Fake(delayed, Response(200, tokens()))
    auth = AuthService(CONFIG, fake)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(auth.sign_in, 'first@example.test', 'synthetic')
        assert entered.wait(5)
        if action == 'clear':
            auth.clear_session()
        else:
            auth.sign_in('next@example.test', 'synthetic')
        revision = auth.revision
        release.set()
        with pytest.raises(RegistryError):
            pending.result()
    assert auth.revision == revision
    if action == 'replace':
        assert auth.lease().revision == revision


def test_waiting_refresh_cannot_return_account_replacement():
    entered, release, waiting, admit = Event(), Event(), Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(200, tokens())
    auth, _ = signed_in(delayed, Response(200, tokens(user='55555555-5555-4555-8555-555555555555')))
    original = auth._refresh_lock
    class Gate:
        def __enter__(self):
            if entered.is_set():
                waiting.set()
                assert admit.wait(5)
            original.acquire()
        def __exit__(self, *args):
            original.release()
    auth._refresh_lock = Gate()
    with ThreadPoolExecutor() as pool:
        first = pool.submit(auth.refresh)
        assert entered.wait(5)
        second = pool.submit(auth.refresh)
        assert waiting.wait(5)
        release.set()
        first.result()
        auth.sign_in('replacement@example.test', 'synthetic')
        admit.set()
        with pytest.raises(RegistryError, match='session_changed'):
            second.result()
