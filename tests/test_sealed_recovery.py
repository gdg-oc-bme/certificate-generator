from copy import deepcopy
import sqlite3

import pytest

from test_issuance_confirmation import setup_confirmation
from test_registry_client import ID,ok
from registryTransport import RegistryError,Response
from recoveryJournal import JournalError
from reservationRecovery import ReservationCoordinator,RecoveryError
from distributionJournal import DistributionJournal
from issuanceEvidence import ConfirmationError


def sql_ordering(server):
    """Simulate serialized RPC lifecycle checks, NOT a PostgreSQL integration test."""
    from threading import RLock
    request=server.request;lock=RLock()
    def ordered(method,url,**kw):
        with lock:
            if method=='POST' and url.endswith('/batches'):
                if any(b['state']=='reserved' for b in server.batches.values()):
                    return Response(409,{'error':{'code':'ISSUER_BUSY'},'request_id':ID})
                used={i['code'] for b in server.batches.values() for i in b['items']}
                response=request(method,url,**kw)
                data=server.batches[kw['body']['batch_id']]
                for item in data['items']:
                    suffix=0
                    while f'GDG-2026-{suffix:04d}' in used:suffix+=1
                    item['code']=f'GDG-2026-{suffix:04d}';used.add(item['code'])
                value=server.snapshot(data,False);value.pop('_event');return ok(value)
            if method=='POST' and url.endswith(('/commit','/abandon')):
                data=server.batches[url.split('/')[-2]]
                code=('BATCH_COMPLETED' if url.endswith('/abandon') and data['state']=='completed' else
                    'BATCH_EXPIRED_OR_YEAR_CHANGED' if url.endswith('/commit') and data['state'] not in ('reserved','completed') else None)
                if code:return Response(409,{'error':{'code':code},'request_id':ID})
            return request(method,url,**kw)
    server.request=ordered


def rejected(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);request=server.request
    server.event_closed=True
    def closed(method,url,**kw):
        if (url.endswith('/commit') and server.event_closed and
            server.batches[url.split('/')[-2]]['state']=='reserved' and
            server.batches[url.split('/')[-2]]['_event']==row.intent.request['event_id'] and
            any(i['kind']=='new' for i in server.batches[url.split('/')[-2]]['items'])):
            server.calls.append((method,url,deepcopy(kw)))
            return Response(409,{'error':{'code':'EVENT_UNAVAILABLE'},'request_id':ID})
        return request(method,url,**kw)
    server.request=closed
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    return service,j,row,server


