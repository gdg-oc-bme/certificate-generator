from copy import deepcopy
import pytest
from test_reservation_recovery import setup
from test_issuance_confirmation import setup_confirmation
from test_registry_client import ID,OTHER,ok
from registryTransport import RegistryError,Response
from reservationRecovery import RecoveryError
from recoveryJournal import JournalError
from issuanceWorkflow import IssuanceWorkflow
from distributionJournal import DistributionJournal
from issuancePreparation import IssuancePreparer
from officialStaging import ArtifactStaging
from issuanceEvidence import ConfirmationError


def blocked(tmp_path):
    c,j,row,server,auth,client=setup(tmp_path)
    server.failure='mismatch'
    with pytest.raises(RecoveryError):c.reserve(row.intent.batch_id)
    server.failure=None
    server.batches[row.intent.batch_id]['items'][0]['client_item_id']=OTHER
    return c,j,row,server,auth,client


def test_unsealed_blocked_mapping_can_be_explicitly_abandoned_and_retired(tmp_path):
    c,j,row,server,auth,client=blocked(tmp_path)
    result=c.abandon(row.intent.batch_id)
    assert result.state=='retired' and server.batches[row.intent.batch_id]['state']=='abandoned'
    assert server.batches[row.intent.batch_id]['items'][0]['code_state']=='retired'
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).intent==row.intent
    assert DistributionJournal(j.path).get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='retired'


def test_bad_artifact_shape_does_not_prevent_lifecycle_reconciliation(tmp_path):
    c,j,row,server,auth,client=blocked(tmp_path)
    data=server.batches[row.intent.batch_id];data['items'][0]['render_profile']=None
    try:c.abandon(row.intent.batch_id)
    except (RegistryError,RecoveryError):pass  # POST response may be unusable; GET lifecycle reconciles.
    assert data['state']=='abandoned'
    assert c.reconcile(row.intent.batch_id).state=='retired'


def test_year_rollover_ui_resume_retires_sealed_operation_and_allows_new_issuance(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='rollover'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'oldcsv')
    original=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    server.commit_failure=None
    w=IssuanceWorkflow(DistributionJournal(j.path),service.auth,service.client,staging=service.renderer.staging)
    result=w.resume(row.intent.batch_id)
    assert result.stage=='retired' and not result.confirmation.confirmed
    retired=w.journal.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert retired.state=='retired'
    sealed=w.journal.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert sealed.manifest==original.manifest and sealed.state=='confirmation_blocked'
    assert not (tmp_path/'oldcsv').exists()
    request=server.request
    def new_code(method,url,**kwargs):
        if method=='POST' and url.endswith('/batches'):
            if any(b['state']=='reserved' for b in server.batches.values()):
                return Response(409,{'error':{'code':'ISSUER_BUSY'},'request_id':ID})
            response=request(method,url,**kwargs)
            data=server.batches[kwargs['body']['batch_id']]
            data['items'][0]['code']='GDG-2026-0001'  # Retired suffix 0000 remains unavailable.
            value=server.snapshot(data,False);value.pop('_event');return ok(value)
        return request(method,url,**kwargs)
    server.request=new_code
    p=IssuancePreparer(service.auth,service.client);p.select_event(ID)
    prepared=p.prepare_single('Unrelated Synthetic','new@example.test',output_format='JPG')
    assert w.start(p,prepared,csv_destination=tmp_path/'newcsv').confirmation.confirmed
    assert server.batches[row.intent.batch_id]['items'][0]['code_state']=='retired'
    with pytest.raises(JournalError):w.journal.transition(retired,'blocked','blocked')


