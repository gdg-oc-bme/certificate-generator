from hashlib import sha256,md5
from copy import deepcopy
import pytest
from test_official_distribution import distribution
from recoveryJournal import JournalError


class Gmail:
    def __init__(self):self.calls=[];self.failure=None;self.account='sender@example.com'
    def identity(self):return self.account
    def send(self,email,subject,body,artifact):
        self.calls.append((email,subject,artifact.filename,artifact.read()))
        if self.failure:raise self.failure
        return 'message_'+str(len(self.calls))


def test_gmail_authoritative_pdf_preference_confirmation_and_duplicate_exclusion(tmp_path):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();service=OfficialGmail(gate,gmail)
    plan=service.preview(row.intent.batch_id,'Synthetic subject','Synthetic body')
    assert plan.sender=='sender@example.com' and plan.recipients==('p0@example.test',)
    with pytest.raises(DistributionError):service.send(plan,confirmed=False)
    result=service.send(plan,confirmed=True)
    assert result.succeeded==1 and result.uncertain==0
    assert gmail.calls[0][0]=='p0@example.test' and gmail.calls[0][2].endswith('.pdf')
    assert service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True).excluded==1
    assert len(gmail.calls)==1


def test_gmail_uncertain_restart_requires_reviewed_resend(tmp_path):
    from officialDelivery import OfficialGmail
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();gmail.failure=TimeoutError('PRIVATE')
    first=OfficialGmail(gate,gmail);plan=first.preview(row.intent.batch_id,'Subject','Body')
    assert first.send(plan,confirmed=True).uncertain==1
    fresh=OfficialGmail(gate,gmail);gmail.failure=None
    assert fresh.send(fresh.preview(row.intent.batch_id,'Subject','Body'),confirmed=True).blocked==1
    assert len(gmail.calls)==1
    assert fresh.send(fresh.preview(row.intent.batch_id,'Subject','Body'),confirmed=True,reviewed=True).succeeded==1
    assert len(gmail.calls)==2


def test_gmail_sender_change_and_persistence_failure_cannot_resend_automatically(tmp_path,monkeypatch):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();service=OfficialGmail(gate,gmail)
    plan=service.preview(row.intent.batch_id,'Subject','Body');gmail.account='other@example.com'
    with pytest.raises(DistributionError):service.send(plan,confirmed=True)
    assert not gmail.calls
    gmail.account=plan.sender;finish=j.finish_outbound
    def fail(*args,**kwargs):raise JournalError()
    monkeypatch.setattr(j,'finish_outbound',fail)
    with pytest.raises(JournalError):service.send(plan,confirmed=True)
    monkeypatch.setattr(j,'finish_outbound',finish)
    assert service.send(plan,confirmed=True).blocked==1 and len(gmail.calls)==1


class Drive:
    def __init__(self):self.files={};self.creates=[];self.failure=False;self.public=False;self.account='owner@example.com'
    def identity(self):return self.account
    def private_destination(self,folder):
        from officialDistribution import DistributionError
        if self.public:raise DistributionError('private_destination_required')
        return {'id':folder,'name':'Synthetic private folder'}
    def find(self,folder,name):return deepcopy(self.files.get((folder,name),[]))
    def upload(self,folder,artifact,properties):
        self.creates.append(artifact.filename);data=artifact.read()
        result={'id':'drive_'+str(len(self.creates)),'name':artifact.filename,'size':str(len(data)),
            'md5Checksum':md5(data).hexdigest(),'appProperties':properties}
        self.files[(folder,artifact.filename)]=[result]
        if self.failure:raise TimeoutError('PRIVATE')
        return result
    def verify_private_file(self,file,folder):return file


def test_drive_explicit_inventory_private_and_restart_lost_response(tmp_path):
    from officialDelivery import OfficialDrive
    gate,j,row,server,_=distribution(tmp_path);drive=Drive();service=OfficialDrive(gate,drive)
    plan=service.preview(row.intent.batch_id,'folder')
    drive.failure=True
    assert service.upload(plan,confirmed=True).uncertain==2
    drive.failure=False
    result=service.upload(service.preview(row.intent.batch_id,'folder'),confirmed=True)
    assert result.succeeded==2 and len(drive.creates)==2
    assert all(name.endswith(('.pdf','.jpg')) for name in drive.creates)


@pytest.mark.parametrize('kind',['different','unknown','public'])
def test_drive_conflicts_and_unknown_visibility_never_create(tmp_path,kind):
    from officialDelivery import OfficialDrive
    from officialDistribution import DistributionError
    gate,j,row,server,_=distribution(tmp_path);drive=Drive();service=OfficialDrive(gate,drive)
    if kind=='public':
        drive.public=True
        with pytest.raises(DistributionError):service.preview(row.intent.batch_id,'folder')
    else:
        with gate.verified(row.intent.batch_id) as bundle:
            for artifact in bundle.artifacts:
                drive.files[('folder',artifact.filename)]=[{'id':'other','name':artifact.filename,'size':str(artifact.byte_count),
                    **({'md5Checksum':'0'*32} if kind=='different' else {})}]
        result=service.upload(service.preview(row.intent.batch_id,'folder'),confirmed=True)
        assert result.blocked==2
    assert not drive.creates