def test_sealed_rejection_records_safe_durable_endpoint_evidence(tmp_path):
    service,j,row,server=rejected(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert issue.state=='commit_rejected'
    assert issue.evidence['kind']=='definitive_commit_rejection'
    assert issue.evidence['code']=='EVENT_UNAVAILABLE' and issue.evidence['status']==409
    assert issue.evidence['request_id']==ID
    assert DistributionJournal(j.path).get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==issue


def test_reviewed_sealed_abandonment_preserves_manifest_and_retires_without_reopening_event(tmp_path):
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    with pytest.raises(RecoveryError):c.abandon(row.intent.batch_id)  # ordinary unreviewed path remains closed
    plan=c.abandonment_eligibility(row.intent.batch_id)
    assert plan.sealed
    retired=c.abandon(row.intent.batch_id,plan=plan)
    assert retired.state=='retired' and server.event_closed
    assert server.batches[row.intent.batch_id]['state']=='abandoned'
    current=DistributionJournal(j.path).get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert current.document==original.document
    assert current.state=='confirmation_blocked'
    with sqlite3.connect(j.path) as db:
        evidence=[x[0] for x in db.execute('SELECT evidence FROM issuance_events WHERE evidence IS NOT NULL ORDER BY revision')]
    assert 'definitive_commit_rejection' in evidence[0] and 'sealed_abandonment_review' in evidence[1]
    assert not (tmp_path/'csv').exists()


def test_retired_sealed_batch_allows_unrelated_event_issuance_without_reopening(tmp_path):
    from issuancePreparation import IssuancePreparer
    from issuanceWorkflow import IssuanceWorkflow
    from test_registry_client import OTHER
    service,j,row,server=rejected(tmp_path);sql_ordering(server)
    c=ReservationCoordinator(j,service.auth,service.client);plan=c.abandonment_eligibility(row.intent.batch_id)
    c.abandon(row.intent.batch_id,plan=plan)
    next_event=deepcopy(server.context['events'][0]);next_event['id']=OTHER
    server.context['events'][0]['state']='closed'
    server.context['events'].append(next_event);service.client.get_context()
    p=IssuancePreparer(service.auth,service.client);p.select_event(OTHER)
    value=p.prepare_single('Unrelated Synthetic','unrelated@example.test',output_format='JPG')
    w=IssuanceWorkflow(DistributionJournal(j.path),service.auth,service.client,staging=service.renderer.staging)
    result=w.start(p,value,csv_destination=tmp_path/'nextcsv')
    assert result.confirmation.confirmed and result.batch_id!=row.intent.batch_id
    assert server.event_closed and server.context['events'][0]['state']=='closed'
    assert server.batches[row.intent.batch_id]['state']=='abandoned'
    old=server.batches[row.intent.batch_id]['items'][0]
    assert old['code_state']=='retired' and server.batches[result.batch_id]['items'][0]['code']!=old['code']


@pytest.mark.parametrize('outcome',['timeout_before','timeout_after','SERVICE_UNAVAILABLE','malformed','bad_hash','COMMIT_CONFLICT'])
def test_uncertain_or_nonallowlisted_commit_cannot_gain_abandonment_from_reserved_status(tmp_path,outcome):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure=outcome
    with pytest.raises((RegistryError,ConfirmationError)):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    c=ReservationCoordinator(j,service.auth,service.client)
    with pytest.raises(RecoveryError):c.abandonment_eligibility(row.intent.batch_id)
    try:service.reconcile(row.intent.batch_id)
    except (RegistryError,ConfirmationError):pass
    with pytest.raises(RecoveryError):c.abandonment_eligibility(row.intent.batch_id)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_uncertain_commit_can_obtain_new_definitive_evidence_only_through_explicit_exact_replay(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_before'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer);request=server.request
    def closed(method,url,**kw):
        if url.endswith('/commit'):return Response(409,{'error':{'code':'EVENT_UNAVAILABLE'},'request_id':ID})
        return request(method,url,**kw)
    server.request=closed;service.reconcile(row.intent.batch_id)
    c=ReservationCoordinator(j,service.auth,service.client)
    with pytest.raises(RecoveryError):c.abandonment_eligibility(row.intent.batch_id)
    with pytest.raises(RegistryError):service.replay(row.intent.batch_id)
    plan=c.abandonment_eligibility(row.intent.batch_id)
    assert plan.sealed and c.abandon(row.intent.batch_id,plan=plan).state=='retired'
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).document==original.document


def test_abandonment_wins_then_delayed_remote_commit_cannot_issue(tmp_path):
    service,j,row,server=rejected(tmp_path);sql_ordering(server)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    c=ReservationCoordinator(j,service.auth,service.client)
    assert c.abandon(row.intent.batch_id,plan=c.abandonment_eligibility(row.intent.batch_id)).state=='retired'
    server.event_closed=False
    with pytest.raises(RegistryError) as error:service.client.commit_batch(row.intent.batch_id,original.manifest)
    assert error.value.code=='BATCH_EXPIRED_OR_YEAR_CHANGED'
    assert service.reconcile(row.intent.batch_id).state=='retired'
    assert server.batches[row.intent.batch_id]['items'][0]['code_state']=='retired'
    assert not (tmp_path/'csv').exists()


@pytest.mark.parametrize('conflicting_manifest',[False,True])
def test_remote_commit_wins_after_review_before_abandonment_dispatch(tmp_path,conflicting_manifest):
    from test_registry_client import HASH
    service,j,row,server=rejected(tmp_path);sql_ordering(server)
    c=ReservationCoordinator(j,service.auth,service.client)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    plan=c.abandonment_eligibility(row.intent.batch_id);request=server.request
    def remote_computer(method,url,**kw):
        if url.endswith('/abandon'):
            server.event_closed=False
            manifest=deepcopy(original.manifest)
            if conflicting_manifest:manifest['artifacts'][0]['sha256']='f'*64
            remote=request('POST',url.removesuffix('/abandon')+'/commit',body=manifest)
            assert remote.status==200
        return request(method,url,**kw)
    server.request=remote_computer
    with pytest.raises(RegistryError) as error:c.abandon(row.intent.batch_id,plan=plan)
    assert error.value.code=='BATCH_COMPLETED'
    assert server.batches[row.intent.batch_id]['state']=='completed'
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state!='retired'
    if conflicting_manifest:
        with pytest.raises(ConfirmationError):service.reconcile(row.intent.batch_id)
        assert not (tmp_path/'csv').exists()
    else:
        assert service.reconcile(row.intent.batch_id).confirmed
        assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='completed_observed'
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).document==original.document


