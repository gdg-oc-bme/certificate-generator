from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from uuid import uuid4

import pytest

from recoveryJournal import RecoveryJournal, JournalError
from reservationRecovery import ReservationCoordinator, RecoveryError
from registryAuth import AuthService
from registryClient import RegistryClient
from registryTransport import RegistryError, Response
from test_registry_auth import CONFIG, USER, tokens
from test_registry_client import context, ok, ID, GEN, OTHER, HASH, TIME, CAP
from test_recovery_journal import intent


class Registry:
    """Synthetic stateful server exercised through the actual registry client."""
    def __init__(self):
        self.calls, self.batches = [], {}
        self.failure = None
        self.event_override = None
        self.context = context()
        self.entered = self.release = None

    def snapshot(self, data, extended=True):
        data = deepcopy(data)
        if extended:
            completed = data['state'] == 'completed'
            data.update(confirmed_at=TIME if completed else None, commit_hash=HASH if completed else None,
                commit_fingerprint_version=1, recovery_validation_required=False,
                issuance_rows=[dict(code=i['code'], email=i['email'], issued_at=i['issued_at']) for i in data['items']] if completed else [])
        return data

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, deepcopy(kwargs)))
        path = url.split('/registry-v1')[-1]
        if '/auth/v1/token' in url:
            return Response(200, tokens())
        if path == '/context':
            return ok(deepcopy(self.context))
        if path == '/certificates/lookup':
            return ok({'found':False})  # This fixture has no originating issued catalog.
        if path.startswith('/batches?'):
            return ok(dict(batches=[dict(id=b, event_id=self.event_override or d['_event'], issuer_id=USER,
                state=d['state'], created_at=TIME, review_after=TIME, confirmed_at=TIME if d['state']=='completed' else None,
                registry_generation=d['registry_generation'], stale=False) for b,d in self.batches.items()], next_offset=None))
        if path == '/batches' and method == 'POST':
            if self.entered:
                self.entered.set(); assert self.release.wait(5)
            if self.failure == 'timeout_before':
                raise RegistryError('timeout')
            if self.failure == 'reject':
                return Response(409, dict(error=dict(code='ISSUER_BUSY'), request_id=ID))
            batch_id, req = kwargs['body']['batch_id'], kwargs['body']['request']
            if batch_id not in self.batches:
                data = dict(batch_id=batch_id, state='reserved', registry_generation=self.context['registry_generation'], intent_hash=HASH,
                    formats=req['formats'], stale=False, year_valid=True, items=[], capacity=deepcopy(CAP), _event=req['event_id'])
                for n, wanted in enumerate(req['items']):
                    data['items'].append({**wanted, 'item_id':str(uuid4()), 'certificate_id':str(uuid4()),
                        'code_id':str(uuid4()), 'ordinal':n+1, 'code':f'GDG-2026-{n:04d}', 'kind':'new',
                        'code_state':'reserved', 'issued_at':None})
                self.batches[batch_id] = data
            if self.failure == 'timeout_after':
                raise RegistryError('timeout')
            if self.failure == 'server_after':
                return Response(503, dict(error=dict(code='SERVICE_UNAVAILABLE'), request_id=ID))
            result = self.snapshot(self.batches[batch_id], False)
            result.pop('_event')
            if self.failure == 'mismatch':
                result['items'][0]['client_item_id'] = OTHER
            return ok(result)
        batch_id = path.split('/')[2]
        data = self.batches.get(batch_id)
        if data is None:
            return Response(404, dict(error=dict(code='BATCH_NOT_FOUND'), request_id=ID))
        if path.endswith('/abandon'):
            data['state'] = 'abandoned'
            for i in data['items']:
                if i['kind'] == 'new': i['code_state'] = 'retired'
            if self.failure == 'abandon_timeout':
                raise RegistryError('timeout')
            result = self.snapshot(data, False)
        else:
            result = self.snapshot(data)
        result.pop('_event')
        return ok(result)


def setup(tmp_path):
    server = Registry()
    auth = AuthService(CONFIG, server, clock=lambda:100)
    auth.sign_in('issuer@example.test', 'synthetic-password')
    client = RegistryClient(CONFIG, auth, server)
    client.get_context()
    j = RecoveryJournal(tmp_path / 'journal.sqlite3')
    coordinator = ReservationCoordinator(j, auth, client)
    item, _, _ = intent()
    row = j.record(item)
    return coordinator, j, row, server, auth, client


