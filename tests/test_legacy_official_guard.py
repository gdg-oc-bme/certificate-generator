from pathlib import Path
import pytest
from test_official_distribution import distribution
from officialStaging import _native


@pytest.mark.parametrize('kind',['stage','parent','descendant','published','code','copy'])
def test_persistent_legacy_guard_rejects_known_official_files_without_issuer_pii(tmp_path,kind):
    from legacyDistributionGuard import LegacyGuardError,check_legacy
    gate,j,row,server,service=distribution(tmp_path)
    issue=j.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    staged=Path(issue.files[0]['path'])
    receipts=j.deliveries(row.intent.project,row.intent.issuer,row.intent.batch_id)
    published=Path(next(r.key[-1] for r in receipts if r.key[3]=='publication'))
    if kind=='stage':target=staged.parent
    elif kind=='parent':target=staged.parents[3]
    elif kind=='descendant':target=staged
    elif kind=='published':target=published
    elif kind=='code':target=tmp_path/'GDG-2099-1234.pdf';target.write_bytes(b'unknown')
    else:target=tmp_path/'renamed-copy.jpg';target.write_bytes(Path(_native(staged)).read_bytes())
    with pytest.raises(LegacyGuardError):check_legacy(target,journal_path=j.path)


def test_legitimate_offline_files_and_missing_configuration_remain_usable(tmp_path):
    from legacyDistributionGuard import check_legacy
    personal=tmp_path/'Offline Synthetic.pdf';personal.write_bytes(b'offline draft')
    check_legacy(personal,journal_path=tmp_path/'absent.sqlite3')
    check_legacy(tmp_path,journal_path=tmp_path/'absent.sqlite3')


def test_offline_gmail_preview_accepts_oauth_only_profile(tmp_path, monkeypatch, isolated_operational_storage):
    import GUI
    from certificateDistribution import match_certificates_to_recipients, read_recipients_from_file

    oauth = isolated_operational_storage / 'GDGoC-BME' / 'CertificateGenerator' / 'GoogleOAuth'
    (oauth / 'config').mkdir(parents=True)
    (oauth / 'config' / 'client_secret.json').write_text('{}', encoding='utf-8')
    participants = tmp_path / 'participants.csv'
    participants.write_text('First Name,Last Name,Email,Checkin Date (UTC)\n'
                            'Synthetic,Gmail Test,synthetic@example.test,2026-12-06\n', encoding='utf-8')
    folder = tmp_path / 'SYNTHETIC - Gmail Acceptance Test - 2026-12-06'
    folder.mkdir()
    certificate = folder / 'Synthetic Gmail Test.pdf'
    certificate.write_bytes(b'%PDF-synthetic')
    warnings = []
    monkeypatch.setattr(GUI.messagebox, 'showerror', lambda title, *args, **kwargs: warnings.append(title))

    assert GUI._allow_distribution(str(folder)), warnings
    recipients, _ = read_recipients_from_file(str(participants), checked_in_only=True)
    matches, report = match_certificates_to_recipients(recipients, str(folder))
    assert report['matched_count'] == 1
    assert Path(matches[0]['certificate_path']) == certificate


@pytest.mark.parametrize('entry', ['staged', 'recovery.sqlite3-journal', 'unrecognized', 'empty', 'oauth is file'])
def test_missing_native_inventory_fails_closed_with_unverified_profile(tmp_path, isolated_operational_storage, entry):
    from legacyDistributionGuard import LegacyGuardError, check_legacy

    profile = isolated_operational_storage / 'GDGoC-BME' / 'CertificateGenerator'
    profile.mkdir(parents=True)
    if entry == 'oauth is file':
        (profile / 'GoogleOAuth').touch()
    elif entry != 'empty':
        (profile / 'GoogleOAuth').mkdir()
        (profile / entry).mkdir()
    draft = tmp_path / 'draft.pdf'
    draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):
        check_legacy(draft)


def test_missing_native_inventory_after_official_initialization_fails_closed(tmp_path, isolated_operational_storage):
    from legacyDistributionGuard import LegacyGuardError, check_legacy
    from recoveryJournal import RecoveryJournal

    journal = RecoveryJournal()
    (journal.path.parent / 'GoogleOAuth').mkdir()
    draft = tmp_path / 'draft.pdf'
    draft.write_bytes(b'synthetic')
    check_legacy(draft)
    journal.path.unlink()
    with pytest.raises(LegacyGuardError):
        check_legacy(draft)