@pytest.mark.parametrize('failure',['response_loss','persistence','before_send'])
def test_sealed_abandonment_ambiguity_restart_and_commit_replay_fencing(tmp_path,monkeypatch,failure):
    service,j,row,server=rejected(tmp_path);sql_ordering(server)
    c=ReservationCoordinator(j,service.auth,service.client);plan=c.abandonment_eligibility(row.intent.batch_id)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    if failure=='response_loss':server.failure='abandon_timeout'
    elif failure=='before_send':
        request=server.request
        def timeout(method,url,**kw):
            if url.endswith('/abandon'):raise RegistryError('timeout')
            return request(method,url,**kw)
        server.request=timeout
    else:
        transition=j.transition
        def fail(record,state,*a,**kw):
            if state=='retired':raise JournalError()
            return transition(record,state,*a,**kw)
        monkeypatch.setattr(j,'transition',fail)
    with pytest.raises((RegistryError,JournalError)):c.abandon(row.intent.batch_id,plan=plan)
    fresh=DistributionJournal(j.path)
    from issuanceConfirmation import IssuanceConfirmation
    recovered=IssuanceConfirmation(fresh,service.auth,service.client,service.renderer)
    if failure=='before_send':
        assert recovered.reconcile(row.intent.batch_id).state=='abandonment_unresolved'
        with pytest.raises(ConfirmationError,match='abandonment_requires_reconciliation'):recovered.replay(row.intent.batch_id)
        assert server.batches[row.intent.batch_id]['state']=='reserved'
    else:
        assert recovered.reconcile(row.intent.batch_id).state=='retired'
        assert fresh.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='retired'
    assert fresh.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).document==original.document
    assert not (tmp_path/'csv').exists()


@pytest.mark.parametrize('restriction',['issuer','project','generation','recovery','completed','missing','reserved_hash'])
def test_sealed_review_requires_current_original_identity_and_fresh_reserved_evidence(tmp_path,restriction):
    from registryAuth import AuthService
    from registryClient import RegistryClient
    from registryConfig import RegistryConfig
    from test_registry_auth import tokens
    from test_registry_client import OTHER
    service,j,row,server=rejected(tmp_path);auth,client=service.auth,service.client;request=server.request
    if restriction=='issuer':
        def other(method,url,**kw):
            if '/auth/v1/token' in url:return Response(200,tokens(user=OTHER))
            return request(method,url,**kw)
        server.request=other;auth.sign_in('other@example.test','synthetic')
        server.context.update(user_id=OTHER,role='registry_admin');client.get_context()
    elif restriction=='project':
        config=RegistryConfig('https://other.example.test','sb_publishable_synthetic')
        auth=AuthService(config,server,clock=lambda:100);auth.sign_in('a@example.test','synthetic')
        client=RegistryClient(config,auth,server);client.get_context()
    elif restriction=='generation':server.context['registry_generation']=OTHER;client.get_context()
    elif restriction=='completed':server.batches[row.intent.batch_id]['state']='completed'
    elif restriction=='missing':server.batches.clear()
    elif restriction=='reserved_hash':server.batches[row.intent.batch_id]['intent_hash']='f'*64
    else:
        def recovery(method,url,**kw):
            if '/batches' in url:return Response(503,{'error':{'code':'RECOVERY_REQUIRED'},'request_id':ID})
            return request(method,url,**kw)
        server.request=recovery
    c=ReservationCoordinator(j,auth,client)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    with pytest.raises((RegistryError,RecoveryError,JournalError)):c.abandonment_eligibility(row.intent.batch_id)
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==original
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_fresh_login_same_issuer_can_review_and_retire_sealed_rejection(tmp_path):
    from registryAuth import AuthService
    from registryClient import RegistryClient
    from test_registry_auth import CONFIG
    service,j,row,server=rejected(tmp_path)
    auth=AuthService(CONFIG,server,clock=lambda:100);auth.sign_in('issuer@example.test','synthetic')
    client=RegistryClient(CONFIG,auth,server);client.get_context()
    c=ReservationCoordinator(DistributionJournal(j.path),auth,client)
    assert c.abandon(row.intent.batch_id,plan=c.abandonment_eligibility(row.intent.batch_id)).state=='retired'