def test_terminal_status_with_unusable_mapping_retires_without_success_capability(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='rollover'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    server.batches[row.intent.batch_id]['items'][0]['render_profile']=None
    result=service.reconcile(row.intent.batch_id)
    assert not result.confirmed and result.state=='retired'
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='retired'


def test_sealed_event_unavailable_remains_excluded_from_ordinary_abandonment(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);request=server.request;event_open=[False]
    def closed(method,url,**kwargs):
        if url.endswith('/commit') and not event_open[0]:return Response(409,{'error':{'code':'EVENT_UNAVAILABLE'},'request_id':ID})
        return request(method,url,**kwargs)
    server.request=closed
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    op=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    from reservationRecovery import ReservationCoordinator
    with pytest.raises((JournalError,RecoveryError)):ReservationCoordinator(j,service.auth,service.client).abandon(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==op
    assert server.batches[row.intent.batch_id]['state']=='reserved'
    event_open[0]=True  # Separate administrator action, simulated only.
    assert service.replay(row.intent.batch_id).confirmed


@pytest.mark.parametrize('restriction',['issuer','project','generation','maintenance','recovery','completed','event','hash'])
def test_abandonment_identity_context_and_lifecycle_restrictions(tmp_path,restriction):
    from registryAuth import AuthService
    from registryConfig import RegistryConfig
    from registryClient import RegistryClient
    from test_registry_auth import tokens,CONFIG
    from reservationRecovery import ReservationCoordinator
    c,j,row,server,auth,client=setup(tmp_path);c.reserve(row.intent.batch_id)
    request=server.request
    if restriction=='issuer':
        def other(method,url,**kw):
            if '/auth/v1/token' in url:return Response(200,tokens(user=OTHER))
            return request(method,url,**kw)
        server.request=other;auth.sign_in('other@example.test','synthetic')
        server.context.update(user_id=OTHER,role='registry_admin');client.get_context()
    elif restriction=='project':
        config=RegistryConfig('https://other.example.test','sb_publishable_synthetic')
        auth=AuthService(config,server,clock=lambda:100);auth.sign_in('a@example.test','synthetic')
        client=RegistryClient(config,auth,server);client.get_context();c=ReservationCoordinator(j,auth,client)
    elif restriction=='generation':server.context['registry_generation']=OTHER;client.get_context()
    elif restriction=='completed':server.batches[row.intent.batch_id]['state']='completed'
    elif restriction=='event':server.event_override=OTHER
    elif restriction=='hash':server.batches[row.intent.batch_id]['intent_hash']='f'*64
    else:
        def unavailable(method,url,**kw):
            if '/batches' in url:return Response(503,{'error':{'code':'REGISTRY_MAINTENANCE' if restriction=='maintenance' else 'RECOVERY_REQUIRED'},'request_id':ID})
            return request(method,url,**kw)
        server.request=unavailable
    before=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    with pytest.raises((RecoveryError,RegistryError,JournalError)):c.abandon(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==before
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


@pytest.mark.parametrize('outcome',['lost_response','before_dispatch'])
def test_abandonment_timeout_is_not_cancellation_and_restart_reconciles(tmp_path,outcome):
    from recoveryJournal import RecoveryJournal
    from reservationRecovery import ReservationCoordinator
    c,j,row,server,auth,client=setup(tmp_path);c.reserve(row.intent.batch_id)
    if outcome=='lost_response':server.failure='abandon_timeout'
    else:
        request=server.request
        def timeout(method,url,**kw):
            if url.endswith('/abandon'):raise RegistryError('timeout')
            return request(method,url,**kw)
        server.request=timeout
    with pytest.raises(RegistryError):c.abandon(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='abandon_uncertain'
    restarted=ReservationCoordinator(RecoveryJournal(j.path),auth,client)
    if outcome=='lost_response':assert restarted.reconcile(row.intent.batch_id).state=='retired'
    else:
        for _ in range(2):
            with pytest.raises(RecoveryError):restarted.reconcile(row.intent.batch_id)
        assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='abandon_uncertain'
    assert len(server.batches)==1


def test_abandonment_plan_is_bound_to_session_and_journal_revision(tmp_path):
    c,j,row,server,auth,client=setup(tmp_path);c.reserve(row.intent.batch_id)
    plan=c.abandonment_eligibility(row.intent.batch_id)
    auth.sign_in('issuer@example.test','synthetic');client.get_context()
    with pytest.raises(RecoveryError):c.abandon(row.intent.batch_id,plan=plan)
    plan=c.abandonment_eligibility(row.intent.batch_id)
    current=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    j.transition(current,'blocked','blocked')
    with pytest.raises(RecoveryError):c.abandon(row.intent.batch_id,plan=plan)
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def uncertain_reservation(tmp_path):
    c,j,row,server,auth,client=setup(tmp_path)
    server.failure='timeout_after'
    with pytest.raises(RegistryError) as lost:c.reserve(row.intent.batch_id)
    assert lost.value.ambiguous
    server.failure=None
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='reserve_uncertain'
    return c,j,row,server,client


def test_response_lost_abandonment_review_persists_original_before_dispatch(tmp_path):
    c,j,row,server,_=uncertain_reservation(tmp_path)
    batch=row.intent.batch_id
    original=deepcopy(server.batches[batch]['items'][0])
    call_count=len(server.calls)
    plan=c.abandonment_eligibility(batch)
    persisted=j.get(batch,row.intent.project,row.intent.issuer)
    assert persisted.state=='reserved' and persisted.revision==plan.revision
    assert all(method=='GET' for method,_,_ in server.calls[call_count:])
    assert not j.is_sealed(persisted)
    assert c.abandon(batch,plan=plan).state=='retired'
    assert len(server.batches)==1 and server.batches[batch]['items'][0]['code_id']==original['code_id']
    assert server.batches[batch]['items'][0]['code_state']=='retired'
    mutations=[(url,kwargs['body']) for method,url,kwargs in server.calls if method=='POST' and '/batches' in url]
    assert [url.rsplit('/',1)[1] for url,_ in mutations]==['batches','abandon']
    assert mutations[-1][1]=={}


@pytest.mark.parametrize('fault',['wrong_generation','generation_race','terminal','inaccessible','wrong_event','wrong_item',
                                  'persist','revision_race'])
def test_uncertain_abandonment_review_fails_closed(tmp_path,monkeypatch,fault):
    c,j,row,server,client=uncertain_reservation(tmp_path)
    batch=row.intent.batch_id
    original=server.request
    def request(method,url,**kwargs):
        if fault=='inaccessible' and url.endswith('/'+batch):
            return Response(403,{'error':{'code':'FORBIDDEN'},'request_id':ID})
        return original(method,url,**kwargs)
    server.request=request
    if fault=='wrong_generation':
        server.context['registry_generation']=OTHER;client.get_context()
    elif fault=='generation_race':
        get_status=client.get_batch_status
        def revalidate(bid):
            status=get_status(bid)
            server.context['registry_generation']=OTHER
            client.get_context()
            return status
        monkeypatch.setattr(client,'get_batch_status',revalidate)
    elif fault=='terminal':
        server.batches[batch]['state']='abandoned'
        server.batches[batch]['items'][0]['code_state']='retired'
    elif fault=='wrong_event':server.event_override=OTHER
    elif fault=='wrong_item':server.batches[batch]['items'][0]['client_item_id']=OTHER
    elif fault in ('persist','revision_race'):
        transition=j.transition
        def concurrent(record,*args,**kwargs):
            if fault=='persist':raise JournalError('persistence_failure')
            transition(record,'blocked','blocked')
            return transition(record,*args,**kwargs)
        monkeypatch.setattr(j,'transition',concurrent)
    with pytest.raises((RecoveryError,JournalError,RegistryError)):c.abandonment_eligibility(batch)
    assert not any(url.endswith(('/abandon','/commit')) for _,url,_ in server.calls)
    assert j.get(batch,row.intent.project,row.intent.issuer).state in ('reserve_uncertain','blocked')


def test_abandonment_cannot_race_render_commit_or_another_instance(tmp_path):
    from officialStaging import batch_lock
    c,j,row,server,auth,client=setup(tmp_path);c.reserve(row.intent.batch_id)
    with batch_lock(j,row.intent.batch_id):
        with pytest.raises(RecoveryError,match='operation_busy'):c.abandon(row.intent.batch_id)
        with pytest.raises(RecoveryError,match='operation_busy'):c.reserve(row.intent.batch_id)
    assert c.abandon(row.intent.batch_id).state=='retired'
    count=len(server.calls)
    assert c.abandon(row.intent.batch_id).state=='retired' and len(server.calls)==count


@pytest.mark.parametrize('conflict',['owner','event','hash','generation','unavailable','reserved','completed'])
def test_terminal_reconciliation_needs_fresh_consistent_authoritative_evidence(tmp_path,conflict):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='rollover'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    data=server.batches[row.intent.batch_id];request=server.request
    if conflict=='event':server.event_override=OTHER
    elif conflict=='hash':data['intent_hash']='f'*64
    elif conflict=='generation':data['registry_generation']=OTHER
    elif conflict in ('reserved','completed'):data['state']=conflict
    else:
        def invalid(method,url,**kw):
            if '/batches' in url and conflict=='unavailable':raise RegistryError('timeout')
            value=request(method,url,**kw)
            if '/batches?' in url:
                value.data['data']['batches'][0]['issuer_id']=OTHER
            return value
        server.request=invalid
    try:service.reconcile(row.intent.batch_id)
    except (RecoveryError,RegistryError,JournalError,ConfirmationError,ValueError):pass
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state!='retired'
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state!='confirmed'
    assert not (tmp_path/'csv').exists()


def test_terminal_historical_generation_is_readable_but_never_successful(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='rollover'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    server.context['registry_generation']=OTHER;service.client.get_context()
    assert service.reconcile(row.intent.batch_id).state=='retired'
    fresh=DistributionJournal(j.path)
    assert fresh.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='retired'
    assert fresh.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).manifest


def test_abandonment_frees_original_issuer_for_new_unrelated_issuance(tmp_path):
    from test_issuance_confirmation import commit_server
    from reservationRecovery import ReservationCoordinator
    c,j,row,server,auth,client=blocked(tmp_path)
    assert c.abandon(row.intent.batch_id).state=='retired';commit_server(server)
    request=server.request
    def next_claim(method,url,**kwargs):
        response=request(method,url,**kwargs)
        if method=='POST' and url.endswith('/batches'):
            data=server.batches[kwargs['body']['batch_id']]
            data['items'][0]['code']='GDG-2026-0001'
            value=server.snapshot(data,False);value.pop('_event');return ok(value)
        return response
    server.request=next_claim
    p=IssuancePreparer(auth,client);p.select_event(ID)
    value=p.prepare_single('Unrelated Synthetic','next@example.test',output_format='JPG')
    w=IssuanceWorkflow(DistributionJournal(j.path),auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    result=w.start(p,value,csv_destination=tmp_path/'csv')
    assert result.confirmation.confirmed and result.batch_id!=row.intent.batch_id
    assert server.batches[row.intent.batch_id]['state']=='abandoned'
    assert server.batches[row.intent.batch_id]['items'][0]['code_state']=='retired'
    assert server.batches[result.batch_id]['items'][0]['code']=='GDG-2026-0001'


@pytest.mark.parametrize('code,status', [('REGISTRY_MAINTENANCE',503), ('INVALID_REQUEST',400)])
def test_rejected_abandonment_resume_cannot_render_or_seal(tmp_path,monkeypatch,code,status):
    from reservationRecovery import ReservationCoordinator
    from uuid import uuid4

    service,journal,original,server=setup_confirmation(tmp_path)
    intent=original.intent
    batch=intent.batch_id
    rendered=service.renderer.manifest(batch)
    before=journal.get(batch,intent.project,intent.issuer)
    run=journal.latest_render(before)
    coordinator=ReservationCoordinator(journal,service.auth,service.client)
    request=server.request

    def reject(method,url,**kwargs):
        if method=='POST' and url.endswith('/abandon'):
            server.calls.append((method,url,kwargs))
            return Response(status,{'error':{'code':code},'request_id':ID})
        return request(method,url,**kwargs)

    server.request=reject
    with pytest.raises(RegistryError) as rejected:
        coordinator.abandon(batch)
    assert not rejected.value.side_effect_possible
    if service.client.context is None:
        service.client.get_context()
    workflow=IssuanceWorkflow(DistributionJournal(journal.path),service.auth,service.client,staging=service.renderer.staging)
    with monkeypatch.context() as patch:
        patch.setattr(workflow.renderer,'render',lambda *args,**kwargs: pytest.fail('render called on resume'))
        assert workflow.resume(batch).stage=='abandonment_unresolved'
        assert workflow.resume(batch,csv_destination=tmp_path/'csv').stage=='abandonment_unresolved'
    current=journal.get(batch,intent.project,intent.issuer)
    assert current.state=='reserved' and current.revision>before.revision
    assert journal.latest_render(current)==run
    assert journal.get_issue(batch,intent.project,intent.issuer) is None
    assert ['abandon_pending','blocked','reserved']==[e['to_state'] for e in journal.history(batch,intent.project,intent.issuer)[-3:]]
    attempt=str(uuid4())
    with pytest.raises(JournalError,match='abandonment_requires_reconciliation'):
        journal.begin_render(current,attempt,service.renderer.staging.directory(intent,attempt))
    plan={'csv_destination':str(tmp_path/'csv'),'publication_destination':None}
    with pytest.raises(JournalError,match='concurrent_change'):
        journal.seal(before,run,rendered.manifest,rendered.artifacts,plan)
    with pytest.raises(JournalError,match='abandonment_requires_reconciliation'):
        journal.seal(current,run,rendered.manifest,rendered.artifacts,plan)
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)

    server.request=request
    plan=coordinator.abandonment_eligibility(batch)
    assert not plan.sealed and plan.batch_id==batch
    assert coordinator.abandon(batch,plan=plan).state=='retired'
    assert server.batches[batch]['items'][0]['code_state']=='retired'
    assert workflow.resume(batch).stage=='retired'
    assert journal.get_issue(batch,intent.project,intent.issuer) is None

    def next_claim(method,url,**kwargs):
        response=request(method,url,**kwargs)
        if method=='POST' and url.endswith('/batches'):
            data=server.batches[kwargs['body']['batch_id']]
            data['items'][0]['code']='GDG-2026-0001'
            value=server.snapshot(data,False);value.pop('_event');return ok(value)
        return response

    server.request=next_claim
    prepare=IssuancePreparer(service.auth,service.client)
    prepare.select_event(intent.request['event_id'])
    prepared=prepare.prepare_single('Unrelated Synthetic','next@example.test',output_format='JPG')
    result=workflow.start(prepare,prepared,csv_destination=tmp_path/'nextcsv')
    assert result.confirmation.confirmed and result.batch_id!=batch


@pytest.mark.parametrize('boundary',['coordinator_fence','client_lease'])
def test_expiry_after_abandonment_recorded_before_client_dispatch(tmp_path,monkeypatch,boundary):
    from test_official_pipeline import reserved
    renderer,row,coordinator,server=reserved(tmp_path)
    batch=row.intent.batch_id
    journal=coordinator.journal
    original=journal.transition
    client_abandon=coordinator.client.abandon_batch

    def expire(record,state,*args,**kwargs):
        result=original(record,state,*args,**kwargs)
        if state=='abandon_pending':
            patch.setattr(coordinator.auth,'_clock',lambda:100000)
        return result

    def expire_at_client(batch_id):
        patch.setattr(coordinator.auth,'_clock',lambda:100000)
        return client_abandon(batch_id)

    with monkeypatch.context() as patch:
        if boundary=='coordinator_fence':patch.setattr(journal,'transition',expire)
        else:patch.setattr(coordinator.client,'abandon_batch',expire_at_client)
        with pytest.raises(RegistryError,match='expired_session') as expired:
            coordinator.abandon(batch)
    assert expired.value.abandonment_not_dispatched
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)
    coordinator.auth.sign_in('issuer@example.test','synthetic-password')
    coordinator.client.get_context()
    workflow=IssuanceWorkflow(DistributionJournal(journal.path),coordinator.auth,coordinator.client,staging=renderer.staging)
    assert workflow.resume(batch,csv_destination=tmp_path/'csv').stage=='abandonment_unresolved'
    current=journal.get(batch,row.intent.project,row.intent.issuer)
    assert journal.latest_render(current) is None
    assert workflow.journal.get_issue(batch,row.intent.project,row.intent.issuer) is None
    assert coordinator.abandon(batch,plan=coordinator.abandonment_eligibility(batch)).state=='retired'


def test_rejected_retry_does_not_clear_earlier_ambiguous_abandonment(tmp_path):
    from test_official_pipeline import reserved

    renderer,row,coordinator,server=reserved(tmp_path)
    batch=row.intent.batch_id
    request=server.request

    def timeout(method,url,**kwargs):
        if method=='POST' and url.endswith('/abandon'):raise RegistryError('timeout')
        return request(method,url,**kwargs)

    server.request=timeout
    with pytest.raises(RegistryError) as lost:
        coordinator.abandon(batch)
    assert lost.value.ambiguous

    def reject(method,url,**kwargs):
        if method=='POST' and url.endswith('/abandon'):
            return Response(400,{'error':{'code':'INVALID_REQUEST'},'request_id':ID})
        return request(method,url,**kwargs)

    server.request=reject
    with pytest.raises(RegistryError) as rejected:
        coordinator.abandon(batch,plan=coordinator.abandonment_eligibility(batch))
    assert not rejected.value.ambiguous and not rejected.value.abandonment_rejected
    workflow=IssuanceWorkflow(DistributionJournal(coordinator.journal.path),coordinator.auth,coordinator.client,staging=renderer.staging)
    assert workflow.resume(batch,csv_destination=tmp_path/'csv').stage=='abandonment_uncertain'
    assert workflow.journal.get(batch,row.intent.project,row.intent.issuer).state=='abandon_uncertain'
    assert workflow.journal.get_issue(batch,row.intent.project,row.intent.issuer) is None


@pytest.mark.parametrize('failure',['timeout_before','timeout_after'])
def test_uncertain_commit_is_never_ordinary_abandonment_candidate(tmp_path,failure):
    from reservationRecovery import ReservationCoordinator
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure=failure
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    previous=j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    c=ReservationCoordinator(j,service.auth,service.client)
    with pytest.raises(RecoveryError,match='sealed_commit_requires_recovery'):c.abandonment_eligibility(row.intent.batch_id)
    with pytest.raises(RecoveryError):c.abandon(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==previous
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


@pytest.mark.parametrize('boundary',['dispatch','retirement'])
def test_abandonment_persistence_failure_preserves_original_recoverable_operation(tmp_path,monkeypatch,boundary):
    from recoveryJournal import RecoveryJournal
    from reservationRecovery import ReservationCoordinator
    c,j,row,server,auth,client=setup(tmp_path);c.reserve(row.intent.batch_id);transition=j.transition
    def fail(record,state,*args,**kw):
        if state==('abandon_pending' if boundary=='dispatch' else 'retired'):raise JournalError()
        return transition(record,state,*args,**kw)
    monkeypatch.setattr(j,'transition',fail)
    with pytest.raises(JournalError):c.abandon(row.intent.batch_id)
    restarted=ReservationCoordinator(RecoveryJournal(j.path),auth,client)
    if boundary=='dispatch':
        assert not any(url.endswith('/abandon') for _,url,_ in server.calls)
        assert server.batches[row.intent.batch_id]['state']=='reserved'
    else:
        assert server.batches[row.intent.batch_id]['state']=='abandoned'
        assert restarted.reconcile(row.intent.batch_id).state=='retired'


def test_retirement_cannot_export_publish_or_distribute(tmp_path):
    from officialDistribution import OfficialEligibility,DistributionError
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='rollover'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert service.reconcile(row.intent.batch_id).state=='retired'
    with pytest.raises(ConfirmationError):service.csv.export(row.intent.batch_id,tmp_path/'csv')
    with pytest.raises(ConfirmationError):service.publisher.publish(row.intent.batch_id,tmp_path/'published')
    gate=OfficialEligibility(DistributionJournal(j.path),service.auth,service.client)
    with pytest.raises(DistributionError):
        with gate.verified(row.intent.batch_id):pytest.fail('retired operation was distributed')
    assert not (tmp_path/'csv').exists() and not (tmp_path/'published').exists()