def test_reserve_persisted_before_dispatch_and_repeated_calls(tmp_path):
    c,j,row,server,_,_ = setup(tmp_path)
    original = server.request
    def observe(method,url,**kwargs):
        if method == 'POST' and url.endswith('/batches'):
            assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state == 'reserve_dispatching'
        return original(method,url,**kwargs)
    c.client._transport.request = observe
    result = c.reserve(row.intent.batch_id)
    assert result.state == 'reserved' and result.mapping['items'][0]['email'] == 'synthetic@example.test'
    assert c.reserve(row.intent.batch_id) == result
    assert sum(url.endswith('/batches') for _,url,_ in server.calls) == 1


@pytest.mark.parametrize('failure,state', [('timeout_before','reserve_uncertain'),
    ('timeout_after','reserve_uncertain'), ('server_after','reserve_uncertain'),
    ('reject','reserve_rejected'), ('mismatch','blocked')])
def test_mutation_failure_outcomes_and_no_replacements(tmp_path,failure,state):
    c,j,row,server,_,_ = setup(tmp_path)
    server.failure = failure
    with pytest.raises((RegistryError,RecoveryError)):
        c.reserve(row.intent.batch_id)
    stored = j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert stored.state == state and stored.intent == row.intent
    assert len(j.unfinished(row.intent.project,row.intent.issuer)) == 1


def test_success_followed_by_persistence_failure_recovers_on_restart(tmp_path,monkeypatch):
    c,j,row,server,auth,client = setup(tmp_path)
    original = j.transition
    def fail(record,state,*args,**kwargs):
        if state == 'reserved': raise JournalError()
        return original(record,state,*args,**kwargs)
    monkeypatch.setattr(j,'transition',fail)
    with pytest.raises(JournalError): c.reserve(row.intent.batch_id)
    restarted = RecoveryJournal(j.path)
    assert restarted.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state == 'reserve_dispatching'
    fresh_auth = AuthService(CONFIG,server,clock=lambda:100)
    fresh_auth.sign_in('issuer@example.test','synthetic-password')
    fresh_client = RegistryClient(CONFIG,fresh_auth,server); fresh_client.get_context()
    fresh = ReservationCoordinator(restarted,fresh_auth,fresh_client)
    restored = fresh.reconcile(row.intent.batch_id)
    assert restored.state == 'reserved'
    assert restored.mapping['items'][0]['code'] == server.batches[row.intent.batch_id]['items'][0]['code']


def test_missing_status_requires_explicit_same_intent_replay(tmp_path):
    c,j,row,server,_,_ = setup(tmp_path)
    server.failure = 'timeout_before'
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    server.failure = None
    assert c.reconcile(row.intent.batch_id).state == 'blocked'
    before = len(server.calls)
    with pytest.raises(RecoveryError): c.reserve(row.intent.batch_id)
    assert len(server.calls) == before
    result = c.replay_missing(row.intent.batch_id)
    assert result.state == 'reserved' and result.intent.batch_id == row.intent.batch_id
    assert len(server.batches) == 1