@pytest.mark.parametrize('change',['session','context','revision','new_rejection','in_flight'])
def test_sealed_plan_cannot_dispatch_after_relevant_change(tmp_path,change):
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    plan=c.abandonment_eligibility(row.intent.batch_id)
    if change=='session':service.auth.sign_in('issuer@example.test','synthetic');service.client.get_context()
    elif change=='context':service.client.get_context()
    elif change=='revision':
        current=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer);j.transition(current,'blocked','blocked')
    elif change=='new_rejection':
        with pytest.raises(RegistryError):service.replay(row.intent.batch_id)
    else:
        issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer);j.update_issue(issue,'commit_dispatching','dispatch')
    with pytest.raises((RecoveryError,JournalError)):c.abandon(row.intent.batch_id,plan=plan)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_another_local_instance_is_excluded_while_sealed_abandonment_is_in_flight(tmp_path):
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    plan=c.abandonment_eligibility(row.intent.batch_id);entered,release=Event(),Event();request=server.request
    def paused(method,url,**kw):
        if url.endswith('/abandon'):entered.set();assert release.wait(10)
        return request(method,url,**kw)
    server.request=paused
    other=ReservationCoordinator(DistributionJournal(j.path),service.auth,service.client)
    with ThreadPoolExecutor() as pool:
        running=pool.submit(c.abandon,row.intent.batch_id,plan=plan);assert entered.wait(10)
        with pytest.raises(RecoveryError,match='operation_busy'):other.abandonment_eligibility(row.intent.batch_id)
        with pytest.raises(ConfirmationError):service.replay(row.intent.batch_id)
        release.set();assert running.result().state=='retired'
    assert sum(url.endswith('/abandon') for _,url,_ in server.calls)==1


def test_dispatch_persistence_failure_rolls_back_review_and_prevents_network(tmp_path,monkeypatch):
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    plan=c.abandonment_eligibility(row.intent.batch_id)
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    record=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    original_read=j._record
    def fail(db,value):
        if value is not None and value['state']=='abandon_pending':raise JournalError()
        return original_read(db,value)
    monkeypatch.setattr(j,'_record',fail)
    with pytest.raises(JournalError):c.abandon(row.intent.batch_id,plan=plan)
    fresh=DistributionJournal(j.path)
    assert fresh.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==record
    assert fresh.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==original
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


@pytest.mark.parametrize('change',['code','status','manifest_sha256','registry_generation','dispatch_revision','request_id'])
def test_invalid_rejection_evidence_fails_closed_and_rolls_back(tmp_path,change):
    service,j,row,server=rejected(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer);value=issue.evidence
    dispatch=j.update_issue(issue,'commit_dispatching','dispatch')
    value['dispatch_revision']=dispatch.revision
    changes={'code':'SERVICE_UNAVAILABLE','status':503,'manifest_sha256':'f'*64,
        'registry_generation':ID,'dispatch_revision':0,'request_id':'sensitive-invalid'}
    value[change]=changes[change]
    with pytest.raises(JournalError):j.update_issue(dispatch,'commit_rejected','rejected',evidence=value)
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==dispatch


def test_sealed_ui_review_cancellation_and_explicit_worker_retirement(tmp_path,monkeypatch):
    from test_official_ui import ui_controller,prepared
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import officialUI
    c,jobs,server=ui_controller(tmp_path);prepared(c,jobs,tmp_path);request=server.request
    def closed(method,url,**kw):
        if url.endswith('/commit'):return Response(409,{'error':{'code':'EVENT_UNAVAILABLE'},'request_id':ID})
        return request(method,url,**kw)
    server.request=closed;c.generate(confirmed=True);jobs.run();c.poll();batch=c.batch_id
    assert c.check_abandonment(batch);jobs.run();assert c.abandon_plan is None
    c.poll();assert c.abandon_plan.sealed and 'EVENT_UNAVAILABLE' in c.status
    window=object.__new__(officialUI.OfficialIssuanceWindow);window.window=MagicMock()
    window._batch=lambda:batch;window._render=MagicMock();window.controller=c
    prompts=[]
    def cancel(title,text,**kw):prompts.append(text);return False
    monkeypatch.setattr(officialUI.messagebox,'askyesno',cancel);window._abandon()
    assert 'sealed reservation' in prompts[0] and 'manifest' in prompts[0] and 'permanently retired' in prompts[0]
    assert not c.busy and not any(url.endswith('/abandon') for _,url,_ in server.calls)
    monkeypatch.setattr(officialUI.messagebox,'askyesno',lambda *a,**kw:True);window._abandon()
    assert c.busy;jobs.run();c.poll();assert c.stage=='retired'


