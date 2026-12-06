import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from reservationIntent import build_intent, IntentError, verify_assets, ReservationIntent
from recoveryJournal import RecoveryJournal, JournalError
from test_participant_preparation import preparer


def intent():
    p, auth, client, _ = preparer()
    prepared = p.prepare_single('Synthetic Recipient', 'synthetic@example.test')
    return build_intent(p, prepared), auth, client


def journal(tmp_path):
    return RecoveryJournal(tmp_path / 'journal' / 'recovery.sqlite3')


def test_intent_real_fingerprints_and_exact_request():
    item, _, _ = intent()
    data = item.document
    request = item.request
    assert set(request) == {'event_id', 'formats', 'items'}
    assert request['items'][0]['email'] == 'synthetic@example.test'
    assert request['items'][0]['source_row'] is None
    assert len(request['items'][0]['client_item_id']) == 36
    assert item.batch_id != request['items'][0]['client_item_id']
    assert request['items'][0]['render_profile'].startswith('gdg-assets-v1-')
    assert verify_assets(item.assets) is None
    import hashlib
    template = Path(item.assets['files']['template']['path'])
    assert request['items'][0]['template_sha256'] == hashlib.sha256(template.read_bytes()).hexdigest()
    request['items'][0]['email'] = 'changed@example.test'
    assert item.request['items'][0]['email'] == 'synthetic@example.test'
    assert ReservationIntent.from_document(data) == item


def test_stale_preparation_missing_template_and_asset_change(tmp_path):
    p, _, _, _ = preparer()
    prepared = p.prepare_single('Synthetic', 'a@example.test', template_key='missing-template.jpg')
    with pytest.raises(IntentError):
        build_intent(p, prepared)
    prepared = p.prepare_single('Synthetic', 'a@example.test')
    p.invalidate()
    with pytest.raises(ValueError):
        build_intent(p, prepared)
    item, _, _ = intent()
    manifest = item.assets
    target = tmp_path / 'synthetic-asset'
    target.write_bytes(b'changed')
    manifest['files']['template']['path'] = str(target)
    with pytest.raises(IntentError):
        verify_assets(manifest)


def test_create_restart_immutable_and_credential_exclusion(tmp_path):
    item, _, _ = intent()
    j = journal(tmp_path)
    first = j.record(item)
    assert first.state == 'prepared' and first.revision == 0
    assert j.record(item) == first
    restarted = RecoveryJournal(j.path)
    restored = restarted.get(item.batch_id, item.project, item.issuer)
    assert restored.intent == item
    assert restarted.unfinished(item.project, item.issuer)[0].intent == item
    assert not restarted.unfinished(item.project, '99999999-9999-4999-8999-999999999999')
    with pytest.raises(JournalError):
        restarted.get(item.batch_id, item.project, '99999999-9999-4999-8999-999999999999')
    data = item.document
    data['request']['items'][0]['name'] = 'Changed'
    with pytest.raises(JournalError):
        j.record(ReservationIntent.from_document(data))
    text = j.path.read_bytes()
    assert b'synthetic-access' not in text and b'synthetic-refresh' not in text
    assert b'synthetic-password' not in text


def test_schema_and_database_corruption_fail_closed(tmp_path):
    path = tmp_path / 'damaged.sqlite3'
    path.write_bytes(b'not sqlite PRIVATE')
    before = path.read_bytes()
    with pytest.raises(JournalError) as caught:
        RecoveryJournal(path)
    assert 'PRIVATE' not in str(caught.value) and path.read_bytes() == before
    j = journal(tmp_path)
    with sqlite3.connect(j.path) as db:
        db.execute('PRAGMA user_version=999')
    with pytest.raises(JournalError):
        RecoveryJournal(j.path)


def test_cas_transitions_lock_and_restart_dispatch(tmp_path):
    item, _, _ = intent()
    j = journal(tmp_path)
    row = j.record(item)
    other = RecoveryJournal(j.path, timeout=0.05)
    next_row = j.transition(row, 'reserve_dispatching', 'dispatch')
    assert next_row.revision == 1
    with pytest.raises(JournalError):
        other.transition(row, 'reserve_dispatching', 'dispatch')
    assert other.get(item.batch_id, item.project, item.issuer).state == 'reserve_dispatching'
    with pytest.raises(JournalError):
        j.transition(next_row, 'prepared', 'created')
    db = sqlite3.connect(j.path)
    db.execute('BEGIN IMMEDIATE')
    try:
        with pytest.raises(JournalError):
            other.transition(next_row, 'reserve_uncertain', 'uncertain')
    finally:
        db.rollback(); db.close()
    assert j.get(item.batch_id, item.project, item.issuer).state == 'reserve_dispatching'


