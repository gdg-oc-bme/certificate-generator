from copy import deepcopy
import pytest
from test_reservation_recovery import setup
from test_registry_client import ID,ok
from issuancePreparation import IssuancePreparer
from participantData import single_participant
from officialProfile import OfficialRenderError
from registryTransport import RegistryError


LONG_NAME=('Wolfeschlegelsteinhausenbergerdorff '*12).strip()


def prepare(c,auth,client,names):
    p=IssuancePreparer(auth,client);p.select_event(ID)
    return p,p.prepare([single_participant(n,f'p{i}@example.test') for i,n in enumerate(names)],output_format='Both')


def test_unrenderable_431_character_name_rejected_before_intent_or_reservation(tmp_path):
    c,j,_,server,auth,client=setup(tmp_path)
    p,prepared=prepare(c,auth,client,['Valid Synthetic',LONG_NAME])
    before=j.unfinished(auth.config.project_url,auth.lease().user_id)
    with pytest.raises((ValueError,OfficialRenderError)):c.prepare(p,prepared)
    assert j.unfinished(auth.config.project_url,auth.lease().user_id)==before
    assert not server.batches


@pytest.mark.parametrize('name',['Christopher Jonathan Montgomery Alexander Johnson','محمد أحمد علي عبدالله','محمد Synthetic Recipient'])
def test_valid_wrapping_and_multilingual_preflight_creates_no_artifacts(tmp_path,monkeypatch,name):
    import officialRenderer
    def forbidden(*args,**kwargs):pytest.fail('preflight encoded an official artifact')
    monkeypatch.setattr(officialRenderer,'encode_certificate',forbidden)
    c,j,_,server,auth,client=setup(tmp_path);p,prepared=prepare(c,auth,client,[name])
    row=c.prepare(p,prepared)
    assert row.state=='prepared' and not server.batches
    assert not list(tmp_path.rglob('*.jpg')) and not list(tmp_path.rglob('*.pdf'))


@pytest.mark.parametrize('change',['profile','name','lookup_failure'])
def test_discoverable_existing_snapshot_incompatibility_blocks_before_recording(tmp_path,change):
    from test_regeneration_preparation import lookup
    c,j,_,server,auth,client=setup(tmp_path);value=lookup()
    p,prepared=prepare(c,auth,client,[value['snapshot']['name']]);value['snapshot']['email']='p0@example.test'
    if change=='profile':value['snapshot']['render_profile']='unsupported-historical'
    elif change=='name':value['snapshot']['name']=LONG_NAME
    request=server.request
    def existing(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):
            if change=='lookup_failure':raise RegistryError('timeout')
            return ok(deepcopy(value))
        return request(method,url,**kwargs)
    server.request=existing
    before=j.unfinished(auth.config.project_url,auth.lease().user_id)
    with pytest.raises((ValueError,OfficialRenderError,RegistryError)):c.prepare(p,prepared)
    assert j.unfinished(auth.config.project_url,auth.lease().user_id)==before and not server.batches


def test_direct_reserve_of_previously_recorded_bad_layout_never_posts(tmp_path):
    from reservationIntent import ReservationIntent
    c,j,row,server,auth,client=setup(tmp_path)
    document=row.intent.document;document['request']['items'][0]['name']=LONG_NAME
    from uuid import uuid4
    document['batch_id']=str(uuid4())
    bad=j.record(ReservationIntent.from_document(document))
    with pytest.raises((ValueError,OfficialRenderError)):c.reserve(bad.intent.batch_id)
    assert not server.batches and j.get(bad.intent.batch_id,bad.intent.project,bad.intent.issuer).state=='prepared'


def test_official_ui_worker_does_not_enable_unrenderable_preparation(tmp_path):
    from test_official_ui import ui_controller
    c,jobs,server=ui_controller(tmp_path)
    c.prepare_inputs('Single participant',name=LONG_NAME,email='p0@example.test',output_directory=str(tmp_path/'out'))
    jobs.run();c.poll()
    assert c.prepared is None and not c.can_issue and not server.batches


def test_authoritative_historical_layout_is_preflighted_during_regeneration(tmp_path):
    from test_regeneration_preparation import lookup
    from regenerationPreparation import RegenerationPreparer
    c,j,_,server,auth,client=setup(tmp_path);value=lookup();value['snapshot']['name']=LONG_NAME
    before=j.unfinished(auth.config.project_url,auth.lease().user_id)
    with pytest.raises(OfficialRenderError):RegenerationPreparer(auth,client).prepare_existing([value])
    assert j.unfinished(auth.config.project_url,auth.lease().user_id)==before and not server.batches


def test_mixed_new_and_discovered_existing_items_block_incompatible_assets_before_record(tmp_path):
    from test_regeneration_preparation import lookup
    c,j,_,server,auth,client=setup(tmp_path);p,prepared=prepare(c,auth,client,['New Synthetic','Original Synthetic'])
    value=lookup();value['snapshot']['email']='p1@example.test';value['snapshot']['template_sha256']='0'*64
    request=server.request;seen=[]
    def mixed(method,url,**kwargs):
        if url.endswith('/certificates/lookup'):
            email=kwargs['body']['email'];seen.append(email)
            return ok({'found':False} if email=='p0@example.test' else deepcopy(value))
        return request(method,url,**kwargs)
    server.request=mixed
    before=j.unfinished(auth.config.project_url,auth.lease().user_id)
    with pytest.raises(OfficialRenderError):c.prepare(p,prepared)
    assert seen==['p0@example.test','p1@example.test']
    assert j.unfinished(auth.config.project_url,auth.lease().user_id)==before and not server.batches


def test_changed_asset_bytes_at_dispatch_block_without_new_record_or_post(tmp_path,monkeypatch):
    from pathlib import Path
    c,j,_,server,auth,client=setup(tmp_path);p,prepared=prepare(c,auth,client,['Valid Synthetic'])
    row=c.prepare(p,prepared);template=Path(row.intent.assets['baseline']['files']['template']['path'])
    read=Path.read_bytes
    def changed(path):return b'changed synthetic template' if path==template else read(path)
    monkeypatch.setattr(Path,'read_bytes',changed)
    with pytest.raises((OfficialRenderError,ValueError)):c.reserve(row.intent.batch_id)
    assert j.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==row and not server.batches


def test_stale_preparation_during_lookup_blocks_before_journal_record(tmp_path):
    c,j,_,server,auth,client=setup(tmp_path);p,prepared=prepare(c,auth,client,['Valid Synthetic']);request=server.request
    def replace(method,url,**kwargs):
        value=request(method,url,**kwargs)
        if url.endswith('/certificates/lookup'):client.get_context()
        return value
    server.request=replace;before=j.unfinished(auth.config.project_url,auth.lease().user_id)
    with pytest.raises(RegistryError) as error:c.prepare(p,prepared)
    assert error.value.category=='session_changed'
    assert j.unfinished(auth.config.project_url,auth.lease().user_id)==before and not server.batches
