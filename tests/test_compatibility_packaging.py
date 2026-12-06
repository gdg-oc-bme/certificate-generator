from copy import deepcopy
from pathlib import Path
import pytest


def test_future_canonical_source_identity_equates_only_checkout_newlines():
    from officialProfile import source_fingerprint
    lf=b'VALUE = "synthetic"\n';crlf=lf.replace(b'\n',b'\r\n')
    assert source_fingerprint(lf)==source_fingerprint(crlf)
    assert source_fingerprint(lf)!=source_fingerprint(lf+b'OTHER = 1\n')


def test_future_profile_and_verified_real_assets():
    from officialProfile import current_manifest,official_profile,snapshot_assets
    from officialRenderer import compose_certificate
    from test_official_rendering import item
    assets=current_manifest('template_certificate_no_line.jpg')
    assert official_profile(assets)=='gdg-official-v3-c2998ae89340a08289eb2466dee2bc563b4bd40629f86c1baf1c43c5146c2fcf'
    assert compose_certificate(item(),snapshot_assets(assets)).size==(3508,2480)


def test_legacy_ordinary_draft_with_missing_environment_uses_native_inventory_location(tmp_path,monkeypatch):
    from legacyDistributionGuard import check_legacy
    import legacyFilesystem
    monkeypatch.setattr(legacyFilesystem,'native_data_root',lambda:tmp_path/'Local')
    monkeypatch.delenv('LOCALAPPDATA',raising=False)
    draft=tmp_path/'Offline Synthetic.pdf';draft.write_bytes(b'synthetic draft')
    check_legacy(draft)


@pytest.mark.parametrize('change',['template','font','python','engine','encoding','source'])
def test_modified_or_unavailable_inputs_are_not_accepted(change):
    from officialProfile import current_manifest,official_profile,snapshot_assets,OfficialRenderError
    original=current_manifest('template_certificate_no_line.jpg');changed=deepcopy(original)
    if change=='template':changed['baseline']['files']['template']['sha256']='f'*64
    elif change=='font':changed['baseline']['files']['arabic_bold']['sha256']='f'*64
    elif change=='python':changed['baseline']['engine']['python']='3.12.99'
    elif change=='engine':changed['baseline']['engine']['freetype']='different'
    elif change=='encoding':changed['encoding']['jpeg']='different'
    else:changed['official']['officialRenderer']['sha256']='f'*64
    assert official_profile(changed)!=official_profile(original)
    with pytest.raises(OfficialRenderError):snapshot_assets(changed)


def test_v2_original_identity_and_assets_remain_verifiable():
    from officialProfile import official_manifest,official_profile,snapshot_assets,ARCHIVE
    assets=official_manifest('template_certificate_no_line.jpg')
    assert assets['official']['officialProfile']['sha256']==ARCHIVE['officialProfile']
    assert assets['official']['officialRenderer']['sha256']==ARCHIVE['officialRenderer']
    profile=official_profile(assets)
    assert profile=='gdg-official-v2-9dfe619fd15b539480ad090a788c8e997d63a1dd2502316ff73d36c42ae36921'
    frozen=snapshot_assets(assets)
    assert frozen.profile==profile
    archive=Path(__file__).resolve().parents[1]/'rendering'/'official-v2'/'certificateEditor.source'
    assert frozen._blobs['renderer']==archive.read_bytes()


def test_version_one_intent_preflight_can_use_historical_v2_assets():
    from officialProfile import official_manifest,official_profile
    from renderPreflight import preflight_intent
    from reservationIntent import ReservationIntent
    from test_recovery_journal import intent

    original,_,_=intent()
    document=original.document
    assets=official_manifest('template_certificate_no_line.jpg')
    document['assets']=assets
    document['request']['items'][0]['render_profile']=official_profile(assets)
    historical=ReservationIntent.from_document(document)
    assert document['version']==1

    class Missing:
        def lookup_certificate(self, query):
            return {'found':False}

    preflight_intent(historical,Missing(),fence=lambda:None)
    assert historical.document==document


