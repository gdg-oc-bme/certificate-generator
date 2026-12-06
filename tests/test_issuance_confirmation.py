from copy import deepcopy
from pathlib import Path
import csv

import pytest

from issuanceConfirmation import IssuanceConfirmation
from issuanceJournal import IssuanceJournal
from issuanceEvidence import ConfirmationError,commit_fingerprint
from registryTransport import RegistryError,Response
from recoveryJournal import JournalError
from officialStaging import _native
from test_official_pipeline import reserved
from test_registry_client import ok,ID,TIME,OTHER


def commit_server(server):
    old_request,old_snapshot=server.request,server.snapshot
    server.commit_failure=None;server.manifests={}
    def snapshot(data,extended=True):
        value=old_snapshot(data,extended)
        if extended and value['state']=='completed' and value['batch_id'] in server.manifests:
            value['commit_hash']=commit_fingerprint(server.manifests[value['batch_id']],value)
        return value
    server.snapshot=snapshot
    def request(method,url,**kwargs):
        if method=='POST' and url.endswith('/commit'):
            server.calls.append((method,url,deepcopy(kwargs)))
            code=server.commit_failure
            if code=='timeout_before':raise RegistryError('timeout')
            if code in ('COMMIT_CONFLICT','REGISTRY_MAINTENANCE','RECOVERY_REQUIRED','GENERATION_CHANGED'):
                return Response(409 if code in ('COMMIT_CONFLICT','GENERATION_CHANGED') else 503,{'error':{'code':code},'request_id':ID})
            batch_id=url.split('/')[-2];data=server.batches[batch_id]
            if code=='rollover':
                data['state']='expired'
                for item in data['items']:
                    if item['kind']=='new':item['code_state']='retired'
                return Response(409,{'error':{'code':'BATCH_EXPIRED_OR_YEAR_CHANGED'},'request_id':ID})
            data['state']='completed'
            for item in data['items']:
                if item['kind']=='new':item.update(code_state='issued',issued_at=TIME)
            server.manifests[batch_id]=deepcopy(kwargs['body'])
            if code=='timeout_after':raise RegistryError('timeout')
            if code=='SERVICE_UNAVAILABLE':return Response(503,{'error':{'code':code},'request_id':ID})
            if code=='malformed':return ok({'state':'completed'})
            result=server.snapshot(data);result.pop('_event')
            if code=='bad_hash':result['commit_hash']='0'*64
            return ok(result)
        return old_request(method,url,**kwargs)
    server.request=request
    return server


def setup_confirmation(tmp_path):
    renderer,row,c,server=reserved(tmp_path,format='Both')
    renderer.render(row.intent.batch_id)
    server=commit_server(server)
    ledger=IssuanceJournal(renderer.journal.path)
    service=IssuanceConfirmation(ledger,renderer.auth,renderer.client,renderer)
    return service,ledger,row,server