def multiple(tmp_path,number=3):
    from test_official_pipeline import reserved
    from test_issuance_confirmation import commit_server
    from issuanceConfirmation import IssuanceConfirmation
    from distributionJournal import DistributionJournal
    from officialDistribution import OfficialEligibility
    renderer,row,_,server=reserved(tmp_path,names=tuple('Same Synthetic Name' for _ in range(number)),format='JPG')
    renderer.render(row.intent.batch_id);commit_server(server)
    journal=DistributionJournal(renderer.journal.path)
    IssuanceConfirmation(journal,renderer.auth,renderer.client,renderer).confirm(row.intent.batch_id,
        csv_destination=tmp_path/'output',publication_destination=tmp_path/'output')
    return OfficialEligibility(journal,renderer.auth,renderer.client),journal,row,server


def test_large_gmail_requires_exact_typed_count_before_external_send(tmp_path):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    gate,j,row,server=multiple(tmp_path,11);gmail=Gmail();service=OfficialGmail(gate,gmail)
    plan=service.preview(row.intent.batch_id,'Subject','Body')
    for typed in (None,'yes','10'):
        with pytest.raises(DistributionError):service.send(plan,confirmed=True,typed=typed)
    assert not gmail.calls
    assert service.send(plan,confirmed=True,typed='11').succeeded==11
    assert len({c[0] for c in gmail.calls})==11


def test_identical_names_partial_send_uses_distinct_authoritative_associations(tmp_path):
    from officialDelivery import OfficialGmail
    gate,j,row,server=multiple(tmp_path);gmail=Gmail();send=gmail.send
    def partial(email,*args):
        if email=='p1@example.test':raise TimeoutError('PRIVATE EMAIL BODY')
        return send(email,*args)
    gmail.send=partial;service=OfficialGmail(gate,gmail)
    result=service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True)
    assert result.succeeded==2 and result.uncertain==1
    assert [c[0] for c in gmail.calls]==['p0@example.test','p2@example.test']
    assert gmail.calls[0][2]!=gmail.calls[1][2]
    assert b'PRIVATE EMAIL BODY' not in j.path.read_bytes()
    again=service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True)
    assert again.excluded==2 and again.blocked==1


def test_generation_change_stops_further_delivery_without_losing_success(tmp_path):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    from test_registry_client import OTHER
    gate,j,row,server=multiple(tmp_path);gmail=Gmail();send=gmail.send
    def change(*args):
        result=send(*args)
        server.context['registry_generation']=OTHER;gate.client.get_context()
        return result
    gmail.send=change;service=OfficialGmail(gate,gmail)
    with pytest.raises(DistributionError):service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True)
    assert len(gmail.calls)==1
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'


def test_outbound_boundary_is_durable_and_no_sqlite_transaction_spans_send(tmp_path):
    from officialDelivery import OfficialGmail
    import sqlite3
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();send=gmail.send
    def inspect(*args):
        with sqlite3.connect(j.path,timeout=.01) as db:
            db.execute('BEGIN IMMEDIATE')
            assert db.execute("SELECT count(*) FROM outbound WHERE state='dispatching'").fetchone()[0]==1
            db.rollback()
        return send(*args)
    gmail.send=inspect;service=OfficialGmail(gate,gmail)
    assert service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True).succeeded==1


def test_concurrent_gmail_cannot_duplicate_live_attempt(tmp_path):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();send=gmail.send
    entered,release=Event(),Event()
    def pause(*args):entered.set();assert release.wait(10);return send(*args)
    gmail.send=pause;service=OfficialGmail(gate,gmail);plan=service.preview(row.intent.batch_id,'Subject','Body')
    with ThreadPoolExecutor() as pool:
        active=pool.submit(service.send,plan,confirmed=True)
        assert entered.wait(10)
        try:
            with pytest.raises(DistributionError):service.send(plan,confirmed=True,reviewed=True)
        finally:release.set()
        assert active.result().succeeded==1
    assert len(gmail.calls)==1


def test_definitive_google_rejection_is_separate_from_uncertain(tmp_path):
    from officialDelivery import OfficialGmail
    from types import SimpleNamespace
    class Forbidden(Exception):resp=SimpleNamespace(status=403)
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();gmail.failure=Forbidden('PRIVATE')
    service=OfficialGmail(gate,gmail)
    result=service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True)
    assert result.rejected==1 and result.uncertain==0
    assert b'PRIVATE' not in j.path.read_bytes()