@pytest.mark.parametrize('failure',['modified_archive','missing_archive','modified_live_source'])
def test_historical_archive_and_live_source_changes_fail_closed(monkeypatch,failure):
    from officialProfile import official_manifest,snapshot_assets,OfficialRenderError
    assets=official_manifest('template_certificate_no_line.jpg')
    read=Path.read_bytes
    def changed(path):
        if path.name=='certificateEditor.source':
            if failure=='missing_archive':raise FileNotFoundError()
            if failure=='modified_archive':return b'modified source'
        if path.name=='certificateEditor.py' and failure=='modified_live_source':
            return read(path)+b'\nNAME_X_R = 0\n'
        return read(path)
    monkeypatch.setattr(Path,'read_bytes',changed)
    with pytest.raises(OfficialRenderError):official_manifest('template_certificate_no_line.jpg')
    with pytest.raises(OfficialRenderError):snapshot_assets(assets)


def test_compatibility_diagnostics_contain_no_paths_or_registry_identity():
    import json
    from officialProfile import diagnostics
    value=json.dumps(diagnostics())
    assert 'path' not in value.lower() and str(Path.home()) not in value
    assert 'token' not in value and 'email' not in value and 'project' not in value


def test_checkouts_crlf_lf_and_locations_have_equal_profiles_and_actual_pixels(tmp_path):
    import shutil,subprocess,sys,json
    repo=Path(__file__).resolve().parents[1];results=[]
    for name,newline in [('one',b'\n'),('two',b'\r\n'),('three',b'\n')]:
        root=tmp_path/name;root.mkdir()
        for source in ('officialProfile.py','officialProfileV3.py','officialRenderer.py','certificateEditor.py'):
            (root/source).write_bytes((repo/source).read_bytes().replace(b'\r\n',b'\n').replace(b'\n',newline))
        shutil.copytree(repo/'rendering',root/'rendering')
        for asset in ('template_certificate_no_line.jpg','Open_Sans/static/OpenSans-Bold.ttf','Open_Sans/static/OpenSans-Regular.ttf'):
            target=root/asset;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(repo/asset,target)
        code=f"""
import sys
sys.path.insert(1,{str(repo)!r})
from hashlib import sha256
import json
from pathlib import Path
import officialProfile as profile
from officialRenderer import compose_certificate
from renderPreflight import _frozen
from reservationIntent import asset_manifest

assert Path(profile.__file__).resolve().parent == Path.cwd()
template = 'template_certificate_no_line.jpg'
item = dict(code='GDG-2026-1234',name='Synthetic Recipient',display_title='Synthetic',display_date='2026-11-28')
history = profile.official_manifest(template)
assert _frozen(history['baseline']).profile == profile.official_profile(history)
assert _frozen(asset_manifest(template)).profile == profile.official_profile(history)
result = []
for assets in (history, profile.current_manifest(template)):
    with compose_certificate(item,profile.snapshot_assets(assets)) as image:
        result.append((profile.official_profile(assets),sha256(image.tobytes()).hexdigest()))
print(json.dumps(result))
"""
        results.append(json.loads(subprocess.check_output([sys.executable,'-B','-c',code],cwd=root,text=True,timeout=30)))
    assert results[0]==results[1]==results[2]


@pytest.mark.parametrize('kind',['journal','staging','corrupt','inaccessible'])
def test_missing_environment_cannot_hide_native_official_inventory(tmp_path,monkeypatch,kind):
    import legacyFilesystem as fs
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    native=tmp_path/'Local';base=native/'GDGoC-BME'/'CertificateGenerator';base.mkdir(parents=True)
    monkeypatch.setattr(fs,'native_data_root',lambda:native)
    if kind=='staging':(base/'staged').mkdir()
    else:(base/'recovery.sqlite3').write_bytes(b'invalid synthetic database')
    if kind=='inaccessible':
        exists=fs.exists_safely
        def denied(path):
            if Path(path)==base/'recovery.sqlite3':raise fs.FilesystemError()
            return exists(path)
        monkeypatch.setattr('legacyDistributionGuard.exists_safely',denied)
    monkeypatch.delenv('LOCALAPPDATA',raising=False)
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(draft)


