from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import csv
import os

import pytest

from issuanceCsv import IssuanceCsvService,serialize_rows
from issuanceFiles import ArtifactPublisher,DeliveryError,destination
from issuanceJournal import IssuanceJournal
from issuanceEvidence import ConfirmationError
from officialStaging import _native
from officialProfile import OfficialRenderError
from recoveryJournal import JournalError
from registryTransport import RegistryError,Response
from test_issuance_confirmation import setup_confirmation
from test_registry_client import OTHER,ID


def confirmed(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    result=service.confirm(row.intent.batch_id,csv_destination=tmp_path/'automatic')
    assert result.confirmed and result.export.state=='complete'
    return service,j,row,server


def test_manual_reexport_without_local_journal_or_artifacts(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    for artifact in j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).files:
        Path(_native(artifact['path'])).unlink()
    empty=IssuanceJournal(tmp_path/'fresh'/'journal.sqlite3')
    manual=IssuanceCsvService(empty,service.auth,service.client)
    result=manual.export(row.intent.batch_id,tmp_path/'manual')
    with Path(result.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows==server.snapshot(server.batches[row.intent.batch_id])['issuance_rows']
    assert empty.unfinished(row.intent.project,row.intent.issuer)==()
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_validated_historical_generation_allows_export_not_mutation(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    server.context['registry_generation']=OTHER;service.client.get_context()
    assert service.csv.export(row.intent.batch_id,tmp_path/'historical').state=='complete'
    assert service.reconcile(row.intent.batch_id).confirmed
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


@pytest.mark.parametrize('change',['recovery','empty','duplicate','email','timestamp','missing'])
def test_fresh_authoritative_rows_required_for_reexport(tmp_path,change):
    service,j,row,server=confirmed(tmp_path);snapshot=server.snapshot
    def changed(data,extended=True):
        value=snapshot(data,extended)
        if extended:
            if change=='recovery':value.update(recovery_validation_required=True,issuance_rows=[])
            elif change=='empty':value['issuance_rows']=[]
            elif change=='duplicate':value['issuance_rows']*=2
            elif change=='email':value['issuance_rows'][0]['email']='other@example.com'
            elif change=='timestamp':value['issuance_rows'][0]['issued_at']='invalid'
            else:value.pop('confirmed_at')
        return value
    server.snapshot=changed
    with pytest.raises((RegistryError,ConfirmationError)):service.csv.export(row.intent.batch_id,tmp_path/'blocked')
    assert not (tmp_path/'blocked').exists()
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'


def test_pending_or_retired_batch_never_exports(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    with pytest.raises(ConfirmationError):service.csv.export(row.intent.batch_id,tmp_path/'blocked')
    server.batches[row.intent.batch_id]['state']='abandoned'
    for item in server.batches[row.intent.batch_id]['items']:item['code_state']='retired'
    with pytest.raises(ConfirmationError):service.csv.export(row.intent.batch_id,tmp_path/'blocked')
    assert not (tmp_path/'blocked').exists()


def test_matching_but_unowned_csv_collision_is_never_overwritten(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    target=tmp_path/'collision';target.mkdir()
    expected=serialize_rows(server.snapshot(server.batches[row.intent.batch_id])['issuance_rows'])
    filename='issuance-'+sha256(row.intent.project.encode()).hexdigest()[:12]+'-'+row.intent.batch_id+'.csv'
    path=target/filename;path.write_bytes(expected)
    with pytest.raises(DeliveryError):service.csv.export(row.intent.batch_id,target)
    assert path.read_bytes()==expected
    assert service.csv.export(row.intent.batch_id,tmp_path/'alternative').state=='complete'


@pytest.mark.parametrize('failure',['partial_write','acknowledgment'])
def test_export_interruption_restart_reuses_only_receipt_associated_bytes(tmp_path,monkeypatch,failure):
    import issuanceFiles
    service,j,row,server=confirmed(tmp_path);target=tmp_path/'recover'
    original_write=issuanceFiles.atomic_write;original_update=j.update_receipt
    if failure=='partial_write':
        def crash(path,data):
            (path.parent/'.pending-synthetic').write_bytes(data[:12]);raise OSError('PRIVATE')
        monkeypatch.setattr(issuanceFiles,'atomic_write',crash)
    else:
        def lost_ack(receipt,state):
            if state=='complete':raise JournalError()
            return original_update(receipt,state)
        monkeypatch.setattr(j,'update_receipt',lost_ack)
    with pytest.raises((DeliveryError,JournalError)):service.csv.export(row.intent.batch_id,target)
    monkeypatch.setattr(issuanceFiles,'atomic_write',original_write)
    monkeypatch.setattr(j,'update_receipt',original_update)
    fresh=IssuanceCsvService(IssuanceJournal(j.path),service.auth,service.client)
    result=fresh.export(row.intent.batch_id,target)
    assert result.state=='complete' and len(list(target.glob('*.csv')))==1
    if failure=='partial_write':assert (target/'.pending-synthetic').exists()
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_partial_publication_restart_reuses_first_exact_file(tmp_path,monkeypatch):
    import issuanceFiles
    service,j,row,server=confirmed(tmp_path);write=issuanceFiles.atomic_write;count=[0]
    def partial(path,data):
        count[0]+=1
        if count[0]==2:raise OSError('synthetic')
        return write(path,data)
    monkeypatch.setattr(issuanceFiles,'atomic_write',partial)
    target=tmp_path/'published'
    with pytest.raises(DeliveryError):service.publisher.publish(row.intent.batch_id,target)
    first=next(target.rglob('*.jpg'));before=first.stat().st_mtime_ns
    monkeypatch.setattr(issuanceFiles,'atomic_write',write)
    result=ArtifactPublisher(IssuanceJournal(j.path),service.auth,service.client).publish(row.intent.batch_id,target)
    assert result.state=='complete' and result.count==2 and first.stat().st_mtime_ns==before
    assert {Path(p).name for p in result.paths}=={'GDG-2026-0000.jpg','GDG-2026-0000.pdf'}
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


@pytest.mark.parametrize('change',['missing','modified','hardlink'])
def test_publication_requires_real_verified_local_artifacts(tmp_path,change):
    service,j,row,server=confirmed(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    first=Path(_native(issue.files[0]['path']))
    if change=='missing':first.unlink()
    elif change=='modified':first.write_bytes(b'changed')
    else:os.link(first,tmp_path/'extra-link.jpg')
    with pytest.raises((DeliveryError,OfficialRenderError)):service.publisher.publish(row.intent.batch_id,tmp_path/'pub')
    assert not (tmp_path/'pub').exists()
    assert service.csv.export(row.intent.batch_id,tmp_path/'still-exportable').state=='complete'


def test_modified_published_artifact_is_not_replaced(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    result=service.publisher.publish(row.intent.batch_id,tmp_path/'pub')
    path=Path(result.paths[0]);path.write_bytes(b'foreign')
    with pytest.raises(DeliveryError):service.publisher.publish(row.intent.batch_id,tmp_path/'pub')
    assert path.read_bytes()==b'foreign'


def test_publication_unconfirmed_rejected(tmp_path):
    service,j,row,server=setup_confirmation(tmp_path)
    with pytest.raises(ConfirmationError):service.publisher.publish(row.intent.batch_id,tmp_path/'pub')
    assert not (tmp_path/'pub').exists()


def test_unsafe_destinations_and_junction_are_rejected(tmp_path):
    for path in [tmp_path/'..'/'escape',Path('relative'),Path('C:/folder:stream'),Path('//server/share')]:
        with pytest.raises(DeliveryError):destination(path)
    service,j,row,server=confirmed(tmp_path)
    real=tmp_path/'real';real.mkdir();junction=tmp_path/'junction'
    import subprocess
    subprocess.run(['cmd','/c','mklink','/J',str(junction),str(real)],check=True,capture_output=True)
    with pytest.raises(DeliveryError):service.csv.export(row.intent.batch_id,junction)
    assert not list(real.iterdir())


def test_manual_export_respects_backend_forbidden_and_missing(tmp_path):
    service,j,row,server=confirmed(tmp_path);request=server.request
    def forbidden(method,url,**kwargs):
        if method=='GET' and url.endswith(row.intent.batch_id):return Response(403,{'error':{'code':'FORBIDDEN'},'request_id':ID})
        return request(method,url,**kwargs)
    server.request=forbidden
    manual=IssuanceCsvService(IssuanceJournal(tmp_path/'manual.sqlite3'),service.auth,service.client)
    with pytest.raises(RegistryError):manual.export(row.intent.batch_id,tmp_path/'blocked')
    server.request=request
    service.client.get_context()
    with pytest.raises(RegistryError):manual.export(OTHER,tmp_path/'blocked')
    assert not (tmp_path/'blocked').exists()


def test_listing_uses_actual_bounded_completed_endpoint(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    result=service.csv.list_completed(limit=1,offset=0)
    assert result['batches'][0]['id']==row.intent.batch_id
    assert 'state=completed' in server.calls[-1][1] and 'limit=1' in server.calls[-1][1]
    with pytest.raises(RegistryError):service.csv.list_completed(limit=101)


def test_destination_collision_during_atomic_finalization_never_overwrites(tmp_path,monkeypatch):
    import issuanceFiles
    service,j,row,server=confirmed(tmp_path);rename=issuanceFiles.os.rename
    def race(source,target):
        Path(target).write_bytes(b'foreign concurrent output')
        return rename(source,target)
    monkeypatch.setattr(issuanceFiles.os,'rename',race)
    with pytest.raises(DeliveryError):service.csv.export(row.intent.batch_id,tmp_path/'race')
    output=next((tmp_path/'race').glob('*.csv'))
    assert output.read_bytes()==b'foreign concurrent output'
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'


def test_session_replacement_during_delivery_leaves_retryable_receipt(tmp_path,monkeypatch):
    import issuanceFiles
    service,j,row,server=confirmed(tmp_path);write=issuanceFiles.atomic_write
    def replace(target,data):
        write(target,data);service.auth.clear_session()
    monkeypatch.setattr(issuanceFiles,'atomic_write',replace)
    with pytest.raises((DeliveryError,RegistryError)):service.csv.export(row.intent.batch_id,tmp_path/'retry')
    receipts=j.deliveries(row.intent.project,row.intent.issuer,row.intent.batch_id)
    assert any(r.state in ('pending','failed') for r in receipts)
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'
    monkeypatch.setattr(issuanceFiles,'atomic_write',write)
    service.auth.sign_in('issuer@example.test','synthetic');service.client.get_context()
    assert service.csv.export(row.intent.batch_id,tmp_path/'retry').state=='complete'


def test_matching_unowned_publication_collision_is_not_adopted(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    root=tmp_path/'pub'/('gdg-issuance-'+sha256(row.intent.project.encode()).hexdigest()[:12]+'-'+row.intent.batch_id)
    root.mkdir(parents=True)
    first=issue.files[0];target=root/first['filename']
    target.write_bytes(Path(_native(first['path'])).read_bytes())
    with pytest.raises(DeliveryError):service.publisher.publish(row.intent.batch_id,tmp_path/'pub')
    assert len(list(root.iterdir()))==1


def test_manual_admin_export_does_not_adopt_original_issuers_local_work(tmp_path):
    from registryAuth import AuthService
    from registryClient import RegistryClient
    from test_registry_auth import tokens
    service,j,row,server=confirmed(tmp_path);request=server.request
    def admin(method,url,**kwargs):
        if '/auth/v1/token' in url:return Response(200,tokens(user=OTHER))
        return request(method,url,**kwargs)
    server.request=admin;server.context.update(user_id=OTHER,role='registry_admin')
    auth=AuthService(service.auth.config,server,clock=lambda:100);auth.sign_in('admin@example.test','synthetic')
    client=RegistryClient(auth.config,auth,server);client.get_context()
    assert IssuanceCsvService(j,auth,client).export(row.intent.batch_id,tmp_path/'admin-export').state=='complete'
    assert j.issues(row.intent.project,OTHER)==()
    assert j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).state=='confirmed'


def test_manual_export_preserves_untrusted_authoritative_email_exactly(tmp_path):
    service,j,row,server=confirmed(tmp_path)
    # SQL's permitted email grammar excludes whitespace, but permits punctuation
    # that CSV must quote and spreadsheets may interpret as formulas.
    email='=SYNTHETIC,"quoted"@example.com'
    server.batches[row.intent.batch_id]['items'][0]['email']=email
    manual=IssuanceCsvService(IssuanceJournal(tmp_path/'separate.sqlite3'),service.auth,service.client)
    result=manual.export(row.intent.batch_id,tmp_path/'untrusted')
    data=Path(result.paths[0]).read_bytes()
    assert b'"=SYNTHETIC,""quoted""@example.com"' in data
    with Path(result.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows[0]['email']==email
