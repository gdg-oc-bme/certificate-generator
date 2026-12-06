from copy import deepcopy
from dataclasses import replace
import sqlite3
import pytest
from distributionJournal import DistributionJournal
from recoveryJournal import RecoveryJournal,JournalError,_SCHEMA_V1
from issuanceJournal import IssuanceJournal
from test_recovery_journal import intent


def documents():
    return ({'project':'https://example.test','issuer':'11111111-1111-4111-8111-111111111111',
        'channel':'gmail','certificate_id':'22222222-2222-4222-8222-222222222222',
        'code_id':'33333333-3333-4333-8333-333333333333','recipient':'a'*64,'sender':'b'*64,
        'artifact':'c'*64,'format':'pdf','destination':'d'*64},
        {'batch_id':'44444444-4444-4444-8444-444444444444','item_id':'55555555-5555-4555-8555-555555555555','payload_sha256':'e'*64})


@pytest.mark.parametrize('version',[1,2,3])
def test_schema_four_preserves_previous_reservation_history(version,tmp_path):
    original=RecoveryJournal(tmp_path/'original.sqlite3');value,_,_=intent();row=original.record(value)
    with sqlite3.connect(original.path) as db:
        operation=db.execute('SELECT * FROM operations').fetchone();events=db.execute('SELECT * FROM transitions').fetchall()
    path=tmp_path/'upgrade.sqlite3'
    with sqlite3.connect(path) as db:
        for sql in _SCHEMA_V1:db.execute(sql)
        db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?)',operation)
        db.executemany('INSERT INTO transitions VALUES (?,?,?,?,?,?,?,?)',events);db.execute('PRAGMA user_version=1')
    if version>=2:RecoveryJournal(path)
    if version>=3:IssuanceJournal(path)
    upgraded=DistributionJournal(path)
    assert upgraded.get(value.batch_id,value.project,value.issuer)==row
    assert upgraded.history(value.batch_id,value.project,value.issuer)==original.history(value.batch_id,value.project,value.issuer)
    assert RecoveryJournal(path).get(value.batch_id,value.project,value.issuer)==row
    with sqlite3.connect(path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==4


def test_schema_four_migration_failure_rolls_back(tmp_path,monkeypatch):
    import distributionJournal
    j=IssuanceJournal(tmp_path/'journal.sqlite3')
    monkeypatch.setattr(distributionJournal,'DISTRIBUTION_SCHEMA',distributionJournal.DISTRIBUTION_SCHEMA+['INVALID SQL'])
    with pytest.raises(JournalError):DistributionJournal(j.path)
    with sqlite3.connect(j.path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==3
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='outbound'").fetchone()


def test_outbound_lock_and_invalid_record_fail_closed(tmp_path):
    j=DistributionJournal(tmp_path/'journal.sqlite3',timeout=.02);document,operation=documents()
    with sqlite3.connect(j.path) as db:
        db.execute('BEGIN IMMEDIATE')
        with pytest.raises(JournalError):j.begin_outbound(document,operation)
        db.rollback()
    record=j.begin_outbound(document,operation)
    with sqlite3.connect(j.path) as db:db.execute("UPDATE outbound SET state='PRIVATE INVALID'")
    with pytest.raises(JournalError) as caught:j.outbound(document)
    assert 'PRIVATE' not in str(caught.value)


def test_attempts_do_not_store_raw_credentials_or_recipient_email(tmp_path):
    j=DistributionJournal(tmp_path/'journal.sqlite3');document,operation=documents()
    record=j.begin_outbound(document,operation);j.finish_outbound(record,'uncertain')
    data=j.path.read_bytes()
    for secret in (b'synthetic-access',b'synthetic-refresh',b'synthetic-password',b'recipient@example.com'):assert secret not in data
    assert 'recipient' not in repr(record) and 'example.test' not in repr(record)