@pytest.mark.parametrize('earlier_read', [None, 'missing', 'blocked', 'followed_by_replay'])
def test_definitive_rejection_can_remain_unresolved_without_blocking_new_issuance(
        tmp_path, earlier_read):
    from issuancePreparation import IssuancePreparer

    coordinator, journal, row, server, auth, client = setup(tmp_path)
    intent = row.intent
    server.failure = 'reject'
    with pytest.raises(RegistryError, match='ISSUER_BUSY'):
        coordinator.reserve(intent.batch_id)
    rejected = journal.get(intent.batch_id, intent.project, intent.issuer)
    assert rejected.state == 'reserve_rejected'
    if earlier_read == 'followed_by_replay':
        blocked = journal.transition(rejected, 'blocked', 'missing')
        replayed = journal.transition(blocked, 'reserve_dispatching', 'dispatch')
        journal.transition(replayed, 'reserve_rejected', 'rejected')
    elif earlier_read:
        journal.transition(rejected, 'blocked', earlier_read)
    before = list(journal.history(intent.batch_id, intent.project, intent.issuer))

    server.failure = None
    observed = coordinator.reconcile(intent.batch_id)
    restarted = RecoveryJournal(journal.path)
    assert observed == restarted.get(intent.batch_id, intent.project, intent.issuer)
    assert observed.state == 'reserve_rejected'
    assert observed.intent == intent and observed.mapping is None
    assert coordinator.replay_candidate(observed, intent.generation)
    assert list(restarted.history(intent.batch_id, intent.project, intent.issuer))[:len(before)] == before

    preparer = IssuancePreparer(auth, client)
    preparer.select_event(ID)
    second = coordinator.prepare(preparer, preparer.prepare_single('Second Synthetic', 'second@example.test'))
    assert coordinator.reserve(second.intent.batch_id).state == 'reserved'
    assert set(server.batches) == {second.intent.batch_id}
    assert not any(url.endswith('/abandon') for _, url, _ in server.calls)


def test_rejected_replay_does_not_resolve_earlier_ambiguous_dispatch(tmp_path):
    coordinator, journal, row, server, _, _ = setup(tmp_path)
    intent = row.intent
    server.failure = 'timeout_before'
    with pytest.raises(RegistryError, match='timeout'):
        coordinator.reserve(intent.batch_id)
    assert coordinator.reconcile(intent.batch_id).reason == 'missing'

    server.failure = 'reject'
    with pytest.raises(RegistryError, match='ISSUER_BUSY'):
        coordinator.replay_missing(intent.batch_id)
    current = journal.get(intent.batch_id, intent.project, intent.issuer)
    assert current.state == 'blocked' and current.intent == intent
    assert coordinator.reconcile(intent.batch_id).state == 'blocked'
    assert not server.batches


def test_r3_01_definitive_rejection_remains_nonblocking_after_generation_change(tmp_path):
    from issuancePreparation import IssuancePreparer

    coordinator, journal, row, server, auth, client = setup(tmp_path)
    intent = row.intent
    identity = (intent.batch_id, intent.project, intent.issuer)
    server.failure = 'reject'
    with pytest.raises(RegistryError, match='ISSUER_BUSY'):
        coordinator.reserve(intent.batch_id)
    rejected = journal.get(*identity)
    assert (rejected.state, rejected.reason, rejected.mapping) == ('reserve_rejected', 'issuer_busy', None)
    history = journal.history(*identity)

    server.failure = None
    server.context['registry_generation'] = OTHER
    client.get_context()
    observed = coordinator.reconcile(intent.batch_id)
    method, url, arguments = server.calls[-1]
    assert method == 'GET' and url.endswith('/batches/' + intent.batch_id)
    assert arguments['headers']['X-Registry-Generation'] == OTHER
    assert not coordinator.replay_candidate(observed, OTHER)
    calls = len(server.calls)
    with pytest.raises(RecoveryError, match='generation_changed'):
        coordinator.replay_missing(intent.batch_id)
    assert len(server.calls) == calls

    restarted = RecoveryJournal(journal.path)
    coordinator = ReservationCoordinator(restarted, auth, client)
    preparer = IssuancePreparer(auth, client)
    preparer.select_event(ID)
    second = coordinator.prepare(preparer, preparer.prepare_single('Second Synthetic', 'second@example.test'))
    assert second.intent.generation == OTHER
    assert coordinator.reserve(second.intent.batch_id).state == 'reserved'
    assert set(server.batches) == {second.intent.batch_id}
    posts = [(arguments['body']['batch_id'], arguments['headers']['X-Registry-Generation'])
             for method, url, arguments in server.calls
             if method == 'POST' and url.endswith('/batches')]
    assert posts == [(intent.batch_id, GEN), (second.intent.batch_id, OTHER)]
    assert observed == rejected == restarted.get(*identity)
    assert observed.intent == intent and restarted.history(*identity) == history