def test_native_inventory_does_not_follow_environment_redirection(tmp_path,monkeypatch):
    import legacyFilesystem as fs
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    native=tmp_path/'Native';monkeypatch.setattr(fs,'native_data_root',lambda:native)
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'Elsewhere'))
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(draft)


@pytest.mark.parametrize('inventory',[False,True])
def test_unsupported_official_platform_allows_only_absent_inventory(tmp_path,monkeypatch,inventory):
    import legacyFilesystem as fs
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    monkeypatch.setattr(fs,'windows',lambda:False);monkeypatch.setattr(fs,'native_home',lambda:tmp_path)
    monkeypatch.delenv('LOCALAPPDATA',raising=False)
    if inventory:(tmp_path/'AppData'/'Local'/'GDGoC-BME'/'CertificateGenerator').mkdir(parents=True)
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    if inventory:
        with pytest.raises(LegacyGuardError):check_legacy(draft)
    else:check_legacy(draft)


def test_source_less_frozen_legacy_import_and_explicit_official_rejection(tmp_path):
    import subprocess,sys
    repo=Path(__file__).resolve().parents[1]
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    code=f"import sys;sys.path.insert(0,{str(repo)!r});sys.frozen=True;from pathlib import Path;p=Path.read_bytes;Path.read_bytes=lambda self: (_ for _ in ()).throw(FileNotFoundError()) if self.suffix=='.py' else p(self);from legacyDistributionGuard import check_legacy;check_legacy({str(draft)!r},journal_path={str(tmp_path/'absent.sqlite3')!r});import officialProfile as o;assert o.SOURCE_SHA is None;\ntry:o.current_manifest('template_certificate_no_line.jpg')\nexcept o.OfficialRenderError as e:assert e.code=='official_frozen_build_unavailable'\nelse:raise AssertionError('unverified frozen official mode enabled')"
    subprocess.run([sys.executable,'-B','-c',code],check=True,timeout=30)


@pytest.mark.parametrize('mode',['frozen','platform'])
def test_official_ui_gate_requires_verified_windows_source(monkeypatch,mode):
    import GUI
    messages=[];monkeypatch.setattr(GUI.messagebox,'showerror',lambda *a,**kw:messages.append(a))
    if mode=='frozen':monkeypatch.setattr(GUI.sys,'frozen',True,raising=False)
    else:monkeypatch.setattr(GUI.sys,'platform','linux')
    assert not GUI._official_source_available() and messages


def test_bundled_open_sans_does_not_replace_required_arabic_font():
    from PIL import ImageFont
    import certificateEditor as editor
    bundled=ImageFont.truetype(editor.regular_font_path,40);arial=ImageFont.truetype(editor.arabic_regular_font_path,40)
    assert bytes(bundled.getmask('\u0627'))==bytes(bundled.getmask('\U0010ffff'))
    assert bytes(arial.getmask('\u0627'))!=bytes(arial.getmask('\U0010ffff'))


def test_v2_regeneration_full_workflow_preserves_identity_timestamp_and_history(tmp_path,monkeypatch):
    import test_review_timestamps as fixture
    from officialProfile import official_manifest,official_profile
    from test_regeneration_preparation import lookup
    from distributionJournal import DistributionJournal
    original=lookup();assets=official_manifest('template_certificate_no_line.jpg')
    original['snapshot']['render_profile']=official_profile(assets)
    monkeypatch.setattr(fixture,'lookup',lambda:deepcopy(original))
    workflow,p,prepared,server,value=fixture.realistic_regeneration(tmp_path)
    result=workflow.start(p,prepared,csv_destination=tmp_path/'out')
    assert result.confirmation.confirmed
    journal=DistributionJournal(workflow.journal.path)
    op=journal.get(result.batch_id,workflow.auth.config.project_url,workflow.auth.lease().user_id)
    assert op.intent.assets['version']==2 and op.intent.assets==assets
    item=op.mapping['items'][0]
    assert item['render_profile']==original['snapshot']['render_profile']
    assert item['code']==original['code'] and item['certificate_id']==original['certificate_id']
    assert item['issued_at']==fixture.JSONB_TIME
    import csv
    with Path(result.confirmation.export.paths[0]).open(encoding='utf-8',newline='') as source:
        rows=list(csv.DictReader(source))
    assert rows[0]['issued_at']==fixture.LOOKUP_TIME
    assert workflow.resume(result.batch_id).confirmation.confirmed