def test_oauth_only_profile_junction_fails_closed(tmp_path, isolated_operational_storage):
    import subprocess
    from legacyDistributionGuard import LegacyGuardError, check_legacy

    parent = isolated_operational_storage / 'GDGoC-BME' / 'CertificateGenerator'
    parent.mkdir(parents=True)
    target = tmp_path / 'oauth-destination'
    target.mkdir()
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(parent / 'GoogleOAuth'), str(target)],
                   check=True, capture_output=True)
    draft = tmp_path / 'draft.pdf'
    draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):
        check_legacy(draft)


def test_direct_legacy_helpers_block_official_code_before_google_auth(tmp_path,monkeypatch):
    import certificateDistribution as cd,driveUpload as du
    path=tmp_path/'GDG-2099-1234.pdf';path.write_bytes(b'synthetic')
    def forbidden(*args,**kwargs):pytest.fail('Google authentication attempted')
    monkeypatch.setattr(cd,'get_gmail_service',forbidden);monkeypatch.setattr(du,'Authenticate',forbidden)
    with pytest.raises(ValueError):cd.send_matched_certificates([{'status':'matched','certificate_path':str(path),'email':'a@example.com'}],'S','B','','')
    with pytest.raises(ValueError):cd.send_email_with_attachment(object(),'a@example.com','S','B',str(path))
    with pytest.raises(ValueError):du.Upload(str(path),'Folder')


def test_legacy_aliases_and_hardlinks_are_rejected(tmp_path):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    import os,subprocess
    target=tmp_path/'target';target.mkdir();source=target/'Draft.pdf';source.write_bytes(b'synthetic')
    link=tmp_path/'junction'
    subprocess.run(['cmd','/c','mklink','/J',str(link),str(target)],check=True,capture_output=True)
    with pytest.raises(LegacyGuardError):check_legacy(link,journal_path=tmp_path/'absent.sqlite3')
    os.link(source,tmp_path/'hardlink.pdf')
    with pytest.raises(LegacyGuardError):check_legacy(source,journal_path=tmp_path/'absent.sqlite3')


def test_guard_uses_metadata_only_and_survives_new_process_objects(tmp_path,monkeypatch):
    from legacyDistributionGuard import _inventory,check_legacy,LegacyGuardError
    import sqlite3
    gate,j,row,server,service=distribution(tmp_path);statements=[];connect=sqlite3.connect
    def trace(*args,**kwargs):
        db=connect(*args,**kwargs);db.set_trace_callback(statements.append);return db
    monkeypatch.setattr(sqlite3,'connect',trace)
    roots,files=_inventory(j.path)
    projected=[s for s in statements if s.upper().startswith('SELECT')]
    assert not any('FROM operations' in s or 'FROM issuance_intents' in s for s in projected)
    assert all('email' not in s.lower() and 'participant' not in s.lower() for s in projected)
    with pytest.raises(LegacyGuardError):check_legacy(roots[0],journal_path=j.path)


def test_corrupt_persistent_inventory_does_not_allow_legacy_delivery(tmp_path):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    path=tmp_path/'corrupt.sqlite3';path.write_bytes(b'PRIVATE not sqlite')
    draft=tmp_path/'Draft.pdf';draft.write_bytes(b'draft')
    with pytest.raises(LegacyGuardError):check_legacy(draft,journal_path=path)
    assert path.read_bytes()==b'PRIVATE not sqlite'


@pytest.mark.parametrize('name',['NUL.pdf','Draft.pdf:stream'])
def test_legacy_windows_device_and_stream_aliases_fail_before_file_access(tmp_path,name):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    with pytest.raises(LegacyGuardError):check_legacy(tmp_path/name,journal_path=tmp_path/'absent.sqlite3')


def test_unavailable_inventory_location_does_not_silently_disable_guard(tmp_path,monkeypatch):
    from legacyDistributionGuard import check_legacy,LegacyGuardError
    import legacyFilesystem
    def unavailable():raise legacyFilesystem.FilesystemError('inventory_location_unavailable')
    monkeypatch.setattr(legacyFilesystem,'native_data_root',unavailable)
    draft=tmp_path/'Draft.pdf';draft.write_bytes(b'synthetic')
    with pytest.raises(LegacyGuardError):check_legacy(draft)