def test_drive_uncertain_missing_remote_does_not_create_again_without_review(tmp_path):
    from officialDelivery import OfficialDrive
    gate,j,row,server,_=distribution(tmp_path);drive=Drive();service=OfficialDrive(gate,drive)
    drive.failure=True;plan=service.preview(row.intent.batch_id,'folder')
    assert service.upload(plan,confirmed=True).uncertain==2
    drive.files.clear();drive.failure=False
    assert service.upload(plan,confirmed=True).blocked==2 and len(drive.creates)==2
    assert service.upload(plan,confirmed=True,reviewed=True).succeeded==2 and len(drive.creates)==4


@pytest.mark.parametrize('failed_state',['created_unverified','succeeded'])
def test_drive_success_followed_by_persistence_failure_reconciles_no_duplicate(tmp_path,monkeypatch,failed_state):
    from officialDelivery import OfficialDrive
    gate,j,row,server,_=distribution(tmp_path);drive=Drive();service=OfficialDrive(gate,drive)
    finish=j.finish_outbound
    def fail(record,state,evidence=None):
        if state==failed_state:raise JournalError()
        return finish(record,state,evidence)
    monkeypatch.setattr(j,'finish_outbound',fail)
    plan=service.preview(row.intent.batch_id,'folder')
    with pytest.raises(JournalError):service.upload(plan,confirmed=True)
    assert len(drive.creates)==1
    monkeypatch.setattr(j,'finish_outbound',finish)
    assert service.upload(plan,confirmed=True).succeeded==2 and len(drive.creates)==2


@pytest.mark.parametrize('post_upload',['private','forbidden','timeout','shared'])
def test_drive_records_creation_separately_from_destination_verification(tmp_path,post_upload):
    import json
    from types import SimpleNamespace
    from distributionJournal import DistributionJournal
    from officialDelivery import OfficialDrive,_identity
    from officialDistribution import OfficialEligibility
    from officialGoogle import DriveAdapter
    from test_official_google_adapters import DriveAPI,Request

    class FailedRequest:
        def execute(self,**kwargs):
            assert kwargs=={'num_retries':0}
            if api.failure=='timeout':raise TimeoutError('synthetic private response')
            denied=RuntimeError('synthetic private response')
            denied.resp=SimpleNamespace(status=403)
            raise denied

    class API(DriveAPI):
        failure=post_upload
        def create(self,**kwargs):
            self.calls.append(('create',kwargs['body']))
            media=kwargs['media_body']
            self.remote={'id':'created_file','name':kwargs['body']['name'],'size':str(media.size()),
                         'sha256Checksum':sha256(media.getbytes(0,media.size())).hexdigest()}
            self.values['created_file']={**self.values['folder'],**self.remote,'parents':['folder']}
            return Request(self.remote)

        def list(self,**kwargs):
            self.calls.append(('list',kwargs))
            return Request({'files':[self.remote] if getattr(self,'remote',None) else []})

        def permissions_list(self,**kwargs):
            if kwargs['fileId']=='folder' and getattr(self,'remote',None):
                self.calls.append(('post_upload_permissions',kwargs))
                if self.failure in ('forbidden','timeout'):return FailedRequest()
                if self.failure=='shared':
                    return Request({'permissions':[{'type':'anyone','role':'reader'}]})
            return super().permissions_list(**kwargs)

    gate,journal,row,_,_=distribution(tmp_path)
    api=API()
    service=OfficialDrive(gate,DriveAdapter(api))
    batch=row.intent.batch_id
    with gate.verified(batch) as bundle:
        artifact=bundle.preferred('pdf')[0]
        _,document=_identity(bundle,artifact,api.values['folder']['owners'][0]['emailAddress'],'drive','folder')
        expected_digest=artifact.sha256
    plan=service.preview(batch,'folder',selection='pdf')
    summary=service.upload(plan,confirmed=True)
    persisted=journal.outbound(document)
    if post_upload=='private':
        assert summary.succeeded==1 and persisted.state=='succeeded'
    else:
        assert (summary.created_unverified,summary.succeeded,summary.rejected,summary.uncertain)==(1,0,0,0)
        assert persisted.state=='created_unverified'
        evidence=json.loads(persisted.evidence)
        assert evidence['file_id']=='created_file' and evidence['sha256']==expected_digest
        assert evidence['byte_count']==int(api.remote['size'])
        assert b'synthetic private response' not in journal.path.read_bytes()
        # Restart against the actual existing bytes after the privacy check is restored.
        api.failure='private'
        reopened=DistributionJournal(journal.path)
        fresh=OfficialDrive(OfficialEligibility(reopened,gate.auth,gate.client),DriveAdapter(api))
        assert fresh.upload(fresh.preview(batch,'folder',selection='pdf'),confirmed=True).succeeded==1
        assert reopened.outbound(document).state=='succeeded'
    assert sum(kind=='create' for kind,_ in api.calls)==1
    assert any(kind=='post_upload_permissions' for kind,_ in api.calls)
    assert {kind for kind,_ in api.calls}<={'get','list','permissions','create','post_upload_permissions'}
    assert journal.get_issue(batch,row.intent.project,row.intent.issuer).state=='confirmed'


