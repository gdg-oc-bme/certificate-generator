from copy import deepcopy
from pathlib import Path
import csv

import pytest

from issuanceWorkflow import IssuanceWorkflow,WorkflowError
from issuanceJournal import IssuanceJournal
from issuancePreparation import IssuancePreparer
from officialStaging import ArtifactStaging
from officialProfile import OfficialRenderError
from participantData import single_participant
from test_reservation_recovery import setup
from test_issuance_confirmation import commit_server
from test_registry_client import ID,TIME


def workflow(tmp_path,names=('Synthetic Recipient',),format='Both'):
    _,j,_,server,auth,client=setup(tmp_path);commit_server(server)
    p=IssuancePreparer(auth,client);p.select_event(ID)
    prepared=p.prepare([single_participant(n,f'recipient{i}@example.com') for i,n in enumerate(names)],output_format=format)
    service=IssuanceWorkflow(j,auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    return service,p,prepared,server


@pytest.mark.parametrize('format,names',[('JPG',('Latin Name',)),('PDF',('محمد Synthetic',)),
    ('Both',('Same Name','Same Name'))])
def test_service_end_to_end_actual_artifacts_and_authoritative_csv(tmp_path,format,names):
    service,p,prepared,server=workflow(tmp_path,names,format)
    result=service.start(p,prepared,csv_destination=tmp_path/'csv',publication_destination=tmp_path/'pub')
    assert result.stage=='confirmed' and result.confirmation.export.state=='complete'
    expected=len(names)*(2 if format=='Both' else 1)
    assert result.confirmation.publication.count==expected
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert len(rows)==len(names) and len({r['code'] for r in rows})==len(names)
    assert all(row['issued_at']==TIME for row in rows)
    resumed=service.resume(result.batch_id)
    assert resumed.confirmation.confirmed
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1
    assert sum(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)==1
    assert not any(url.endswith('/abandon') for _,url,_ in server.calls)


def test_render_failure_resume_preserves_batch_and_ids(tmp_path,monkeypatch):
    import officialRenderer
    service,p,prepared,server=workflow(tmp_path,('First Synthetic','Second Synthetic'))
    encode=officialRenderer.encode_certificate
    def fail(image,format):
        if format=='pdf':raise OfficialRenderError('synthetic_failure')
        return encode(image,format)
    monkeypatch.setattr(officialRenderer,'encode_certificate',fail)
    with pytest.raises(WorkflowError) as caught:service.start(p,prepared,csv_destination=tmp_path/'csv')
    assert caught.value.stage=='rendering'
    batch=caught.value.batch_id;original=deepcopy(server.batches[batch])
    assert not any(url.endswith('/commit') for _,url,_ in server.calls)
    monkeypatch.setattr(officialRenderer,'encode_certificate',encode)
    fresh=IssuanceWorkflow(IssuanceJournal(service.journal.path),service.auth,service.client,staging=service.renderer.staging)
    assert fresh.resume(batch,csv_destination=tmp_path/'csv').confirmation.confirmed
    assert [i['certificate_id'] for i in original['items']]==[i['certificate_id'] for i in server.batches[batch]['items']]
    assert len(server.batches)==1


def test_lost_commit_response_resumes_without_new_reservation(tmp_path):
    service,p,prepared,server=workflow(tmp_path);server.commit_failure='timeout_after'
    with pytest.raises(WorkflowError) as caught:service.start(p,prepared,csv_destination=tmp_path/'csv')
    assert caught.value.stage=='confirmation'
    result=service.resume(caught.value.batch_id)
    assert result.confirmation.confirmed and result.confirmation.export.state=='complete'
    assert len(server.batches)==1
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_prepared_resume_never_dispatches_automatically(tmp_path):
    service,p,prepared,server=workflow(tmp_path)
    row=service.reservations.prepare(p,prepared)
    assert service.resume(row.intent.batch_id).stage=='prepared_not_dispatched'
    assert not any(method=='POST' and url.endswith('/batches') for method,url,_ in server.calls)


def test_repeated_start_after_delivery_failure_keeps_original_batch(tmp_path,monkeypatch):
    service,p,prepared,server=workflow(tmp_path)
    original=service.confirmation.csv.export
    def fail(*args,**kwargs):raise OSError('PRIVATE')
    monkeypatch.setattr(service.confirmation.csv,'export',fail)
    first=service.start(p,prepared,csv_destination=tmp_path/'csv')
    assert first.confirmation.confirmed and first.confirmation.export.state=='failed'
    monkeypatch.setattr(service.confirmation.csv,'export',original)
    again=service.start(p,prepared,csv_destination=tmp_path/'csv')
    assert again.batch_id==first.batch_id and again.confirmation.export.state=='complete'
    assert len(server.batches)==1


def test_offline_and_production_ui_have_no_issuance_entry_point():
    import ast
    root=Path(__file__).resolve().parents[1]
    for name in ('GUI.py','registryUI.py','certificateEditor.py'):
        source=(root/name).read_text(encoding='utf-8')
        imports={node.module for node in ast.walk(ast.parse(source)) if isinstance(node,ast.ImportFrom)}
        assert not imports.intersection({'issuanceWorkflow','issuanceConfirmation','issuanceCsv','issuanceFiles'})
    source=(root/'registryUI.py').read_text(encoding='utf-8')
    changes=[node for node in ast.walk(ast.parse(source)) if isinstance(node,ast.Call)
        and isinstance(node.func,ast.Attribute) and node.func.attr=='configure'
        and ast.unparse(node.func.value)=='self.issue_button']
    assert changes
    assert all(any(k.arg=='state' and isinstance(k.value,ast.Constant) and k.value.value=='disabled'
        for k in node.keywords) for node in changes)


def test_new_and_existing_confirmation_preserves_original_timestamp(tmp_path):
    service,p,prepared,server=workflow(tmp_path,('New Synthetic','Existing Synthetic'))
    row=service.reservations.prepare(p,prepared);server.failure='timeout_after'
    from registryTransport import RegistryError
    with pytest.raises(RegistryError):service.reservations.reserve(row.intent.batch_id)
    server.failure=None
    existing=server.batches[row.intent.batch_id]['items'][1]
    original='2025-01-02T03:04:05.987654Z'
    existing.update(kind='existing',code_state='issued',issued_at=original,display_title='Original authoritative title')
    result=service.resume(row.intent.batch_id,csv_destination=tmp_path/'csv')
    assert result.confirmation.confirmed
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert [row['issued_at'] for row in rows]==[TIME,original]
    issue=service.journal.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert issue.evidence['items'][1]['certificate_id']==existing['certificate_id']
    assert issue.evidence['items'][1]['display_title']=='Original authoritative title'


def test_partial_render_process_crash_can_resume_without_replacement(tmp_path,monkeypatch):
    import officialRenderer
    service,p,prepared,server=workflow(tmp_path)
    encode=officialRenderer.encode_certificate
    def crash(image,format):
        if format=='pdf':raise KeyboardInterrupt()
        return encode(image,format)
    monkeypatch.setattr(officialRenderer,'encode_certificate',crash)
    with pytest.raises(KeyboardInterrupt):service.start(p,prepared,csv_destination=tmp_path/'csv')
    batch=next(iter(server.batches))
    monkeypatch.setattr(officialRenderer,'encode_certificate',encode)
    assert service.resume(batch,csv_destination=tmp_path/'csv').confirmation.confirmed
    assert len(server.batches)==1