def test_nonrecursive_gmail_selection_allows_parent_but_drive_blocks_before_traversal(
    tmp_path,monkeypatch,isolated_operational_storage
):
    import shutil
    import certificateDistribution as gmail
    import driveUpload as drive
    from legacyDistributionGuard import LegacyGuardError

    _,journal,_,_,_=distribution(tmp_path/'original')
    native=isolated_operational_storage/'GDGoC-BME'/'CertificateGenerator'
    native.mkdir(parents=True)
    shutil.copyfile(journal.path,native/'recovery.sqlite3')
    parent=tmp_path/'original'/'published'
    draft=parent/'draft.pdf'
    draft.write_bytes(b'synthetic legacy attachment')
    assert gmail.find_certificate_files(str(parent))==[draft]
    monkeypatch.setattr(drive,'Authenticate',lambda:pytest.fail('Drive authenticated'))
    with pytest.raises(LegacyGuardError):
        drive.Upload(str(parent),'Synthetic')


def test_bulk_gmail_checks_inventory_integrity_once_when_unchanged(tmp_path,monkeypatch):
    import sqlite3
    from unittest.mock import MagicMock
    import certificateDistribution as gmail
    from recoveryJournal import RecoveryJournal

    RecoveryJournal()
    checks=[]
    connect=sqlite3.connect
    def trace(*args,**kwargs):
        db=connect(*args,**kwargs)
        db.set_trace_callback(lambda sql:checks.append(sql) if sql=='PRAGMA quick_check' else None)
        return db
    monkeypatch.setattr(sqlite3,'connect',trace)
    service=MagicMock()
    service.users.return_value.messages.return_value.send.return_value.execute.return_value={'id':'synthetic'}
    monkeypatch.setattr(gmail,'get_gmail_service',lambda **kwargs:service)
    rows=[]
    for index in range(3):
        draft=tmp_path/f'draft-{index}.pdf'
        draft.write_bytes(b'synthetic legacy attachment')
        rows.append({'status':'matched','certificate_path':str(draft),'email':'a@example.test'})
    _,report=gmail.send_matched_certificates(rows,'Subject','Body','','')
    assert report['sent_count']==3
    assert checks==['PRAGMA quick_check']


def test_bulk_gmail_allows_journal_write_and_rechecks_new_publication_before_send(
    tmp_path,monkeypatch,isolated_operational_storage
):
    import shutil
    from unittest.mock import MagicMock
    import certificateDistribution as gmail
    from distributionJournal import DistributionJournal

    _,journal,row,_,_=distribution(tmp_path/'original')
    native=isolated_operational_storage/'GDGoC-BME'/'CertificateGenerator'
    native.mkdir(parents=True)
    shutil.copyfile(journal.path,native/'recovery.sqlite3')
    writer=DistributionJournal(native/'recovery.sqlite3')
    receipt=next(r for r in writer.deliveries(row.intent.project,row.intent.issuer,row.intent.batch_id)
                 if r.key[3]=='publication')
    directory=tmp_path/'new-publication'
    directory.mkdir()
    draft=directory/'draft.pdf'
    draft.write_bytes(b'synthetic legacy attachment')
    service=MagicMock()
    def write_during_operation(**kwargs):
        with pytest.raises(PermissionError):
            writer.path.rename(native/'replaced.sqlite3')
        writer.begin_receipt(*receipt.key[:4],str(directory/Path(receipt.key[-1]).name),receipt.document,True)
        return service
    monkeypatch.setattr(gmail,'get_gmail_service',write_during_operation)
    _,report=gmail.send_matched_certificates(
        [{'status':'matched','certificate_path':str(draft),'email':'a@example.test'}],
        'Subject','Body','','')
    assert report['failed_count']==1 and report['sent_count']==0
    assert 'official distribution workflow' in report['first_error']
    service.users.assert_not_called()


def test_direct_gmail_missing_official_code_cannot_bypass_guard(tmp_path):
    from unittest.mock import MagicMock
    from certificateDistribution import send_email_with_attachment
    from legacyDistributionGuard import LegacyGuardError

    service=MagicMock()
    with pytest.raises(LegacyGuardError):
        send_email_with_attachment(service,'a@example.test','Subject','Body',str(tmp_path/'GDG-2026-1234.pdf'))
    service.users.assert_not_called()
