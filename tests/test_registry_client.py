from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event

import pytest

from registryClient import RegistryClient
from registryConfig import RegistryConfig
from registryTransport import RegistryError, Response
from test_registry_auth import CONFIG, USER, tokens, Fake, signed_in

ID = '22222222-2222-4222-8222-222222222222'
GEN = '33333333-3333-4333-8333-333333333333'
OTHER = '44444444-4444-4444-8444-444444444444'
HASH = 'a' * 64
TIME = '2026-11-28T12:00:00.123456Z'
CAP = dict(year=2026, reserved=1, issued=0, retired=0, available=9999)


def context():
    return dict(user_id=USER, role='issuer', registry_generation=GEN, mode='normal',
                events=[dict(id=ID, event_key='workshop', internal_label='Workshop',
                             display_title='', display_date=None, state='active')],
                events_truncated=False, formats=['jpg', 'pdf'], certificate_types=['participation'],
                max_batch_items=500, daily_new_code_limit=500, capacity=deepcopy(CAP))


def batch(state='reserved', extended=False, recovery=False, generation=GEN):
    issued = state == 'completed'
    item = dict(item_id=ID, client_item_id=ID, ordinal=1, source_row=None,
        certificate_id=ID, code='GDG-2026-0000', code_id=ID, kind='new',
        code_state='issued' if issued else ('reserved' if state == 'reserved' else 'retired'),
        issued_at=TIME if issued else None, name='Synthetic Name', email='issuer@example.test',
        display_title='', display_date=None, template_key='v1', template_sha256=HASH, render_profile='v1')
    data = dict(batch_id=ID, state=state, registry_generation=generation, intent_hash=HASH,
                formats=['pdf'], stale=False, year_valid=True, items=[item], capacity=deepcopy(CAP))
    if extended:
        data.update(confirmed_at=TIME if issued else None, commit_hash=HASH if issued else None,
                    commit_fingerprint_version=1, recovery_validation_required=recovery,
                    issuance_rows=[dict(code=item['code'], email=item['email'], issued_at=TIME)]
                    if issued and not recovery else [])
    return data


def ok(data):
    return Response(200, dict(data=data, request_id=ID))


def ready(*responses):
    auth, _ = signed_in()
    fake = Fake(ok(context()), *responses)
    client = RegistryClient(CONFIG, auth, fake)
    client.get_context()
    return client, auth, fake


def reservation():
    return dict(event_id=ID, formats=['pdf'], items=[dict(client_item_id=ID, name='Synthetic Name',
        email='issuer@example.test', template_key='v1', template_sha256=HASH, render_profile='v1')])


def manifest():
    return dict(version=1, intent_hash=HASH, artifacts=[dict(item_id=ID, certificate_id=ID,
        code_id=ID, format='pdf', sha256=HASH, byte_count=123, filename='GDG-2026-0000.pdf')])


def test_authentication_does_not_establish_issuer_authority():
    auth, _ = signed_in()
    fake = Fake()
    client = RegistryClient(CONFIG, auth, fake)
    with pytest.raises(RegistryError, match='context_required'):
        client.get_batch_status(ID)
    assert not fake.calls


def test_configuration_mismatch_prevents_token_forwarding():
    auth, _ = signed_in()
    fake = Fake()
    with pytest.raises(RegistryError):
        RegistryClient(RegistryConfig('https://different.test', 'sb_publishable_other'), auth, fake)
    assert not fake.calls


def test_all_routes_headers_and_bodies():
    lookup = dict(found=True, certificate_id=ID, code_id=ID, code='GDG-2026-0000', event_id=ID,
        issued_at=TIME, snapshot={k: batch()['items'][0][k] for k in
            ('name', 'email', 'display_title', 'display_date', 'template_key', 'template_sha256', 'render_profile')})
    summary = dict(id=ID, event_id=ID, issuer_id=USER, state='reserved', created_at=TIME,
                   review_after=TIME, confirmed_at=None, registry_generation=GEN, stale=False)
    client, _, fake = ready(ok(lookup), ok(batch()), ok(dict(batches=[summary], next_offset=None)),
                            ok(batch(extended=True)), ok(batch('completed', True)), ok(batch('abandoned')))
    assert client.lookup_certificate({'code': 'GDG-2026-0000'})['issued_at'] == TIME
    client.reserve_batch(ID, reservation())
    client.list_batches(limit=10, offset=2, state='reserved')
    client.get_batch_status(ID)
    assert client.commit_batch(ID, manifest())['issuance_rows'][0]['issued_at'] == TIME
    client.abandon_batch(ID)
    expected = [('GET', '/context', None), ('POST', '/certificates/lookup', {'code': 'GDG-2026-0000'}),
        ('POST', '/batches', {'batch_id': ID, 'request': reservation()}),
        ('GET', '/batches?limit=10&offset=2&state=reserved', None),
        ('GET', '/batches/' + ID, None), ('POST', '/batches/' + ID + '/commit', manifest()),
        ('POST', '/batches/' + ID + '/abandon', {})]
    for (method, url, kwargs), (verb, path, body) in zip(fake.calls, expected):
        assert method == verb and url == CONFIG.edge_url + path
        assert kwargs.get('body') == body
        headers = kwargs['headers']
        assert headers['Authorization'] == 'Bearer synthetic-access'
        assert headers['apikey'] == CONFIG.publishable_key and 'Origin' not in headers
        assert headers.get('X-Registry-Generation') == (None if path == '/context' else GEN)
        assert headers.get('Content-Type') == ('application/json' if verb == 'POST' else None)


