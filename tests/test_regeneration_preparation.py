from copy import deepcopy
import pytest
from test_reservation_recovery import setup
from test_registry_client import ID,TIME,GEN,OTHER,ok
from officialProfile import current_manifest as official_manifest,official_profile
from reservationIntent import build_official_intent
from issuancePreparation import IssuancePreparer


def lookup():
    assets=official_manifest('template_certificate_no_line.jpg')
    return {'found':True,'certificate_id':ID,'code_id':OTHER,'code':'GDG-2026-1234','event_id':ID,
        'issued_at':TIME,'snapshot':{'name':'Original Synthetic','email':'original@example.test',
        'display_title':'Original event','display_date':'2025-01-02','template_key':'template_certificate_no_line.jpg',
        'template_sha256':assets['baseline']['files']['template']['sha256'],'render_profile':official_profile(assets)}}


def test_closed_event_regeneration_has_explicit_existing_only_intent(tmp_path):
    from regenerationPreparation import RegenerationPreparer
    c,j,_,server,auth,client=setup(tmp_path)
    server.context['events'][0]['state']='closed';server.context['capacity']['available']=0
    server.context['capacity']['issued']=10000;server.context['capacity']['reserved']=0;server.context['capacity']['retired']=0
    client.get_context()
    with pytest.raises(ValueError):IssuancePreparer(auth,client).select_event(ID)
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([lookup()],output_format='Both')
    intent=build_official_intent(p,prepared)
    assert intent.document['version']==2 and intent.document['regeneration'][0]['issued_at']==TIME
    assert intent.request['items'][0]['name']=='Original Synthetic'
    assert intent.request['items'][0]['display_title']=='Original event'
    assert intent.request['items'][0]['email']=='original@example.test'
    assert set(intent.request)=={'event_id','formats','items'}


@pytest.mark.parametrize('change',['missing','profile','template','event','duplicate'])
def test_regeneration_rejects_missing_or_unsupported_authoritative_snapshots(tmp_path,change):
    from regenerationPreparation import RegenerationPreparer
    c,j,_,server,auth,client=setup(tmp_path);value=lookup();values=[value]
    if change=='missing':value={'found':False};values=[value]
    elif change=='profile':value['snapshot']['render_profile']='unsupported'
    elif change=='template':value['snapshot']['template_sha256']='0'*64
    elif change=='event':value['event_id']=OTHER
    else:values.append(deepcopy(value))
    with pytest.raises(ValueError):RegenerationPreparer(auth,client).prepare_existing(values)


def test_regeneration_relookup_before_dispatch_blocks_missing_identity(tmp_path):
    from regenerationPreparation import RegenerationPreparer
    c,j,_,server,auth,client=setup(tmp_path)
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([lookup()])
    row=c.prepare(p,prepared);request=server.request
    def missing(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):return ok({'found':False})
        return request(method,url,**kwargs)
    server.request=missing
    with pytest.raises(Exception):c.reserve(row.intent.batch_id)
    assert not server.batches


def test_regeneration_mapping_cannot_silently_allocate_new_identity(tmp_path):
    from regenerationPreparation import RegenerationPreparer
    from reservationRecovery import RecoveryError
    c,j,_,server,auth,client=setup(tmp_path)
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([lookup()]);row=c.prepare(p,prepared)
    request=server.request
    def current(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):return ok(lookup())
        return request(method,url,**kwargs)
    server.request=current
    with pytest.raises(RecoveryError):c.reserve(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='blocked'


def test_closed_event_existing_only_regeneration_uses_original_identity_end_to_end(tmp_path):
    from regenerationPreparation import RegenerationPreparer
    from distributionJournal import DistributionJournal
    from issuanceWorkflow import IssuanceWorkflow
    from officialStaging import ArtifactStaging
    from test_issuance_confirmation import commit_server
    from pathlib import Path
    import csv
    c,j,_,server,auth,client=setup(tmp_path);commit_server(server)
    server.context['events'][0]['state']='closed';client.get_context()
    value=lookup();value['issued_at']='2025-01-02T03:04:05.987654Z';request=server.request
    def existing(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):return ok(deepcopy(value))
        response=request(method,url,**kwargs)
        if method=='POST' and url.endswith('/batches'):
            data=server.batches[kwargs['body']['batch_id']]
            data['items'][0].update(kind='existing',certificate_id=value['certificate_id'],code_id=value['code_id'],
                code=value['code'],issued_at=value['issued_at'],code_state='issued',**value['snapshot'])
            result=server.snapshot(data,False);result.pop('_event');return ok(result)
        return response
    server.request=existing
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([value],output_format='Both')
    workflow=IssuanceWorkflow(DistributionJournal(j.path),auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    result=workflow.start(p,prepared,csv_destination=tmp_path/'out',publication_destination=tmp_path/'out')
    assert result.confirmation.confirmed and result.confirmation.publication.count==2
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows==[{'code':value['code'],'email':value['snapshot']['email'],'issued_at':value['issued_at']}]
    data=server.batches[result.batch_id]
    assert data['items'][0]['kind']=='existing' and data['items'][0]['certificate_id']==value['certificate_id']
    assert data['items'][0]['code']==value['code'] and data['items'][0]['issued_at']==value['issued_at']