def test_v2_regeneration_sealed_manifest_survives_lost_commit_response(tmp_path,monkeypatch):
    import test_review_timestamps as fixture
    from distributionJournal import DistributionJournal
    from issuanceWorkflow import IssuanceWorkflow,WorkflowError
    from officialProfile import official_manifest,official_profile
    from test_regeneration_preparation import lookup

    original=lookup()
    original['snapshot']['render_profile']=official_profile(official_manifest('template_certificate_no_line.jpg'))
    monkeypatch.setattr(fixture,'lookup',lambda:deepcopy(original))
    workflow,preparer,prepared,server,_=fixture.realistic_regeneration(tmp_path)
    server.commit_failure='timeout_after'
    with pytest.raises(WorkflowError) as failure:
        workflow.start(preparer,prepared,csv_destination=tmp_path/'out')
    assert failure.value.stage=='confirmation'
    batch=failure.value.batch_id
    journal=DistributionJournal(workflow.journal.path)
    identity=(workflow.auth.config.project_url,workflow.auth.lease().user_id)
    operation=journal.get(batch,*identity)
    issue=journal.get_issue(batch,*identity)
    assert issue.state=='commit_uncertain'
    assert issue.manifest==server.manifests[batch]==workflow.renderer.manifest(batch).manifest
    assert {a['format'] for a in issue.manifest['artifacts']}=={'jpg','pdf'}

    server.commit_failure=None
    restarted=IssuanceWorkflow(journal,workflow.auth,workflow.client,staging=workflow.renderer.staging)
    result=restarted.resume(batch,csv_destination=tmp_path/'out')
    assert result.confirmation.confirmed
    assert journal.get_issue(batch,*identity).manifest==issue.manifest
    assert journal.get(batch,*identity).intent==operation.intent
    item=operation.mapping['items'][0]
    assert item['code']==original['code'] and item['certificate_id']==original['certificate_id']
    assert item['issued_at']==fixture.JSONB_TIME
    assert sum(url.endswith('/commit') for _,url,_ in server.calls)==1


def test_archived_identity_is_not_upgraded_in_persisted_intent(tmp_path):
    from test_regeneration_preparation import lookup
    from officialProfile import official_manifest,official_profile
    from test_reservation_recovery import setup
    from regenerationPreparation import RegenerationPreparer
    from reservationIntent import build_official_intent,ReservationIntent
    c,j,_,server,auth,client=setup(tmp_path);original=lookup()
    original['snapshot']['render_profile']=official_profile(official_manifest('template_certificate_no_line.jpg'))
    p=RegenerationPreparer(auth,client);prepared=p.prepare_existing([original])
    intent=build_official_intent(p,prepared);encoded=intent._json
    assert ReservationIntent.from_document(intent.document)._json==encoded
    assert intent.request['items'][0]['render_profile'].startswith('gdg-official-v2-')


def test_unavailable_native_inventory_location_fails_closed(tmp_path,monkeypatch):
    import legacyFilesystem as fs
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    def unavailable():raise fs.FilesystemError('inventory_location_unavailable')
    monkeypatch.setattr(fs,'native_data_root',unavailable);monkeypatch.delenv('LOCALAPPDATA',raising=False)
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(draft)


def test_official_storage_policy_does_not_block_verified_empty_legacy_inventory(tmp_path,monkeypatch):
    import legacyFilesystem as fs
    import recoveryJournal
    from legacyDistributionGuard import check_legacy
    native=tmp_path/'Local';monkeypatch.setattr(fs,'native_data_root',lambda:native)
    monkeypatch.setenv('LOCALAPPDATA',str(native))
    def official_unavailable():raise recoveryJournal.JournalError('storage_unavailable')
    monkeypatch.setattr(recoveryJournal,'default_journal_path',official_unavailable)
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'synthetic')
    check_legacy(draft)


