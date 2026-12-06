import os
import sqlite3
import subprocess
from uuid import uuid4

import pytest

from officialStaging import ArtifactStaging, guarded_directory, pinned_file, batch_lock, _native
from officialProfile import OfficialRenderError
from recoveryJournal import RecoveryJournal, _SCHEMA_V1
from test_recovery_journal import intent


def test_windows_non_overwrite_and_pinned_paths(tmp_path):
    value,_,_=intent()
    staging=ArtifactStaging(tmp_path/'stage')
    with staging.attempt(value,str(uuid4()),create=True) as directory:
        final=staging.write(directory,'GDG-2026-0000.jpg',b'synthetic')
        with pytest.raises(OfficialRenderError): staging.write(directory,'GDG-2026-0000.jpg',b'changed')
        from pathlib import Path
        assert Path(_native(final)).read_bytes()==b'synthetic'
        with pinned_file(final):
            with pytest.raises(PermissionError): Path(_native(final)).write_bytes(b'modified')
        with pytest.raises(PermissionError): os.rename(_native(directory),_native(directory.with_name('moved')))


@pytest.mark.parametrize('filename',['../outside.jpg','GDG-2026-0000.jpg:stream','CON','bad.pdf'])
def test_filename_traversal_rejected(tmp_path,filename):
    value,_,_=intent(); staging=ArtifactStaging(tmp_path/'stage')
    with staging.attempt(value,str(uuid4()),create=True) as directory:
        with pytest.raises(OfficialRenderError): staging.write(directory,filename,b'data')


def test_junction_and_hardlink_rejected(tmp_path):
    target=tmp_path/'target'; target.mkdir()
    junction=tmp_path/'junction'
    result=subprocess.run(['cmd','/c','mklink','/J',str(junction),str(target)],capture_output=True)
    assert result.returncode==0
    with pytest.raises(OfficialRenderError):
        with guarded_directory(junction,create=True): pytest.fail('junction allowed')
    source=target/'source';source.write_bytes(b'synthetic')
    link=target/'hardlink';os.link(source,link)
    with guarded_directory(target):
        with pytest.raises(OfficialRenderError):
            with pinned_file(link): pytest.fail('hardlink allowed')


def test_per_batch_process_lock_is_released_without_deleting_file(tmp_path):
    journal=RecoveryJournal(tmp_path/'journal.sqlite3'); batch=str(uuid4())
    with batch_lock(journal,batch):
        with pytest.raises(OfficialRenderError,match='render_busy'):
            with batch_lock(journal,batch): pytest.fail('second lock')
    with batch_lock(journal,batch): pass


def test_schema_one_migrates_transactionally_without_rewriting_history(tmp_path):
    path=tmp_path/'legacy.sqlite3'
    with sqlite3.connect(path) as db:
        for sql in _SCHEMA_V1: db.execute(sql)
        db.execute('PRAGMA user_version=1')
    journal=RecoveryJournal(path)
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==2
        assert db.execute('SELECT count(*) FROM render_runs').fetchone()[0]==0
    value,_,_=intent(); first=journal.record(value)
    assert RecoveryJournal(path).get(value.batch_id,value.project,value.issuer)==first


def test_migration_preserves_populated_legacy_intent_and_history(tmp_path):
    value,_,_=intent();current=RecoveryJournal(tmp_path/'current.sqlite3');row=current.record(value)
    with sqlite3.connect(current.path) as db:
        operation=db.execute('SELECT * FROM operations').fetchone()
        events=db.execute('SELECT * FROM transitions').fetchall()
    path=tmp_path/'legacy-populated.sqlite3'
    with sqlite3.connect(path) as db:
        for sql in _SCHEMA_V1:db.execute(sql)
        db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?)',operation)
        db.executemany('INSERT INTO transitions VALUES (?,?,?,?,?,?,?,?)',events)
        db.execute('PRAGMA user_version=1')
    migrated=RecoveryJournal(path)
    assert migrated.get(value.batch_id,value.project,value.issuer)==row
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT * FROM operations').fetchone()==operation
        assert db.execute('SELECT * FROM transitions').fetchall()==events


def test_failed_migration_rolls_back_without_replacing_legacy_database(tmp_path):
    path=tmp_path/'legacy.sqlite3'
    with sqlite3.connect(path) as db:
        for sql in _SCHEMA_V1:db.execute(sql)
        db.execute('PRAGMA user_version=1')
    class Fault(sqlite3.Connection):
        def execute(self,sql,parameters=()):
            if sql.startswith('CREATE TABLE render_events'):raise sqlite3.OperationalError('synthetic failure')
            return super().execute(sql,parameters)
    class FailingJournal(RecoveryJournal):
        def _connect(self):
            db=sqlite3.connect(self.path,isolation_level=None,factory=Fault);db.row_factory=sqlite3.Row;return db
    from recoveryJournal import JournalError
    with pytest.raises(JournalError):FailingJournal(path)
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='render_runs'").fetchone()[0]==0
    RecoveryJournal(path)