@pytest.mark.parametrize('state', ['reserved', 'completed', 'abandoned', 'expired'])
def test_state_aware_nullable_and_historical_status(state):
    data = batch(state, True, recovery=state == 'completed', generation=OTHER)
    client, _, fake = ready(ok(data))
    assert client.get_batch_status(ID) == data
    assert fake.calls[-1][2]['headers']['X-Registry-Generation'] == GEN
    assert client.context['registry_generation'] == GEN


@pytest.mark.parametrize('alter', [lambda d: d.pop('items'),
    lambda d: d['items'][0].pop('source_row'), lambda d: d['items'][0].update(ordinal=True),
    lambda d: d['items'][0].update(template_sha256='bad'),
    lambda d: d.update(issuance_rows=[dict(code='GDG-2026-0000', email='x', issued_at=TIME)]),
    lambda d: d.update(recovery_validation_required=True), lambda d: d.update(commit_hash='bad')])
def test_malformed_batch_responses(alter):
    data = batch(extended=True)
    alter(data)
    client, _, _ = ready(ok(data))
    with pytest.raises(RegistryError, match='malformed_response'):
        client.get_batch_status(ID)


@pytest.mark.parametrize('payload', [{}, {'data': {}}, {'data': context(), 'request_id': 'bad'},
    {'data': {**context(), 'role': 'authenticated'}, 'request_id': ID},
    {'data': {**context(), 'user_id': OTHER}, 'request_id': ID}])
def test_malformed_context(payload):
    auth, _ = signed_in()
    client = RegistryClient(CONFIG, auth, Fake(Response(200, payload)))
    with pytest.raises(RegistryError):
        client.get_context()
    assert client.context is None


@pytest.mark.parametrize('status,code,category,ambiguous', [
    (401, 'UNAUTHENTICATED', 'authentication', False), (403, 'FORBIDDEN', 'forbidden', False),
    (409, 'IDEMPOTENCY_CONFLICT', 'conflict', False), (429, 'ALLOCATION_LIMIT', 'allocation_limit', False),
    (503, 'REGISTRY_MAINTENANCE', 'maintenance', False), (503, 'RECOVERY_REQUIRED', 'recovery_required', False),
    (409, 'GENERATION_CHANGED', 'generation_changed', False),
    (503, 'SERVICE_UNAVAILABLE', 'server_failure', True), (500, 'UNKNOWN_FAILURE', 'server_failure', True),
    (409, 'BATCH_EXPIRED_OR_YEAR_CHANGED', 'conflict', False)])
def test_structured_errors_and_outcome_classification(status, code, category, ambiguous):
    client, _, fake = ready(Response(status, dict(error=dict(code=code), request_id=ID)))
    with pytest.raises(RegistryError) as caught:
        client.reserve_batch(ID, reservation())
    error = caught.value
    assert (error.code, error.status, error.request_id) == (None if code == 'UNKNOWN_FAILURE' else code, status, ID)
    assert error.category == category and error.ambiguous is ambiguous
    if code == 'BATCH_EXPIRED_OR_YEAR_CHANGED':
        assert error.side_effect_possible
    if code in ('GENERATION_CHANGED', 'RECOVERY_REQUIRED'):
        assert client.context is None
        with pytest.raises(RegistryError):
            client.reserve_batch(ID, reservation())
    assert len(fake.calls) == 2


@pytest.mark.parametrize('response', [RegistryError('timeout'), RegistryError('connectivity'),
    Response(200, {'private': 'PARTICIPANT'}), Response(500, {'message': 'TOKEN'}),
    Response(401, {'msg': 'platform authentication failure'})])
def test_uncertain_outcomes_and_platform_errors(response):
    client, _, fake = ready(response)
    with pytest.raises(RegistryError) as caught:
        client.commit_batch(ID, manifest())
    assert caught.value.ambiguous == (not isinstance(response, Response) or response.status != 401)
    assert 'TOKEN' not in repr(caught.value) and 'PARTICIPANT' not in str(caught.value)
    assert len(fake.calls) == 2


def test_signout_and_refresh_invalidate_context():
    client, auth, _ = ready()
    auth.clear_session()
    assert client.context is None
    with pytest.raises(RegistryError):
        client.get_batch_status(ID)


