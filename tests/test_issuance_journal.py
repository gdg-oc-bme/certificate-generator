import sqlite3
from copy import deepcopy

import pytest

from issuanceJournal import IssuanceJournal
from recoveryJournal import RecoveryJournal,JournalError
from test_official_pipeline import reserved


def sealed(tmp_path):
    renderer,row,c,server=reserved(tmp_path,format='JPG')
    renderer.render(row.intent.batch_id)
    ledger=IssuanceJournal(renderer.journal.path)
    with renderer.verified_manifest(row.intent.batch_id) as result:
        run=renderer.journal.latest_render(row)
        issue=ledger.seal(row,run,result.manifest,result.artifacts,
            {'csv_destination':str(tmp_path/'csv'),'publication_destination':None})
    return ledger,issue,renderer,row,server


def test_opt_in_schema_three_preserves_schema_two_records(tmp_path):
    ledger,issue,renderer,row,_=sealed(tmp_path)
    with sqlite3.connect(ledger.path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==3
    assert RecoveryJournal(ledger.path).get(row.intent.batch_id,row.intent.project,row.intent.issuer)==row
    assert ledger.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==issue
    assert issue.state=='commit_intent'


def test_manifest_immutable_and_revision_guard(tmp_path):
    ledger,issue,renderer,row,_=sealed(tmp_path)
    changed=issue.manifest;changed['artifacts'][0]['byte_count']+=1
    with pytest.raises(JournalError):
        ledger.seal(row,renderer.journal.latest_render(row),changed,issue.files,issue.plan)
    dispatched=ledger.update_issue(issue,'commit_dispatching','dispatch')
    with pytest.raises(JournalError):ledger.update_issue(issue,'commit_dispatching','dispatch')
    assert dispatched.state=='commit_dispatching'
    with pytest.raises(JournalError):renderer.render(row.intent.batch_id,new_attempt=True)


def test_receipt_persistence_and_identity_collision(tmp_path):
    ledger,issue,_,row,_=sealed(tmp_path)
    receipt=ledger.begin_receipt(row.intent.project,row.intent.issuer,row.intent.batch_id,'export',str(tmp_path/'sample.csv'),
        {'sha256':'a'*64,'byte_count':123,'commit_hash':'b'*64},True)
    done=ledger.update_receipt(receipt,'complete')
    assert ledger.receipt(*done.key)==done
    with pytest.raises(JournalError):ledger.update_receipt(receipt,'failed')
    with pytest.raises(JournalError):
        ledger.begin_receipt(*done.key,{'sha256':'c'*64,'byte_count':123,'commit_hash':'b'*64},True)


def test_schema_one_to_three_preserves_intent_and_history(tmp_path):
    from recoveryJournal import _SCHEMA_V1
    from test_recovery_journal import intent
    original=RecoveryJournal(tmp_path/'original.sqlite3');document,_,_=intent();row=original.record(document)
    history=original.history(document.batch_id,document.project,document.issuer)
    with sqlite3.connect(original.path) as db:
        operation=db.execute('SELECT * FROM operations').fetchone()
        events=db.execute('SELECT * FROM transitions').fetchall()
    legacy=tmp_path/'legacy.sqlite3'
    with sqlite3.connect(legacy) as db:
        for sql in _SCHEMA_V1:db.execute(sql)
        db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?)',operation)
        db.executemany('INSERT INTO transitions VALUES (?,?,?,?,?,?,?,?)',events)
        db.execute('PRAGMA user_version=1')
    upgraded=IssuanceJournal(legacy)
    assert upgraded.get(document.batch_id,document.project,document.issuer)==row
    assert upgraded.history(document.batch_id,document.project,document.issuer)==history
    with sqlite3.connect(legacy) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==3


def test_migration_failure_rolls_back_without_replacing_schema_two(tmp_path,monkeypatch):
    import issuanceJournal
    j=RecoveryJournal(tmp_path/'legacy.sqlite3')
    monkeypatch.setattr(issuanceJournal,'ISSUANCE_SCHEMA',issuanceJournal.ISSUANCE_SCHEMA+['INVALID SQL'])
    with pytest.raises(JournalError):IssuanceJournal(j.path)
    with sqlite3.connect(j.path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==2
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='issuance_intents'").fetchone()


def test_commit_write_lock_fails_before_dispatch_and_preserves_record(tmp_path):
    ledger,issue,_,row,_=sealed(tmp_path)
    other=IssuanceJournal(ledger.path,timeout=.02)
    with sqlite3.connect(ledger.path) as db:
        db.execute('BEGIN IMMEDIATE')
        with pytest.raises(JournalError):other.update_issue(issue,'commit_dispatching','dispatch')
        db.rollback()
    assert ledger.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)==issue


def test_commit_record_corruption_is_not_replaced(tmp_path):
    ledger,issue,_,row,_=sealed(tmp_path)
    with sqlite3.connect(ledger.path) as db:
        db.execute('DROP TRIGGER immutable_issuance_intent')
        db.execute("UPDATE issuance_intents SET document='PRIVATE INVALID'")
    with pytest.raises(JournalError) as caught:ledger.get_issue(row.intent.batch_id,row.intent.project,row.intent.issuer)
    assert 'PRIVATE' not in str(caught.value)
    with sqlite3.connect(ledger.path) as db:
        assert db.execute('SELECT document FROM issuance_intents').fetchone()[0]=='PRIVATE INVALID'


def test_persisted_manifest_prevents_conflicting_reservation_mutations(tmp_path):
    ledger,issue,renderer,row,_=sealed(tmp_path)
    with pytest.raises(JournalError):ledger.transition(row,'abandon_pending','abandon')
    assert ledger.get(row.intent.batch_id,row.intent.project,row.intent.issuer)==row


def test_commit_representations_and_disk_exclude_credentials(tmp_path):
    ledger,issue,renderer,row,_=sealed(tmp_path)
    for secret in ('synthetic-access','synthetic-refresh','synthetic-password'):
        assert secret.encode() not in ledger.path.read_bytes()
        assert secret not in repr(issue)
    assert 'Synthetic Recipient' not in repr(issue)