def test_r3_01_stale_blocked_rejection_still_requires_same_generation_for_restoration(tmp_path):
    coordinator, journal, row, server, _, client = setup(tmp_path)
    intent = row.intent
    identity = (intent.batch_id, intent.project, intent.issuer)
    server.failure = 'reject'
    with pytest.raises(RegistryError, match='ISSUER_BUSY'):
        coordinator.reserve(intent.batch_id)
    blocked = journal.transition(journal.get(*identity), 'blocked', 'missing')
    assert journal.definitive_rejection(blocked)
    history = journal.history(*identity)

    server.failure = None
    server.context['registry_generation'] = OTHER
    client.get_context()
    assert coordinator.reconcile(intent.batch_id) == blocked
    assert journal.get(*identity) == blocked and journal.history(*identity) == history
    assert not coordinator.replay_candidate(blocked, OTHER)


@pytest.mark.parametrize('current_generation', [GEN, OTHER])
def test_restart_preserves_lock_after_legacy_rejection_of_an_ambiguous_replay(tmp_path, current_generation):
    from issuancePreparation import IssuancePreparer

    _, journal, row, server, auth, client = setup(tmp_path)
    intent = row.intent
    dispatched = journal.transition(row, 'reserve_dispatching', 'dispatch')
    uncertain = journal.transition(dispatched, 'reserve_uncertain', 'uncertain')
    replayed = journal.transition(uncertain, 'reserve_dispatching', 'dispatch')
    # Older desktop builds could label a definitive replay rejection this way
    # even while the original request was still unresolved.
    journal.transition(replayed, 'reserve_rejected', 'rejected')
    server.context['registry_generation'] = current_generation
    client.get_context()
    coordinator = ReservationCoordinator(RecoveryJournal(journal.path), auth, client)
    preparer = IssuancePreparer(auth, client)
    preparer.select_event(ID)
    second = coordinator.prepare(preparer, preparer.prepare_single('Second Synthetic', 'second@example.test'))
    with pytest.raises(JournalError, match='issuer_operation_unresolved'):
        coordinator.reserve(second.intent.batch_id)
    observed = coordinator.reconcile(intent.batch_id)
    assert observed.state == 'blocked' and observed.intent == intent
    assert not any(method == 'POST' and url.endswith('/batches') for method, url, _ in server.calls)


@pytest.mark.parametrize('current_generation', [GEN, OTHER])
@pytest.mark.parametrize('status,payload', [
    (404, {'error': {'code': 'BATCH_NOT_FOUND'}, 'request_id': 'invalid'}),
    (403, {'error': {'code': 'FORBIDDEN'}, 'request_id': ID}),
    (503, {'error': {'code': 'RECOVERY_REQUIRED'}, 'request_id': ID}),
])
def test_non_authoritative_missing_cannot_clear_old_rejection_lock(tmp_path, status, payload, current_generation):
    coordinator, journal, row, server, _, client = setup(tmp_path)
    intent = row.intent
    server.failure = 'reject'
    with pytest.raises(RegistryError):
        coordinator.reserve(intent.batch_id)
    rejected = journal.get(intent.batch_id, intent.project, intent.issuer)
    blocked = journal.transition(rejected, 'blocked', 'missing')
    server.context['registry_generation'] = current_generation
    client.get_context()
    original = server.request

    def unavailable(method, url, **kwargs):
        if method == 'GET' and url.endswith('/' + intent.batch_id):
            return Response(status, payload)
        return original(method, url, **kwargs)

    server.request = unavailable
    with pytest.raises(RegistryError):
        coordinator.reconcile(intent.batch_id)
    assert journal.get(intent.batch_id, intent.project, intent.issuer) == blocked


