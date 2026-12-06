from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
import csv
import pytest
from test_reservation_recovery import setup
from test_regeneration_preparation import lookup
from test_issuance_confirmation import commit_server
from test_registry_client import ok
from regenerationPreparation import RegenerationPreparer
from reservationIntent import build_official_intent,validate_mapping,IntentError
from issuanceWorkflow import IssuanceWorkflow
from distributionJournal import DistributionJournal
from officialStaging import ArtifactStaging


LOOKUP_TIME='2025-01-02T03:04:05.120001Z'
JSONB_TIME='2025-01-02T03:04:05.120001+00:00'


def realistic_regeneration(tmp_path,raw_time=JSONB_TIME,lookup_time=LOOKUP_TIME):
    _,j,_,server,auth,client=setup(tmp_path);commit_server(server)
    server.context['events'][0]['state']='closed';client.get_context()
    value=lookup();value['issued_at']=lookup_time;request=server.request;snapshot=server.snapshot
    def sql_snapshot(data,extended=True):
        result=snapshot(data,extended)
        # SQL completed rows use to_char(...US...Z), unlike raw item timestamps.
        if extended and result['state']=='completed':
            for row in result['issuance_rows']:row['issued_at']=lookup_time
        return result
    server.snapshot=sql_snapshot
    def backend(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):return ok(deepcopy(value))
        response=request(method,url,**kwargs)
        if method=='POST' and url.endswith('/batches'):
            data=server.batches[kwargs['body']['batch_id']]
            data['items'][0].update(kind='existing',code_state='issued',certificate_id=value['certificate_id'],
                code_id=value['code_id'],code=value['code'],issued_at=raw_time,**value['snapshot'])
            response=server.snapshot(data,False);response.pop('_event');return ok(response)
        return response
    server.request=backend
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([value],output_format='Both')
    workflow=IssuanceWorkflow(DistributionJournal(j.path),auth,client,staging=ArtifactStaging(tmp_path/'stage'))
    return workflow,p,prepared,server,value


@pytest.mark.parametrize('raw_time',[JSONB_TIME,'2025-01-02T04:04:05.120001+01:00'])
def test_lookup_raw_timestamp_equivalence_full_workflow_and_restart(tmp_path,raw_time):
    workflow,p,prepared,server,value=realistic_regeneration(tmp_path,raw_time)
    result=workflow.start(p,prepared,csv_destination=tmp_path/'out',publication_destination=tmp_path/'out')
    assert result.confirmation.confirmed
    j=DistributionJournal(workflow.journal.path)
    op=j.get(result.batch_id,workflow.auth.config.project_url,workflow.auth.lease().user_id)
    assert op.intent.document['regeneration'][0]['issued_at']==LOOKUP_TIME
    assert op.mapping['items'][0]['issued_at']==raw_time
    assert op.mapping['items'][0]['certificate_id']==value['certificate_id'] and op.mapping['items'][0]['code']==value['code']
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows==[{'code':value['code'],'email':value['snapshot']['email'],'issued_at':LOOKUP_TIME}]
    assert workflow.resume(result.batch_id).confirmation.confirmed
    assert j.history(result.batch_id,op.intent.project,op.intent.issuer)


@pytest.mark.parametrize('raw_time',['2025-01-02T03:04:05.120002+00:00','2025-01-02T03:04:05.12',
    'invalid','2025-01-02T03:04:05.1200011+00:00','2025-01-02T03:04:05.120001+00:99'])
def test_regeneration_rejects_changed_naive_malformed_or_overprecise_instants(tmp_path,raw_time):
    from issuanceWorkflow import WorkflowError
    workflow,p,prepared,server,_=realistic_regeneration(tmp_path,raw_time)
    with pytest.raises(WorkflowError):workflow.start(p,prepared,csv_destination=tmp_path/'out')
    assert not (tmp_path/'out').exists()


def test_trimmed_fraction_is_same_instant_without_rewriting_either_value():
    from registryTime import same_instant
    assert same_instant('2026-11-28T12:00:00.120000Z','2026-11-28T12:00:00.12+00:00')


def test_trimmed_jsonb_fraction_full_regeneration_csv_and_journal_history(tmp_path):
    exact='2025-01-02T03:04:05.120000Z';raw='2025-01-02T03:04:05.12+00:00'
    workflow,p,prepared,server,value=realistic_regeneration(tmp_path,raw,exact)
    result=workflow.start(p,prepared,csv_destination=tmp_path/'out')
    assert result.confirmation.confirmed
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows[0]['issued_at']==exact
    restarted=DistributionJournal(workflow.journal.path)
    op=restarted.get(result.batch_id,workflow.auth.config.project_url,workflow.auth.lease().user_id)
    assert op.mapping['items'][0]['issued_at']==raw
    assert op.intent.document['regeneration'][0]['issued_at']==exact