def test_drive_known_creation_cannot_be_replaced_if_missing_or_same_bytes_at_new_id(tmp_path):
    from officialDelivery import OfficialDrive
    from officialDistribution import DistributionError

    gate,_,row,_,_=distribution(tmp_path)
    drive=Drive()
    service=OfficialDrive(gate,drive)
    plan=service.preview(row.intent.batch_id,'folder',selection='pdf')
    verify=drive.verify_private_file
    def unavailable(*args):
        raise DistributionError('visibility_unavailable')
    drive.verify_private_file=unavailable
    assert service.upload(plan,confirmed=True).created_unverified==1
    drive.verify_private_file=verify
    key=('folder',plan.filenames[0])
    original=drive.files.pop(key)
    assert service.upload(plan,confirmed=True,reviewed=True).blocked==1
    drive.files[key]=[{**original[0],'id':'different_file'}]
    assert service.upload(plan,confirmed=True,reviewed=True).blocked==1
    assert len(drive.creates)==1


def test_drive_matches_sha256_only_to_sha256_and_md5_only_to_md5(tmp_path):
    from officialDelivery import _equivalent
    from types import SimpleNamespace
    data=b'synthetic';artifact=SimpleNamespace(filename='GDG-2099-1234.pdf',byte_count=len(data),sha256=sha256(data).hexdigest(),read=lambda:data)
    base={'name':artifact.filename,'size':str(len(data))}
    assert _equivalent({**base,'sha256Checksum':artifact.sha256},artifact)
    assert _equivalent({**base,'md5Checksum':md5(data).hexdigest()},artifact)
    assert not _equivalent({**base,'md5Checksum':artifact.sha256},artifact)
    assert not _equivalent({**base,'sha256Checksum':'0'*64,'md5Checksum':md5(data).hexdigest()},artifact)


def test_gmail_journal_failure_before_dispatch_never_sends(tmp_path,monkeypatch):
    from officialDelivery import OfficialGmail
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();service=OfficialGmail(gate,gmail)
    def fail(*args,**kwargs):raise JournalError()
    monkeypatch.setattr(j,'begin_outbound',fail)
    with pytest.raises(JournalError):service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True)
    assert not gmail.calls


def test_publication_modified_after_preview_cannot_be_sent(tmp_path):
    from officialDelivery import OfficialGmail
    from officialDistribution import DistributionError
    from pathlib import Path
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();service=OfficialGmail(gate,gmail)
    plan=service.preview(row.intent.batch_id,'Subject','Body')
    with gate.verified(row.intent.batch_id) as bundle:path=bundle.preferred()[0].path
    Path(path).write_bytes(b'substituted')
    with pytest.raises(DistributionError):service.send(plan,confirmed=True)
    assert not gmail.calls


def test_files_remain_pinned_through_actual_gmail_adapter_call(tmp_path):
    from officialDelivery import OfficialGmail
    from pathlib import Path
    gate,j,row,server,_=distribution(tmp_path);gmail=Gmail();send=gmail.send
    def pinned(email,subject,body,artifact):
        with pytest.raises(PermissionError):Path(artifact.path).write_bytes(b'changed')
        return send(email,subject,body,artifact)
    gmail.send=pinned;service=OfficialGmail(gate,gmail)
    assert service.send(service.preview(row.intent.batch_id,'Subject','Body'),confirmed=True).succeeded==1


def test_drive_partial_success_survives_restart_without_recreating_success(tmp_path):
    from officialDelivery import OfficialDrive
    gate,j,row,server,_=distribution(tmp_path);drive=Drive();upload=drive.upload
    def partial(folder,artifact,properties):
        result=upload(folder,artifact,properties)
        if artifact.format=='pdf':raise TimeoutError('synthetic response loss')
        return result
    drive.upload=partial;service=OfficialDrive(gate,drive)
    result=service.upload(service.preview(row.intent.batch_id,'folder'),confirmed=True)
    assert result.succeeded==1 and result.uncertain==1
    drive.upload=upload
    fresh=OfficialDrive(gate,drive)
    result=fresh.upload(fresh.preview(row.intent.batch_id,'folder'),confirmed=True)
    assert result.excluded==1 and result.succeeded==1 and len(drive.creates)==2