def test_stale_generation_missing_retains_lock_for_operator_recovery(tmp_path):
    from issuancePreparation import IssuancePreparer

    coordinator, journal, row, server, auth, client = setup(tmp_path)
    intent = row.intent
    server.failure = 'timeout_before'
    with pytest.raises(RegistryError, match='timeout'):
        coordinator.reserve(intent.batch_id)
    server.failure = None
    server.context['registry_generation'] = OTHER
    client.get_context()
    observed = coordinator.reconcile(intent.batch_id)
    assert (observed.state, observed.reason, observed.mapping) == ('blocked', 'missing', None)
    assert not coordinator.replay_candidate(observed, OTHER)
    assert observed.intent == intent
    with pytest.raises(RecoveryError, match='generation_changed'):
        coordinator.replay_missing(intent.batch_id)
    with pytest.raises(RecoveryError, match='generation_changed'):
        coordinator.abandonment_eligibility(intent.batch_id)

    restarted = RecoveryJournal(journal.path)
    coordinator = ReservationCoordinator(restarted, auth, client)
    assert restarted.get(intent.batch_id, intent.project, intent.issuer) == observed
    preparer = IssuancePreparer(auth, client)
    preparer.select_event(ID)
    second = coordinator.prepare(preparer, preparer.prepare_single('Second Synthetic', 'second@example.test'))
    with pytest.raises(JournalError, match='issuer_operation_unresolved'):
        coordinator.reserve(second.intent.batch_id)
    assert not any(method == 'POST' and url.endswith('/batches')
                   and kwargs['body']['batch_id'] == second.intent.batch_id
                   for method, url, kwargs in server.calls)
    assert not any(url.endswith('/abandon') for _, url, _ in server.calls)


@pytest.mark.parametrize('crash_state', ['prepared','reserve_dispatching','reserve_uncertain'])
def test_crash_states_do_not_automatically_dispatch(tmp_path,crash_state):
    c,j,row,server,_,_ = setup(tmp_path)
    if crash_state != 'prepared':
        row = j.transition(row,'reserve_dispatching','dispatch')
    if crash_state == 'reserve_uncertain':
        row = j.transition(row,'reserve_uncertain','uncertain')
    restart = ReservationCoordinator(RecoveryJournal(j.path),c.auth,c.client)
    restart.reconcile(row.intent.batch_id)
    assert not any(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)


def test_generation_changes_block_mutations_but_allow_history(tmp_path):
    c,j,row,server,_,client = setup(tmp_path)
    result = c.reserve(row.intent.batch_id)
    server.context['registry_generation'] = OTHER
    client.get_context()
    assert c.reconcile(row.intent.batch_id).state == 'blocked'
    with pytest.raises(RecoveryError): c.abandon(row.intent.batch_id)
    server.batches[row.intent.batch_id]['state'] = 'completed'
    for i in server.batches[row.intent.batch_id]['items']:
        i['code_state']='issued'; i['issued_at']=TIME
    observed = c.reconcile(row.intent.batch_id)
    assert observed.state == 'completed_observed'
    assert observed.mapping['registry_generation'] == GEN


