from copy import deepcopy
from pathlib import Path
import sqlite3

import pytest

from officialRenderer import OfficialRenderer
from officialStaging import ArtifactStaging, _native
from officialProfile import OfficialRenderError
from recoveryJournal import RecoveryJournal, JournalError
from issuancePreparation import IssuancePreparer
from participantData import single_participant
from test_reservation_recovery import setup
from test_registry_client import ID, OTHER, TIME


def reserved(tmp_path,*,names=('Synthetic Recipient',),format='Both'):
    coordinator,journal,_,server,auth,client=setup(tmp_path)
    preparer=IssuancePreparer(auth,client);preparer.select_event(ID)
    prepared=preparer.prepare([single_participant(name,f'p{i}@example.test') for i,name in enumerate(names)],output_format=format)
    row=coordinator.prepare(preparer,prepared)
    row=coordinator.reserve(row.intent.batch_id)
    service=OfficialRenderer(journal,auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    return service,row,coordinator,server


def test_durable_both_format_manifest_and_actual_hashes(tmp_path):
    renderer,row,_,server=reserved(tmp_path)
    before=len(server.calls)
    result=renderer.render(row.intent.batch_id)
    assert len(server.calls)==before
    assert set(result.manifest)=={'version','intent_hash','artifacts'}
    assert result.manifest['intent_hash']==row.mapping['intent_hash']
    assert {a['format'] for a in result.manifest['artifacts']}=={'jpg','pdf'}
    assert all(set(a)=={'item_id','certificate_id','code_id','format','sha256','byte_count','filename'} for a in result.manifest['artifacts'])
    from hashlib import sha256
    for artifact in result.artifacts:
        data=Path(_native(artifact['path'])).read_bytes()
        assert artifact['sha256']==sha256(data).hexdigest() and artifact['byte_count']==len(data)
        assert artifact['filename']==row.mapping['items'][0]['code']+'.'+artifact['format']
    assert renderer.manifest(row.intent.batch_id).manifest==result.manifest
    assert renderer.journal.latest_render(row).state=='manifest_ready'


def test_identical_names_distinct_codes_and_existing_snapshot(tmp_path):
    renderer,row,coordinator,server=reserved(tmp_path,names=('Same Name','Same Name'))
    # Simulate an authorized existing origin before it is first observed locally:
    # a separate setup below covers historical values without rewriting pinned data.
    result=renderer.render(row.intent.batch_id)
    assert {a['filename'] for a in result.artifacts}=={'GDG-2026-0000.jpg','GDG-2026-0000.pdf','GDG-2026-0001.jpg','GDG-2026-0001.pdf'}
    assert len({a['certificate_id'] for a in result.artifacts})==2


@pytest.mark.parametrize('failure',['pdf','second_participant'])
def test_partial_failure_restart_and_safe_reuse(tmp_path,monkeypatch,failure):
    import officialRenderer as module
    renderer,row,_,_=reserved(tmp_path,names=('First Name','Second Name'))
    original=module.encode_certificate; count=[0]
    def encode(image,format):
        count[0]+=1
        if (failure=='pdf' and format=='pdf') or (failure=='second_participant' and count[0]==3):
            raise OfficialRenderError('synthetic_failure')
        return original(image,format)
    monkeypatch.setattr(module,'encode_certificate',encode)
    with pytest.raises(OfficialRenderError): renderer.render(row.intent.batch_id)
    run=renderer.journal.latest_render(row)
    assert run.state=='partial_failure' and len(run.artifacts)==(1 if failure=='pdf' else 2)
    before={a['path']:Path(_native(a['path'])).read_bytes() for a in run.artifacts}
    monkeypatch.setattr(module,'encode_certificate',original)
    restarted=OfficialRenderer(RecoveryJournal(renderer.journal.path),renderer.auth,renderer.client,staging=renderer.staging)
    result=restarted.render(row.intent.batch_id)
    assert len(result.artifacts)==4 and result.attempt_id==run.attempt_id
    assert all(Path(_native(path)).read_bytes()==data for path,data in before.items())


@pytest.mark.parametrize('change',['missing','modified','unexpected'])
def test_ready_artifacts_modified_or_missing_fail_closed(tmp_path,change):
    renderer,row,_,_=reserved(tmp_path)
    result=renderer.render(row.intent.batch_id)
    first=Path(_native(result.artifacts[0]['path']))
    if change=='missing': first.unlink()
    elif change=='modified': first.write_bytes(b'changed')
    else: (first.parent/'unexpected.jpg').write_bytes(b'foreign')
    with pytest.raises(OfficialRenderError): renderer.manifest(row.intent.batch_id)
    assert renderer.journal.latest_render(row).state=='verification_failed'
    regenerated=renderer.render(row.intent.batch_id,new_attempt=True)
    assert regenerated.attempt_id!=result.attempt_id
    assert {a['filename'] for a in regenerated.artifacts}=={a['filename'] for a in result.artifacts}


def test_file_write_before_journal_failure_is_not_reused(tmp_path,monkeypatch):
    renderer,row,_,_=reserved(tmp_path)
    original=renderer.journal.update_render
    def fail(record,run,state,**kwargs):
        if kwargs.get('artifacts'): raise JournalError()
        return original(record,run,state,**kwargs)
    monkeypatch.setattr(renderer.journal,'update_render',fail)
    with pytest.raises(JournalError): renderer.render(row.intent.batch_id)
    monkeypatch.setattr(renderer.journal,'update_render',original)
    with pytest.raises(OfficialRenderError): renderer.render(row.intent.batch_id)
    assert renderer.journal.latest_render(row).state=='verification_failed'
    assert renderer.render(row.intent.batch_id,new_attempt=True).manifest['artifacts']


@pytest.mark.parametrize('change',['logout','generation','journal'])
def test_authority_or_revision_changes_interrupt_rendering(tmp_path,monkeypatch,change):
    import officialRenderer as module
    renderer,row,_,server=reserved(tmp_path)
    original=module.encode_certificate
    def alter(image,format):
        data=original(image,format)
        if change=='logout': renderer.auth.clear_session()
        elif change=='generation':
            server.context['registry_generation']=OTHER;renderer.client.get_context()
        else: renderer.journal.transition(row,'blocked','blocked')
        return data
    monkeypatch.setattr(module,'encode_certificate',alter)
    with pytest.raises((OfficialRenderError,JournalError)): renderer.render(row.intent.batch_id)
    current=renderer.journal.get(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert renderer.journal.latest_render(current).state=='interrupted'


def test_completed_or_blocked_batch_never_renders(tmp_path):
    renderer,row,_,_=reserved(tmp_path)
    renderer.journal.transition(row,'blocked','blocked')
    with pytest.raises(OfficialRenderError): renderer.render(row.intent.batch_id)


def test_legacy_profile_is_not_silently_upgraded(tmp_path):
    coordinator,journal,row,_,auth,client=setup(tmp_path)
    row=coordinator.reserve(row.intent.batch_id)
    renderer=OfficialRenderer(journal,auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    with pytest.raises(OfficialRenderError): renderer.render(row.intent.batch_id)
    assert journal.get(row.intent.batch_id,row.intent.project,row.intent.issuer).intent==row.intent


def test_new_and_existing_items_keep_original_snapshot_and_timestamp(tmp_path,monkeypatch):
    import officialRenderer as module
    coordinator,journal,_,server,auth,client=setup(tmp_path)
    p=IssuancePreparer(auth,client);p.select_event(ID)
    prepared=p.prepare([single_participant('New Person','new@example.test'),
        single_participant('Existing Person','existing@example.test')],output_format='Both',display_title='New input')
    row=coordinator.prepare(p,prepared)
    server.failure='timeout_after'
    from registryTransport import RegistryError
    with pytest.raises(RegistryError):coordinator.reserve(row.intent.batch_id)
    server.failure=None
    original=server.batches[row.intent.batch_id]['items'][1]
    original.update(kind='existing',code_state='issued',issued_at=TIME,display_title='Original snapshot',display_date='2025-03-27')
    row=coordinator.reconcile(row.intent.batch_id)
    renderer=OfficialRenderer(journal,auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    observed=[]; compose=module.compose_certificate
    def record(item,assets):
        observed.append(deepcopy(item));return compose(item,assets)
    monkeypatch.setattr(module,'compose_certificate',record)
    result=renderer.render(row.intent.batch_id)
    assert observed[1]['display_title']=='Original snapshot' and observed[1]['display_date']=='2025-03-27'
    assert result.item_metadata[1]['issued_at']==TIME and result.item_metadata[0]['issued_at'] is None
    assert result.item_metadata[1]['certificate_id']==original['certificate_id']
    assert journal.get(row.intent.batch_id,row.intent.project,row.intent.issuer).mapping==row.mapping


def test_running_attempt_resumes_after_process_interruption(tmp_path,monkeypatch):
    import officialRenderer as module
    renderer,row,_,_=reserved(tmp_path)
    original=module.encode_certificate
    def crash(*args,**kwargs):raise KeyboardInterrupt()
    monkeypatch.setattr(module,'encode_certificate',crash)
    with pytest.raises(KeyboardInterrupt):renderer.render(row.intent.batch_id)
    old=renderer.journal.latest_render(row)
    assert old.state=='rendering_started'
    monkeypatch.setattr(module,'encode_certificate',original)
    result=renderer.render(row.intent.batch_id)
    assert result.attempt_id==old.attempt_id and len(result.artifacts)==2


def test_render_boundary_committed_before_staging_directory_creation(tmp_path,monkeypatch):
    renderer,row,_,_=reserved(tmp_path)
    original=renderer.staging.attempt
    from contextlib import contextmanager
    @contextmanager
    def inspect(intent,attempt,**kwargs):
        assert renderer.journal.latest_render(row).state=='rendering_started'
        with original(intent,attempt,**kwargs) as directory:yield directory
    monkeypatch.setattr(renderer.staging,'attempt',inspect)
    assert renderer.render(row.intent.batch_id).manifest['artifacts']


def test_concurrent_renderer_cannot_take_over_live_attempt(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import officialRenderer as module
    renderer,row,_,_=reserved(tmp_path)
    entered,release=Event(),Event();original=module.encode_certificate
    def pause(image,format):
        entered.set();assert release.wait(5);return original(image,format)
    monkeypatch.setattr(module,'encode_certificate',pause)
    other=OfficialRenderer(RecoveryJournal(renderer.journal.path),renderer.auth,renderer.client,staging=renderer.staging)
    with ThreadPoolExecutor() as pool:
        active=pool.submit(renderer.render,row.intent.batch_id)
        assert entered.wait(5)
        try:
            with pytest.raises(OfficialRenderError,match='render_busy'):other.render(row.intent.batch_id,new_attempt=True)
        finally:release.set()
        assert active.result().manifest['artifacts']


def test_unexpected_existing_code_file_is_never_overwritten(tmp_path):
    from uuid import uuid4
    renderer,row,_,_=reserved(tmp_path)
    attempt=str(uuid4())
    renderer.journal.begin_render(row,attempt,renderer.staging.directory(row.intent,attempt))
    with renderer.staging.attempt(row.intent,attempt,create=True) as directory:
        existing=Path(_native(directory/'GDG-2026-0000.jpg'));existing.write_bytes(b'foreign data')
    with pytest.raises(OfficialRenderError):renderer.render(row.intent.batch_id)
    assert existing.read_bytes()==b'foreign data'


def test_manifest_or_partial_association_cannot_be_fabricated(tmp_path):
    from uuid import uuid4
    renderer,row,_,_=reserved(tmp_path)
    attempt=str(uuid4()); run=renderer.journal.begin_render(row,attempt,renderer.staging.directory(row.intent,attempt))
    with pytest.raises(JournalError):renderer.journal.update_render(row,run,'manifest_ready',artifacts=[])
    assert renderer.journal.latest_render(row)==run


def test_fresh_session_can_resume_interrupted_same_issuer_render(tmp_path,monkeypatch):
    import officialRenderer as module
    from registryAuth import AuthService
    from registryClient import RegistryClient
    renderer,row,_,server=reserved(tmp_path)
    original=module.encode_certificate
    def replace(image,format):
        data=original(image,format);renderer.auth.clear_session();return data
    monkeypatch.setattr(module,'encode_certificate',replace)
    with pytest.raises(OfficialRenderError):renderer.render(row.intent.batch_id)
    monkeypatch.setattr(module,'encode_certificate',original)
    auth=AuthService(renderer.auth.config,server,clock=lambda:100);auth.sign_in('issuer@example.test','synthetic')
    client=RegistryClient(auth.config,auth,server);client.get_context()
    fresh=OfficialRenderer(renderer.journal,auth,client,staging=renderer.staging)
    assert fresh.render(row.intent.batch_id).manifest['artifacts']


def test_verified_manifest_keeps_files_pinned_for_later_commit_consumer(tmp_path):
    renderer,row,_,_=reserved(tmp_path)
    renderer.render(row.intent.batch_id)
    with renderer.verified_manifest(row.intent.batch_id) as result:
        with pytest.raises(PermissionError):
            Path(_native(result.artifacts[0]['path'])).write_bytes(b'changed')
    assert renderer.manifest(row.intent.batch_id).manifest==result.manifest


def test_session_change_during_ready_commit_never_exposes_ready_result(tmp_path,monkeypatch):
    renderer,row,_,_=reserved(tmp_path)
    update=renderer.journal.update_render
    def replace_session(record,run,state,**kwargs):
        result=update(record,run,state,**kwargs)
        if state=='manifest_ready':renderer.auth.clear_session()
        return result
    monkeypatch.setattr(renderer.journal,'update_render',replace_session)
    with pytest.raises(OfficialRenderError):renderer.render(row.intent.batch_id)
    assert renderer.journal.latest_render(row).state=='interrupted'