def test_native_inventory_survives_unset_environment_and_process_restart(tmp_path,monkeypatch):
    import shutil,subprocess,sys
    import legacyFilesystem as fs
    from test_official_distribution import distribution
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    gate,j,row,server,service=distribution(tmp_path/'original')
    source=Path(j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer).files[0]['path'])
    native=tmp_path/'Native';base=native/'GDGoC-BME'/'CertificateGenerator';base.mkdir(parents=True)
    shutil.copyfile(j.path,base/'recovery.sqlite3')
    from officialStaging import _native
    copied=tmp_path/'renamed-official.jpg';copied.write_bytes(Path(_native(source)).read_bytes())
    draft=tmp_path/'Offline.pdf';draft.write_bytes(b'ordinary synthetic draft')
    monkeypatch.setattr(fs,'native_data_root',lambda:native);monkeypatch.delenv('LOCALAPPDATA',raising=False)
    check_legacy(draft)
    with pytest.raises(LegacyGuardError):check_legacy(copied)
    repo=Path(__file__).resolve().parents[1]
    code=f"import sys,os;sys.path.insert(0,{str(repo)!r});from pathlib import Path;import legacyFilesystem as fs;fs.native_data_root=lambda:Path({str(native)!r});os.environ.pop('LOCALAPPDATA',None);from legacyDistributionGuard import check_legacy,LegacyGuardError;check_legacy({str(draft)!r});\ntry:check_legacy({str(copied)!r})\nexcept LegacyGuardError:pass\nelse:raise AssertionError('official copy bypassed after restart')"
    subprocess.run([sys.executable,'-B','-c',code],check=True,timeout=30)


def test_path_metadata_cannot_swap_verified_font_roles():
    from PIL import ImageChops
    from officialProfile import current_manifest,snapshot_assets
    from officialRenderer import compose_certificate
    from test_official_rendering import item
    assets=current_manifest('template_certificate_no_line.jpg');swapped=deepcopy(assets)
    bold=swapped['baseline']['files']['latin_bold'];regular=swapped['baseline']['files']['latin_regular']
    bold['path'],regular['path']=regular['path'],bold['path']
    first=compose_certificate(item(),snapshot_assets(assets))
    second=compose_certificate(item(),snapshot_assets(swapped))
    assert ImageChops.difference(first,second).getbbox() is None


def test_rendering_source_is_not_substituted_from_unrelated_directory(tmp_path,monkeypatch):
    import officialRenderer
    from officialProfile import current_manifest,OfficialRenderError
    other=tmp_path/'officialRenderer.py';other.write_bytes(Path(officialRenderer.__file__).read_bytes())
    monkeypatch.setattr(officialRenderer,'__file__',str(other))
    with pytest.raises(OfficialRenderError):current_manifest('template_certificate_no_line.jpg')


def test_windows_spec_packages_the_offline_assets():
    import runpy

    spec = Path(__file__).resolve().parents[1] / 'GDG Certificate Generator.spec'
    analysis_options = {}

    def analysis(*args, **kwargs):
        from types import SimpleNamespace
        analysis_options.update(kwargs)
        return SimpleNamespace(pure=[], scripts=[], binaries=[], datas=kwargs['datas'])

    runpy.run_path(str(spec), init_globals={
        'Analysis': analysis,
        'PYZ': lambda *args: None,
        'EXE': lambda *args, **kwargs: None,
    })
    assert set(analysis_options['datas']) == {
        ('logo.png', '.'),
        ('template_certificate_no_line.jpg', '.'),
        ('Open_Sans/static/OpenSans-Bold.ttf', 'Open_Sans/static'),
        ('Open_Sans/static/OpenSans-Regular.ttf', 'Open_Sans/static'),
        ('Open_Sans/OFL.txt', 'Open_Sans'),
    }