def test_explicit_abandonment_and_ambiguous_retirement(tmp_path):
    c,j,row,server,_,_ = setup(tmp_path)
    c.reserve(row.intent.batch_id)
    server.failure = 'abandon_timeout'
    with pytest.raises(RegistryError): c.abandon(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state == 'abandon_uncertain'
    server.failure = None
    retired = c.reconcile(row.intent.batch_id)
    assert retired.state == 'retired' and retired.mapping['items'][0]['code_state']=='retired'
    before = len(server.calls)
    assert c.abandon(row.intent.batch_id).state == 'retired'
    assert len(server.calls) == before


def test_completed_cannot_be_abandoned(tmp_path):
    c,j,row,server,_,_ = setup(tmp_path)
    c.reserve(row.intent.batch_id)
    server.batches[row.intent.batch_id]['state']='completed'
    for i in server.batches[row.intent.batch_id]['items']:
        i['code_state']='issued'; i['issued_at']=TIME
    assert c.reconcile(row.intent.batch_id).state=='completed_observed'
    with pytest.raises(RecoveryError): c.abandon(row.intent.batch_id)


def test_issuer_isolation_and_admin_cannot_adopt(tmp_path):
    c,j,row,server,auth,client = setup(tmp_path)
    other_tokens = tokens(user=OTHER)
    original = server.request
    def new_account(method,url,**kwargs):
        if '/auth/v1/token' in url: return Response(200,other_tokens)
        return original(method,url,**kwargs)
    server.request = new_account
    auth.sign_in('other@example.test','synthetic-password')
    server.context.update(user_id=OTHER,role='registry_admin')
    client.get_context()
    assert c.discover() == ()
    with pytest.raises(JournalError): c.reconcile(row.intent.batch_id)


def test_multiple_connections_prevent_duplicate_dispatch_and_stale_results(tmp_path):
    c,j,row,server,auth,client = setup(tmp_path)
    server.entered,server.release=Event(),Event()
    other = ReservationCoordinator(RecoveryJournal(j.path),auth,client)
    with ThreadPoolExecutor() as pool:
        pending=pool.submit(c.reserve,row.intent.batch_id)
        assert server.entered.wait(5)
        with pytest.raises(RecoveryError): other.reserve(row.intent.batch_id)
        # Account/context replacement while response is pending must never expose it.
        client.invalidate_context()
        server.release.set()
        with pytest.raises((RegistryError,RecoveryError)): pending.result()
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state in ('reserve_uncertain','blocked')
    assert sum(url.endswith('/batches') for _,url,_ in server.calls)==1


def test_event_evidence_and_mapping_mismatch_block(tmp_path):
    c,j,row,server,_,_ = setup(tmp_path)
    server.event_override=OTHER
    with pytest.raises(RecoveryError): c.reserve(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='blocked'


def test_coordinator_prepare_persists_full_intent_only(tmp_path):
    from issuancePreparation import IssuancePreparer
    c,j,_,server,auth,client=setup(tmp_path)
    p=IssuancePreparer(auth,client); p.select_event(ID)
    prepared=p.prepare_single('Synthetic','a@example.test')
    record=c.prepare(p,prepared)
    assert record.state=='prepared' and record.intent.request['items'][0]['email']=='a@example.test'
    assert not server.batches


def test_existing_snapshot_differences_are_preserved_and_missing_assets_block(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    server.failure='timeout_after'
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    data=server.batches[row.intent.batch_id]['items'][0]
    data.update(kind='existing',code_state='issued',issued_at=TIME,display_title='Original title',email='SYNTHETIC@example.test')
    server.failure=None
    restored=c.reconcile(row.intent.batch_id)
    assert restored.state=='reserved' and restored.mapping['items'][0]['display_title']=='Original title'
    data.update(render_profile='historical-profile-v1')
    # Once a mapping is pinned, even a new valid-looking snapshot must not change it.
    with pytest.raises(RecoveryError): c.reconcile(row.intent.batch_id)


def test_unavailable_historical_assets_recorded_without_substitution(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    server.failure='timeout_after'
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    server.failure=None
    origin=server.batches[row.intent.batch_id]['items'][0]
    origin.update(kind='existing',code_state='issued',issued_at=TIME,render_profile='historical-profile-v1')
    record=c.reconcile(row.intent.batch_id)
    assert record.state=='blocked' and record.mapping['items'][0]['render_profile']=='historical-profile-v1'


@pytest.mark.parametrize('status_kind',['completed_unvalidated','expired','abandoned'])
def test_historical_terminal_states_do_not_imply_export(tmp_path,status_kind):
    c,j,row,server,_,client=setup(tmp_path)
    c.reserve(row.intent.batch_id)
    data=server.batches[row.intent.batch_id]
    data['state']='completed' if status_kind=='completed_unvalidated' else status_kind
    for i in data['items']:
        i['code_state']='issued' if data['state']=='completed' else 'retired'
        i['issued_at']=TIME if data['state']=='completed' else None
    if status_kind=='completed_unvalidated':
        original=server.snapshot
        def unvalidated(data,extended=True):
            value=original(data,extended)
            if extended: value.update(recovery_validation_required=True,issuance_rows=[])
            return value
        server.snapshot=unvalidated
    server.context['registry_generation']=OTHER; client.get_context()
    result=c.reconcile(row.intent.batch_id)
    assert result.state==('completed_observed' if status_kind=='completed_unvalidated' else 'retired')
    if status_kind=='completed_unvalidated': assert result.mapping['issuance_rows']==[]


def test_explicit_successful_abandonment_persists_before_network(tmp_path):
    c,j,row,server,_,_=setup(tmp_path); c.reserve(row.intent.batch_id)
    original=server.request
    def observe(method,url,**kwargs):
        if url.endswith('/abandon'):
            assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='abandon_pending'
        return original(method,url,**kwargs)
    server.request=observe
    assert c.abandon(row.intent.batch_id).state=='retired'
    assert server.batches[row.intent.batch_id]['items'][0]['code_state']=='retired'


def test_acknowledged_mapping_missing_remote_never_replayed(tmp_path):
    c,j,row,server,_,_=setup(tmp_path); c.reserve(row.intent.batch_id)
    server.batches.clear()
    assert c.reconcile(row.intent.batch_id).state=='blocked'
    with pytest.raises(RecoveryError): c.replay_missing(row.intent.batch_id)
    assert not server.batches


def test_another_reserved_batch_can_be_inspected_but_not_adopted(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    other=str(uuid4())
    server.request('POST',CONFIG.edge_url+'/batches',body={'batch_id':other,'request':row.intent.request})
    server.failure='reject'
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    assert c.inspect_reserved()[0]['id']==other
    assert c.inspect_remote(other)['batch_id']==other
    with pytest.raises(JournalError): c.reconcile(other)
    assert server.batches[other]['state']=='reserved'


def test_wrong_project_cannot_discover_or_load(tmp_path):
    from registryConfig import RegistryConfig
    c,j,row,server,_,_=setup(tmp_path)
    config=RegistryConfig('https://different.example.test','sb_publishable_synthetic')
    auth=AuthService(config,server,clock=lambda:100); auth.sign_in('issuer@example.test','synthetic')
    client=RegistryClient(config,auth,server); client.get_context()
    wrong=ReservationCoordinator(j,auth,client)
    assert wrong.discover()==()
    with pytest.raises(JournalError): wrong.reconcile(row.intent.batch_id)


def test_expired_session_prevents_dispatch(tmp_path):
    c,j,row,server,auth,_=setup(tmp_path)
    auth._clock=lambda:99999
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    assert not server.batches and j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='prepared'


@pytest.mark.parametrize('code',['REGISTRY_MAINTENANCE','RECOVERY_REQUIRED','GENERATION_CHANGED'])
def test_recovery_errors_never_replay(tmp_path,code):
    c,j,row,server,_,_=setup(tmp_path); c.reserve(row.intent.batch_id)
    original=server.request
    def deny(method,url,**kwargs):
        if method=='GET' and '/batches/' in url:
            return Response(409 if code=='GENERATION_CHANGED' else 503,dict(error=dict(code=code),request_id=ID))
        return original(method,url,**kwargs)
    server.request=deny
    with pytest.raises(RegistryError): c.reconcile(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='blocked'
    assert sum(url.endswith('/batches') for _,url,_ in server.calls)==1


def test_local_state_must_match_authoritative_mapping_lifecycle(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    record=c.reserve(row.intent.batch_id)
    data=deepcopy(server.batches[row.intent.batch_id]); data.pop('_event')
    data['state']='completed'
    for item in data['items']: item.update(code_state='issued',issued_at=TIME)
    data=server.snapshot(data)
    with pytest.raises(JournalError): j.transition(record,'reserved','observed',mapping=data)


def test_invalid_new_claim_lifecycle_is_blocked(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    server.failure='timeout_after'
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    server.failure=None
    server.batches[row.intent.batch_id]['items'][0].update(code_state='issued',issued_at=TIME)
    with pytest.raises(RecoveryError): c.reconcile(row.intent.batch_id)


def test_account_replacement_during_discovery_cannot_disclose_old_operations(tmp_path,monkeypatch):
    c,j,row,_,auth,_=setup(tmp_path)
    original=j.unfinished
    def replace_account(project,issuer):
        records=original(project,issuer)
        auth.clear_session()
        return records
    monkeypatch.setattr(j,'unfinished',replace_account)
    with pytest.raises(RegistryError): c.discover()


def test_persistence_failure_before_dispatch_prevents_remote_call(tmp_path,monkeypatch):
    c,j,row,server,_,_=setup(tmp_path)
    def fail(*args,**kwargs): raise JournalError()
    monkeypatch.setattr(j,'transition',fail)
    with pytest.raises(JournalError): c.reserve(row.intent.batch_id)
    assert not server.batches


def test_year_rollover_rejection_is_not_recorded_as_rollback(tmp_path):
    c,j,row,server,_,_=setup(tmp_path)
    original=server.request
    def rollover(method,url,**kwargs):
        if method=='POST' and url.endswith('/batches'):
            return Response(409,dict(error=dict(code='BATCH_EXPIRED_OR_YEAR_CHANGED'),request_id=ID))
        return original(method,url,**kwargs)
    server.request=rollover
    with pytest.raises(RegistryError): c.reserve(row.intent.batch_id)
    result=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert result.state=='blocked' and result.reason=='observed'


def test_repeated_preparation_reuses_recorded_uuid_for_identical_intent(tmp_path):
    from issuancePreparation import IssuancePreparer
    c,j,_,_,auth,client=setup(tmp_path)
    p=IssuancePreparer(auth,client); p.select_event(ID)
    prepared=p.prepare_single('Another','another@example.test')
    first=c.prepare(p,prepared)
    second=c.prepare(p,prepared)
    assert first.intent.batch_id==second.intent.batch_id
    assert first.intent.request==second.intent.request


def test_other_local_unresolved_dispatch_blocks_conflicting_batch(tmp_path):
    from issuancePreparation import IssuancePreparer
    c,j,row,server,auth,client=setup(tmp_path)
    p=IssuancePreparer(auth,client); p.select_event(ID)
    second=c.prepare(p,p.prepare_single('Other','other@example.test'))
    c.reserve(row.intent.batch_id)
    with pytest.raises(JournalError): c.reserve(second.intent.batch_id)
    assert len(server.batches)==1


@pytest.mark.parametrize('after_commit',[False,True])
def test_mapping_transaction_failure_after_remote_success(tmp_path,monkeypatch,after_commit):
    import sqlite3
    c,j,row,server,auth,client=setup(tmp_path)
    class Fault(sqlite3.Connection):
        fail_mapping=False
        def execute(self,sql,parameters=()):
            if sql.startswith('UPDATE operations SET state=') and parameters[0]=='reserved':
                self.fail_mapping=True
            return super().execute(sql,parameters)
        def commit(self):
            if self.fail_mapping:
                if after_commit: super().commit()
                raise sqlite3.OperationalError('PRIVATE SQL FAILURE')
            return super().commit()
    def connect():
        db=sqlite3.connect(j.path,isolation_level=None,factory=Fault); db.row_factory=sqlite3.Row
        return db
    monkeypatch.setattr(j,'_connect',connect)
    with pytest.raises(JournalError) as caught: c.reserve(row.intent.batch_id)
    assert 'PRIVATE' not in str(caught.value)
    fresh=RecoveryJournal(j.path)
    persisted=fresh.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert persisted.state==('reserved' if after_commit else 'reserve_dispatching')
    recovered=ReservationCoordinator(fresh,auth,client).reconcile(row.intent.batch_id)
    assert recovered.state=='reserved' and len(server.batches)==1


@pytest.mark.parametrize('change',['logout','refresh'])
def test_session_change_during_dispatch_keeps_outcome_uncertain(tmp_path,change):
    c,j,row,server,auth,client=setup(tmp_path)
    server.entered,server.release=Event(),Event()
    with ThreadPoolExecutor() as pool:
        worker=pool.submit(c.reserve,row.intent.batch_id)
        assert server.entered.wait(5)
        if change=='logout': auth.clear_session()
        else:
            auth.refresh(); client.get_context()
        server.release.set()
        with pytest.raises((RegistryError,RecoveryError)): worker.result()
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state in ('reserve_uncertain','blocked')
    if change=='refresh':
        assert client.context is not None
        assert c.reconcile(row.intent.batch_id).state=='reserved'


def test_coordinator_never_renders_commits_exports_or_distributes(tmp_path,monkeypatch):
    import certificateEditor,certificateDistribution,driveUpload
    c,j,row,_,_,client=setup(tmp_path)
    def forbidden(*args,**kwargs): pytest.fail('out-of-scope side effect')
    monkeypatch.setattr(certificateEditor,'edit_certificate',forbidden)
    monkeypatch.setattr(client,'commit_batch',forbidden)
    monkeypatch.setattr(certificateDistribution,'send_matched_certificates',forbidden)
    monkeypatch.setattr(certificateDistribution,'export_distribution_report',forbidden)
    monkeypatch.setattr(driveUpload,'Upload',forbidden)
    assert c.reserve(row.intent.batch_id).state=='reserved'
    assert c.reconcile(row.intent.batch_id).state=='reserved'
    assert c.abandon(row.intent.batch_id).state=='retired'