def test_invalid_record_and_credential_fields_rejected(tmp_path):
    item, _, _ = intent()
    data = item.document
    data['request']['password'] = 'PRIVATE'
    with pytest.raises(IntentError):
        ReservationIntent.from_document(data)
    j = journal(tmp_path)
    j.record(item)
    with sqlite3.connect(j.path) as db:
        db.execute("UPDATE operations SET state='blocked', revision=8")
    with pytest.raises(JournalError):
        j.get(item.batch_id, item.project, item.issuer)


def test_storage_in_repository_is_rejected():
    with pytest.raises(JournalError):
        RecoveryJournal(Path(__file__).resolve().parents[1] / 'should-not-be-created.sqlite3')


@pytest.mark.parametrize('changes', [lambda d:d.update(version=True),
    lambda d:d['assets'].update(version=True),
    lambda d:d['request'].update(formats=['png']),
    lambda d:d['request']['items'][0].update(client_item_id='bad'),
    lambda d:d['request']['items'][0].update(template_sha256='0'*64)])
def test_invalid_intent_documents(changes):
    data = intent()[0].document
    changes(data)
    with pytest.raises(IntentError): ReservationIntent.from_document(data)


def test_schema_trigger_tampering_and_existing_empty_file(tmp_path):
    empty = tmp_path / 'empty.sqlite3'; empty.touch()
    with pytest.raises(JournalError): RecoveryJournal(empty)
    j=journal(tmp_path)
    with sqlite3.connect(j.path) as db:
        db.execute('DROP TRIGGER immutable_intent')
    with pytest.raises(JournalError): RecoveryJournal(j.path)


def test_default_location_is_local_and_injectable(monkeypatch,tmp_path):
    from recoveryJournal import default_journal_path
    monkeypatch.delenv('LOCALAPPDATA',raising=False)
    with pytest.raises(JournalError): default_journal_path()
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    import legacyFilesystem
    monkeypatch.setattr(legacyFilesystem,'native_data_root',lambda:tmp_path/'AppData'/'Local')
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path / 'AppData' / 'Local'))
    assert default_journal_path().name=='recovery.sqlite3'
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path / 'OneDrive'))
    with pytest.raises(JournalError): default_journal_path()


def test_missing_package_metadata_is_safe(monkeypatch):
    import reservationIntent
    def missing(name): raise ValueError('PRIVATE')
    monkeypatch.setattr(reservationIntent,'version',missing)
    p,_,_,_=preparer(); prepared=p.prepare_single('Synthetic','a@example.test')
    with pytest.raises(IntentError) as caught: build_intent(p,prepared)
    assert 'PRIVATE' not in str(caught.value)


def test_final_wire_size_limit_and_unique_stable_items():
    item,_,_=intent()
    data=item.document
    original=data['request']['items'][0]
    from uuid import uuid4
    data['request']['items']=[{**original,'client_item_id':str(uuid4()),'email':f'p{i}@example.test',
        'name':'أ'*1000,'display_title':'أ'*1000} for i in range(500)]
    with pytest.raises(IntentError): ReservationIntent.from_document(data)


@pytest.mark.parametrize('after_commit',[False,True])
def test_real_transaction_commit_failure_preserves_recoverable_state(tmp_path,monkeypatch,after_commit):
    j=journal(tmp_path); item,_,_=intent(); row=j.record(item)
    class Fault(sqlite3.Connection):
        def commit(self):
            if after_commit: super().commit()
            raise sqlite3.OperationalError('PRIVATE COMMIT FAILURE')
    def connect():
        db=sqlite3.connect(j.path,isolation_level=None,factory=Fault)
        db.row_factory=sqlite3.Row
        return db
    monkeypatch.setattr(j,'_connect',connect)
    with pytest.raises(JournalError) as caught: j.transition(row,'reserve_dispatching','dispatch')
    assert 'PRIVATE' not in str(caught.value)
    loaded=RecoveryJournal(j.path).get(item.batch_id,item.project,item.issuer)
    assert loaded.state==('reserve_dispatching' if after_commit else 'prepared')


def test_corrupt_selected_template_blocks_intent(tmp_path,monkeypatch):
    import certificateEditor
    bad=tmp_path/'bad.jpg'; bad.write_bytes(b'not an image')
    monkeypatch.setattr(certificateEditor,'resource_path',lambda _:bad)
    p,_,_,_=preparer(); prepared=p.prepare_single('Synthetic','a@example.test')
    with pytest.raises(IntentError): build_intent(p,prepared)
