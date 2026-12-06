import json
import traceback

import pytest
import requests

from registryConfig import RegistryConfig
from registryTransport import RegistryError, RequestsTransport, Response


@pytest.mark.parametrize('url,key', [('', ''), ('http://example.test', 'sb_publishable_test'),
    ('https://user:pass@example.test', 'sb_publishable_test'),
    ('https://example.test/path', 'sb_publishable_test'),
    ('https://example.test?x=1', 'sb_publishable_test'),
    ('https://example.test', 'sb_secret_no'), ('https://example.test', 'bad\nkey')])
def test_invalid_config(url, key):
    with pytest.raises(RegistryError) as caught:
        RegistryConfig(url, key)
    assert caught.value.category == 'configuration'


def test_config_is_injected_and_redacted():
    c = RegistryConfig.from_environment({'REGISTRY_PROJECT_URL': 'https://example.test/',
                                       'REGISTRY_PUBLISHABLE_KEY': 'sb_publishable_synthetic'})
    assert c.edge_url == 'https://example.test/functions/v1/registry-v1'
    assert c.auth_url == 'https://example.test/auth/v1'
    assert 'synthetic' not in repr(c)
    with pytest.raises(RegistryError):
        RegistryConfig.from_environment({})


class Raw:
    status_code = 200
    headers = {}
    closed = False

    def __init__(self, chunks):
        self.chunks = chunks

    def iter_content(self, chunk_size):
        yield from self.chunks

    def close(self):
        self.closed = True


class Session:
    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    def request(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


def test_transport_stream_limits_and_tls():
    raw = Raw([b'{"ok":true}'])
    session = Session(raw)
    result = RequestsTransport(session=session).request('GET', 'https://example.test', headers={})
    assert result.data == {'ok': True}
    options = session.calls[0][1]
    assert options['verify'] is True and options['allow_redirects'] is False
    assert options['stream'] is True and options['timeout'] == (5, 15)
    assert session.trust_env is False and raw.closed


@pytest.mark.parametrize('chunks', [[b'x' * 11], [b'{"x":1,"x":2}'], [b'{"x":NaN}'], [b'private']])
def test_transport_rejects_bad_or_oversized_json(chunks):
    raw = Raw(chunks)
    with pytest.raises(RegistryError):
        RequestsTransport(session=Session(raw), max_bytes=10).request('GET', 'https://example.test', headers={})
    assert raw.closed


@pytest.mark.parametrize('exc,category', [(requests.Timeout('SECRET'), 'timeout'),
                                         (requests.ConnectionError('SECRET'), 'connectivity')])
def test_transport_exception_redaction(exc, category):
    with pytest.raises(RegistryError) as caught:
        RequestsTransport(session=Session(exc)).request('GET', 'https://example.test', headers={})
    assert caught.value.category == category
    assert 'SECRET' not in ''.join(traceback.format_exception(caught.value))


def test_redirect_is_never_followed():
    raw = Raw([])
    raw.status_code = 302
    with pytest.raises(RegistryError):
        RequestsTransport(session=Session(raw)).request('GET', 'https://example.test', headers={})


def test_elapsed_budget_checked_between_chunks():
    ticks = iter([0, 0, 31])
    with pytest.raises(RegistryError) as caught:
        RequestsTransport(session=Session(Raw([b'{}'])), clock=lambda: next(ticks)).request(
            'GET', 'https://example.test', headers={})
    assert caught.value.category == 'timeout'


def test_size_limit_stops_reading_before_remainder():
    class Incremental(Raw):
        def iter_content(self, chunk_size):
            yield b'x' * 11
            pytest.fail('reader consumed beyond the size limit')
    with pytest.raises(RegistryError):
        RequestsTransport(session=Session(Incremental([])), max_bytes=10).request(
            'GET', 'https://example.test', headers={})


def test_injected_transport_is_not_needed_for_offline_imports(monkeypatch):
    monkeypatch.delenv('REGISTRY_PROJECT_URL', raising=False)
    monkeypatch.delenv('REGISTRY_PUBLISHABLE_KEY', raising=False)
    def forbidden(*args, **kwargs):
        pytest.fail('offline imports attempted network')
    monkeypatch.setattr(requests.Session, 'request', forbidden)
    import GUI
    import main
    import registryClient
    assert GUI.read_names_from_file and main.GUI is GUI and registryClient.RegistryClient


def test_exponent_overflow_is_not_accepted_as_json_infinity():
    with pytest.raises(RegistryError, match='malformed_response'):
        RequestsTransport(session=Session(Raw([b'{"x":1e999}']))).request(
            'GET', 'https://example.test', headers={})