@pytest.mark.parametrize('change', ['signout', 'context'])
@pytest.mark.parametrize('fails', [False, True])
def test_stale_mutation_is_ambiguous_and_cannot_clear_new_context(change, fails):
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return (Response(409, dict(error=dict(code='GENERATION_CHANGED'), request_id=ID))
                if fails else ok(batch('completed', True)))
    client, auth, _ = ready(delayed, ok(context()))
    with ThreadPoolExecutor() as pool:
        future = pool.submit(client.commit_batch, ID, manifest())
        assert entered.wait(5)
        if change == 'signout':
            auth.clear_session()
        else:
            client.get_context()
        release.set()
        with pytest.raises(RegistryError) as caught:
            future.result()
    assert caught.value.ambiguous
    assert (client.context is not None) == (change == 'context')


def test_defensive_context_copy():
    client, _, _ = ready()
    client.context['events'].clear()
    assert len(client.context['events']) == 1


@pytest.mark.parametrize('action', [lambda c: c.get_batch_status('../context'),
    lambda c: c.list_batches(limit=101), lambda c: c.lookup_certificate({'actor': USER}),
    lambda c: c.reserve_batch(ID, {}), lambda c: c.commit_batch(ID, {})])
def test_invalid_input_does_not_dispatch(action):
    client, _, fake = ready()
    with pytest.raises(RegistryError):
        action(client)
    assert len(fake.calls) == 1


@pytest.mark.parametrize('operation,data', [
    ('lookup', {'found': True}), ('lookup', {'found': 'false'}),
    ('list', {'batches': [{}], 'next_offset': None}),
    ('list', {'batches': [], 'next_offset': '25'}),
    ('reserve', {}), ('abandon', batch('completed')),
    ('commit', batch('completed', True, recovery=True))])
def test_endpoint_specific_malformed_responses(operation, data):
    client, _, _ = ready(ok(data))
    operations = {'lookup': lambda: client.lookup_certificate({'event_id': ID, 'email': 'issuer@example.test'}),
        'list': client.list_batches, 'reserve': lambda: client.reserve_batch(ID, reservation()),
        'abandon': lambda: client.abandon_batch(ID), 'commit': lambda: client.commit_batch(ID, manifest())}
    with pytest.raises(RegistryError, match='malformed_response'):
        operations[operation]()


def test_current_generation_allows_revalidated_historical_completed_rows():
    data = batch('completed', True, generation=OTHER)
    client, _, _ = ready(ok(data))
    assert client.get_batch_status(ID)['issuance_rows'][0]['issued_at'] == TIME
    assert client.context['registry_generation'] == GEN


def test_refresh_invalidates_context_without_automatic_refresh_or_dispatch():
    client, auth, fake = ready()
    auth._transport.responses.append(Response(200, tokens()))
    auth.refresh()
    assert client.context is None
    with pytest.raises(RegistryError, match='context_required'):
        client.reserve_batch(ID, reservation())
    assert len(fake.calls) == 1


def test_stale_context_response_cannot_replace_new_context():
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return ok(context())
    client, _, _ = ready(delayed, ok({**context(), 'registry_generation': OTHER}))
    with ThreadPoolExecutor() as pool:
        old = pool.submit(client.get_context)
        assert entered.wait(5)
        client.get_context()
        release.set()
        with pytest.raises(RegistryError):
            old.result()
    assert client.context['registry_generation'] == OTHER


def test_unhashable_error_code_is_safe_malformed_response():
    client, _, _ = ready(Response(503, {'error': {'code': ['SECRET']}, 'request_id': ID}))
    with pytest.raises(RegistryError) as caught:
        client.reserve_batch(ID, reservation())
    assert caught.value.ambiguous
    assert 'SECRET' not in str(caught.value)


def test_forbidden_context_never_grants_issuer_authority():
    auth, _ = signed_in()
    client = RegistryClient(CONFIG, auth, Fake(Response(403, {'error': {'code': 'FORBIDDEN'}, 'request_id': ID})))
    with pytest.raises(RegistryError, match='forbidden'):
        client.get_context()
    assert client.context is None and auth.lease().user_id == USER


def test_snapshot_only_endpoint_rejects_injected_issuance_rows():
    data = batch()
    data['issuance_rows'] = [{'code': 'GDG-2026-0000', 'email': 'synthetic@example.test', 'issued_at': TIME}]
    client, _, _ = ready(ok(data))
    with pytest.raises(RegistryError) as caught:
        client.reserve_batch(ID, reservation())
    assert caught.value.ambiguous


def test_unknown_error_code_is_redacted():
    client, _, _ = ready(Response(503, {'error': {'code': 'SENSITIVE_TOKEN_VALUE'}}))
    with pytest.raises(RegistryError) as caught:
        client.reserve_batch(ID, reservation())
    assert caught.value.code is None and caught.value.ambiguous


def test_mixed_error_success_envelope_is_not_definitive_rejection():
    client, _, _ = ready(Response(400, dict(error=dict(code='INVALID_REQUEST'), request_id=ID, data=batch())))
    with pytest.raises(RegistryError) as caught:
        client.reserve_batch(ID, reservation())
    assert caught.value.ambiguous