def test_confirm_exact_manifest_persisted_before_network_and_pinned_files(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    original=server.request
    def observe(method,url,**kwargs):
        if url.endswith('/commit'):
            issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
            assert issue.state=='commit_dispatching' and issue.manifest==kwargs['body']
            with pytest.raises(PermissionError):Path(_native(issue.files[0]['path'])).write_bytes(b'changed')
        return original(method,url,**kwargs)
    server.request=observe
    result=service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv',publication_destination=tmp_path/'published')
    assert result.confirmed and result.export.state=='complete' and result.publication.state=='complete'
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'
    with Path(result.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert len(rows)==1 and rows[0]['issued_at']==TIME
    again=service.confirm(row.intent.batch_id)
    assert again.confirmed and sum(url.endswith('/commit') for _,url,_ in server.calls)==1


@pytest.mark.parametrize('failure,state',[('timeout_before','commit_uncertain'),('timeout_after','commit_uncertain'),
    ('SERVICE_UNAVAILABLE','commit_uncertain'),('malformed','commit_uncertain'),('bad_hash','confirmation_blocked'),
    ('COMMIT_CONFLICT','commit_rejected'),('REGISTRY_MAINTENANCE','confirmation_blocked'),
    ('RECOVERY_REQUIRED','confirmation_blocked'),('GENERATION_CHANGED','confirmation_blocked'),('rollover','confirmation_blocked')])
def test_commit_outcomes_are_distinct_and_not_automatically_retried(tmp_path,failure,state):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure=failure
    with pytest.raises((RegistryError,ConfirmationError)):
        service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state==state
    assert not list((tmp_path/'csv').glob('*.csv'))
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_lost_response_restart_reconciles_without_artifacts(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_after'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    Path(_native(issue.files[0]['path'])).unlink()
    server.commit_failure=None
    restarted=IssuanceConfirmation(IssuanceJournal(j.path),service.auth,service.client,service.renderer)
    result=restarted.reconcile(row.intent.batch_id)
    assert result.confirmed and result.export.state=='complete'
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_explicit_reserved_replay_uses_identical_manifest(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_before'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert service.reconcile(row.intent.batch_id).confirmed is False
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    with pytest.raises(ConfirmationError):service.confirm(row.intent.batch_id)
    server.commit_failure=None
    assert service.replay(row.intent.batch_id).confirmed
    posts=[body['body'] for _,url,body in server.calls if url.endswith('/commit')]
    assert len(posts)==2 and posts[0]==posts[1]==issue.manifest


def test_remote_commit_then_confirmation_persistence_failure(tmp_path,monkeypatch):
    service,j,row,server=setup_confirmation(tmp_path)
    original=j.update_issue
    def fail(record,state,*args,**kwargs):
        if state=='confirmed':raise JournalError()
        return original(record,state,*args,**kwargs)
    monkeypatch.setattr(j,'update_issue',fail)
    with pytest.raises(JournalError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='commit_dispatching'
    monkeypatch.setattr(j,'update_issue',original)
    assert service.reconcile(row.intent.batch_id).confirmed
    assert len(server.manifests)==1


def test_publication_failure_does_not_block_authoritative_export(tmp_path,monkeypatch):
    service,j,row,server=setup_confirmation(tmp_path)
    def fail(*args,**kwargs):raise OSError('PRIVATE ERROR')
    monkeypatch.setattr(service.publisher,'publish',fail)
    result=service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv',publication_destination=tmp_path/'pub')
    assert result.confirmed and result.publication.state=='failed' and result.export.state=='complete'
    assert 'PRIVATE' not in repr(result)


def test_export_failure_keeps_confirmation_and_retries_without_commit(tmp_path,monkeypatch):
    import issuanceFiles
    service,j,row,server=setup_confirmation(tmp_path)
    write=issuanceFiles.atomic_write
    def fail(*args,**kwargs):raise OSError('synthetic interruption')
    monkeypatch.setattr(issuanceFiles,'atomic_write',fail)
    result=service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert result.confirmed and result.export.state=='failed'
    monkeypatch.setattr(issuanceFiles,'atomic_write',write)
    assert service.reconcile(row.intent.batch_id).export.state=='complete'
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_confirmed_fact_cannot_be_reversed_by_conflicting_status(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    server.batches[row.intent.batch_id]['state']='reserved'
    for item in server.batches[row.intent.batch_id]['items']:
        item.update(code_state='reserved',issued_at=None)
    with pytest.raises(ConfirmationError):service.reconcile(row.intent.batch_id)
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'


@pytest.mark.parametrize('change',['session','generation','expired'])
def test_changed_authority_during_dispatch_is_unresolved_not_cancelled(tmp_path,change):
    service,j,row,server=setup_confirmation(tmp_path);request=server.request
    def replace(method,url,**kwargs):
        response=request(method,url,**kwargs)
        if url.endswith('/commit'):
            if change=='session':service.auth.clear_session()
            elif change=='expired':service.auth._clock=lambda:100000
            else:
                server.context['registry_generation']=OTHER;service.client.get_context()
        return response
    server.request=replace
    with pytest.raises((RegistryError,ConfirmationError)):
        service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert issue.state in ('commit_uncertain','confirmation_blocked')
    assert server.batches[row.intent.batch_id]['state']=='completed'
    assert not (tmp_path/'csv').exists()


def test_multiple_connections_cannot_dispatch_concurrent_commits(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from officialProfile import OfficialRenderError
    service,j,row,server=setup_confirmation(tmp_path)
    entered,release=Event(),Event();request=server.request
    def pause(method,url,**kwargs):
        if url.endswith('/commit'):entered.set();assert release.wait(10)
        return request(method,url,**kwargs)
    server.request=pause
    other=IssuanceConfirmation(IssuanceJournal(j.path),service.auth,service.client,service.renderer)
    with ThreadPoolExecutor() as pool:
        active=pool.submit(service.confirm,row.intent.batch_id,csv_destination=tmp_path/'csv')
        assert entered.wait(10)
        try:
            with pytest.raises((ConfirmationError,OfficialRenderError,JournalError)):
                other.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
        finally:release.set()
        assert active.result().confirmed
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_artifact_change_before_dispatch_never_commits(tmp_path):
    from officialProfile import OfficialRenderError
    service,j,row,server=setup_confirmation(tmp_path)
    run=service.renderer.journal.latest_render(row)
    Path(_native(run.artifacts[0]['path'])).write_bytes(b'changed')
    with pytest.raises(OfficialRenderError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer) is None


@pytest.mark.parametrize('crash',['commit_intent','commit_dispatching'])
def test_crash_boundaries_reconcile_without_automatic_mutation(tmp_path,crash):
    service,j,row,server=setup_confirmation(tmp_path)
    with service.renderer.verified_manifest(row.intent.batch_id) as rendered:
        issue=j.seal(row,service.renderer.journal.latest_render(row),rendered.manifest,rendered.artifacts,
            {'csv_destination':str(tmp_path/'csv'),'publication_destination':None})
    if crash=='commit_dispatching':j.update_issue(issue,crash,'dispatch')
    assert not service.reconcile(row.intent.batch_id).confirmed
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
    assert service.replay(row.intent.batch_id).confirmed


def test_stale_worker_cannot_overwrite_a_newer_reconciliation(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);request=server.request
    def supersede(method,url,**kwargs):
        response=request(method,url,**kwargs)
        if url.endswith('/commit'):
            issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
            j.update_issue(issue,'confirmation_blocked','observed')
        return response
    server.request=supersede
    with pytest.raises(JournalError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmation_blocked'
    assert service.reconcile(row.intent.batch_id).confirmed


def test_completed_status_with_conflicting_evidence_blocks_delivery(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    result=service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    snapshot=server.snapshot
    def conflict(data,extended=True):
        status=snapshot(data,extended)
        if extended and status['state']=='completed':status['commit_hash']='f'*64
        return status
    server.snapshot=conflict
    with pytest.raises(ConfirmationError):service.reconcile(row.intent.batch_id,csv_destination=tmp_path/'other')
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'
    assert not (tmp_path/'other').exists()


def test_same_issuer_fresh_login_recovers_original_batch(tmp_path):
    from registryAuth import AuthService
    from registryClient import RegistryClient
    from officialRenderer import OfficialRenderer
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_after'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    auth=AuthService(service.auth.config,server,clock=lambda:100)
    auth.sign_in('issuer@example.test','synthetic')
    client=RegistryClient(auth.config,auth,server);client.get_context()
    renderer=OfficialRenderer(j,auth,client,staging=service.renderer.staging)
    fresh=IssuanceConfirmation(j,auth,client,renderer)
    assert fresh.reconcile(row.intent.batch_id).confirmed
    assert len(server.manifests)==1


@pytest.mark.parametrize('identity',['issuer','project'])
def test_original_local_operations_are_project_and_issuer_scoped(tmp_path,identity):
    from registryAuth import AuthService
    from registryClient import RegistryClient
    from registryConfig import RegistryConfig
    from officialRenderer import OfficialRenderer
    from test_registry_auth import tokens
    service,j,row,server=setup_confirmation(tmp_path)
    config=service.auth.config
    if identity=='project':config=RegistryConfig('https://other.example.test','sb_publishable_synthetic')
    request=server.request
    def changed(method,url,**kwargs):
        if identity=='issuer' and '/auth/v1/token' in url:return Response(200,tokens(user=OTHER))
        return request(method,url,**kwargs)
    server.request=changed
    if identity=='issuer':server.context.update(user_id=OTHER,role='registry_admin')
    auth=AuthService(config,server,clock=lambda:100);auth.sign_in('other@example.test','synthetic')
    client=RegistryClient(config,auth,server);client.get_context()
    renderer=OfficialRenderer(j,auth,client,staging=service.renderer.staging)
    different=IssuanceConfirmation(j,auth,client,renderer)
    with pytest.raises(JournalError):different.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
    assert j.issues(config.project_url,auth.lease().user_id)==()


def test_historical_generation_blocks_explicit_reserved_replay(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_before'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    server.context['registry_generation']=OTHER;service.client.get_context()
    with pytest.raises(ConfirmationError):service.replay(row.intent.batch_id)
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


@pytest.mark.parametrize('missing',['missing','retired'])
def test_missing_or_retired_status_retains_unresolved_commit(tmp_path,missing):
    service,j,row,server=setup_confirmation(tmp_path);server.commit_failure='timeout_before'
    with pytest.raises(RegistryError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    if missing=='missing':server.batches.pop(row.intent.batch_id)
    else:
        data=server.batches[row.intent.batch_id];data['state']='expired'
        for item in data['items']:item['code_state']='retired'
    if missing=='missing':
        with pytest.raises(RegistryError):service.reconcile(row.intent.batch_id)
    else:assert not service.reconcile(row.intent.batch_id).confirmed
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmation_blocked'
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_sealing_persistence_failure_prevents_network_dispatch(tmp_path,monkeypatch):
    service,j,row,server=setup_confirmation(tmp_path)
    def fail(*args,**kwargs):raise JournalError()
    monkeypatch.setattr(j,'seal',fail)
    with pytest.raises(JournalError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)


def test_confirmation_persisted_but_reservation_ack_failure_can_be_repaired(tmp_path,monkeypatch):
    service,j,row,server=setup_confirmation(tmp_path);transition=j.transition
    def fail(record,state,*args,**kwargs):
        if state=='completed_observed':raise JournalError()
        return transition(record,state,*args,**kwargs)
    monkeypatch.setattr(j,'transition',fail)
    with pytest.raises(JournalError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'
    monkeypatch.setattr(j,'transition',transition)
    assert service.reconcile(row.intent.batch_id).confirmed
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='completed_observed'
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_reservation_revision_change_before_dispatch_blocks_stale_worker(tmp_path,monkeypatch):
    service,j,row,server=setup_confirmation(tmp_path);seal=j.seal
    def changed(*args,**kwargs):
        issue=seal(*args,**kwargs)
        j.transition(row,'blocked','blocked')
        return issue
    monkeypatch.setattr(j,'seal',changed)
    with pytest.raises(JournalError):service.confirm(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