@pytest.mark.parametrize('change',['session','generation'])
def test_discarded_abandonment_response_never_implies_remote_cancellation(tmp_path,change):
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    from test_registry_client import OTHER
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    plan=c.abandonment_eligibility(row.intent.batch_id);entered,release=Event(),Event();request=server.request
    def delayed(method,url,**kw):
        result=request(method,url,**kw)
        if url.endswith('/abandon'):entered.set();assert release.wait(10)
        return result
    server.request=delayed
    with ThreadPoolExecutor() as pool:
        running=pool.submit(c.abandon,row.intent.batch_id,plan=plan);assert entered.wait(10)
        if change=='session':service.auth.sign_in('issuer@example.test','synthetic')
        else:server.context['registry_generation']=OTHER
        service.client.get_context();release.set()
        with pytest.raises((RecoveryError,RegistryError)):running.result()
    assert server.batches[row.intent.batch_id]['state']=='abandoned'
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='abandon_uncertain'
    assert service.reconcile(row.intent.batch_id).state=='retired'
    assert not (tmp_path/'csv').exists()


def test_old_generic_rejection_cannot_borrow_earlier_definitive_evidence(tmp_path):
    service,j,row,server=rejected(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    dispatched=j.update_issue(issue,'commit_dispatching','dispatch')
    j.update_issue(dispatched,'commit_rejected','rejected')  # Legacy history has no durable error code.
    c=ReservationCoordinator(j,service.auth,service.client)
    with pytest.raises(RecoveryError):c.abandonment_eligibility(row.intent.batch_id)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_sealed_retirement_confers_no_publication_export_or_distribution(tmp_path):
    from officialDistribution import OfficialEligibility,DistributionError
    service,j,row,server=rejected(tmp_path);c=ReservationCoordinator(j,service.auth,service.client)
    c.abandon(row.intent.batch_id,plan=c.abandonment_eligibility(row.intent.batch_id))
    assert service.reconcile(row.intent.batch_id).state=='retired'
    with pytest.raises(ConfirmationError):service.csv.export(row.intent.batch_id,tmp_path/'csv')
    with pytest.raises(ConfirmationError):service.publisher.publish(row.intent.batch_id,tmp_path/'published')
    with pytest.raises(DistributionError):
        with OfficialEligibility(DistributionJournal(j.path),service.auth,service.client).verified(row.intent.batch_id):
            pytest.fail('retired certificate was eligible for distribution')
    assert not (tmp_path/'csv').exists() and not (tmp_path/'published').exists()


def test_mixed_regeneration_abandonment_retires_only_new_claims(tmp_path):
    from test_reservation_recovery import setup
    from test_regeneration_preparation import lookup
    from test_issuance_confirmation import commit_server
    from test_registry_client import TIME
    from issuancePreparation import IssuancePreparer
    from participantData import single_participant
    from officialRenderer import OfficialRenderer
    from officialStaging import ArtifactStaging
    from issuanceConfirmation import IssuanceConfirmation
    from issuanceJournal import IssuanceJournal
    c,j,_,server,auth,client=setup(tmp_path);historical=lookup();historical['snapshot']['email']='p1@example.test'
    reservation_request=server.request
    def existing(method,url,**kw):
        if url.endswith('/certificates/lookup'):
            return ok(deepcopy(historical) if kw['body'].get('email')=='p1@example.test' else {'found':False})
        response=reservation_request(method,url,**kw)
        if method=='POST' and url.endswith('/batches'):
            data=server.batches[kw['body']['batch_id']]
            data['items'][1].update(kind='existing',code_state='issued',issued_at=historical['issued_at'],
                code=historical['code'],certificate_id=historical['certificate_id'],code_id=historical['code_id'],**historical['snapshot'])
            value=server.snapshot(data,False);value.pop('_event');return ok(value)
        return response
    server.request=existing
    p=IssuancePreparer(auth,client);p.select_event(ID)
    prepared=p.prepare([single_participant('New Synthetic','p0@example.test'),single_participant('Original Synthetic','p1@example.test')],output_format='JPG')
    row=c.prepare(p,prepared);row=c.reserve(row.intent.batch_id)
    renderer=OfficialRenderer(j,auth,client,staging=ArtifactStaging(tmp_path/'stage'));renderer.render(row.intent.batch_id)
    commit_server(server);commit_request=server.request
    def closed(method,url,**kw):
        if url.endswith('/commit'):return Response(409,{'error':{'code':'EVENT_UNAVAILABLE'},'request_id':ID})
        return commit_request(method,url,**kw)
    server.request=closed
    service=IssuanceConfirmation(IssuanceJournal(j.path),auth,client,renderer)
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    original=service.journal.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    retired=c.abandon(row.intent.batch_id,plan=c.abandonment_eligibility(row.intent.batch_id))
    new,old=retired.mapping['items']
    assert retired.state=='retired' and new['code_state']=='retired' and old['code_state']=='issued'
    assert old['issued_at']==historical['issued_at'] and old['code']==historical['code']
    assert service.journal.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).document==original.document
