"""SQLite operational journal. Not encrypted; contains participant information.

Use only per-user local storage. Never repair/replace corruption automatically.
Every connection/transaction is short-lived; no transaction spans network I/O.
Base creation uses schema 2. Issuance upgrades to schema 3, and the connected
desktop workspace uses schema 4 for outbound delivery.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

from reservationIntent import ReservationIntent, canonical, digest, validate_mapping


class JournalError(RuntimeError):
    def __init__(self, code='persistence_failure'):
        self.code = code
        super().__init__('Recovery journal: ' + code)


STATES = {'prepared', 'reserve_dispatching', 'reserve_uncertain', 'reserve_rejected',
          'reserved', 'blocked', 'abandon_pending', 'abandon_uncertain', 'retired', 'completed_observed'}
_OBSERVE = {'reserved', 'blocked', 'retired', 'completed_observed'}
TRANSITIONS = {
    'prepared': _OBSERVE | {'reserve_dispatching'},
    'reserve_dispatching': _OBSERVE | {'reserve_uncertain', 'reserve_rejected'},
    'reserve_uncertain': _OBSERVE | {'reserve_dispatching'},
    'reserve_rejected': _OBSERVE | {'reserve_dispatching'},
    'reserved': _OBSERVE | {'abandon_pending'},
    'blocked': _OBSERVE | {'reserve_dispatching', 'reserve_rejected', 'abandon_pending'},
    'abandon_pending': _OBSERVE | {'abandon_uncertain','abandon_pending'},
    'abandon_uncertain': _OBSERVE | {'abandon_pending'},
    'retired': {'retired', 'blocked'},
    'completed_observed': {'completed_observed', 'blocked'},
}
_REASONS = {'created', 'dispatch', 'confirmed', 'uncertain', 'rejected', 'mismatch',
            'generation', 'observed', 'missing', 'abandon', 'stale', 'blocked', 'issuer_busy'}


def _only_rejected_dispatches(events):
    """Require a definitive rejection for every dispatch, including any replay."""
    if len(events) < 3 or events[0]['mapping'] is not None:
        return False
    pending = False
    for event in events[1:]:
        source, target, reason = event['from_state'], event['to_state'], event['reason']
        if event['mapping'] is not None:
            return False
        if not pending and source in ('prepared', 'reserve_rejected', 'blocked') and target == 'reserve_dispatching' and reason == 'dispatch':
            pending = True
        elif pending and source == 'reserve_dispatching' and target == 'reserve_rejected' and reason in ('rejected', 'issuer_busy'):
            pending = False
        elif not pending and target == 'blocked' and source in ('reserve_rejected', 'blocked') and reason in ('blocked', 'missing'):
            # Earlier versions could block a rejection after an unsuccessful GET.
            continue
        elif not pending and (source, target, reason) == ('blocked', 'reserve_rejected', 'missing'):
            continue
        else:
            return False
    return not pending


def _rejection_history(db, batch_id):
    return _only_rejected_dispatches(db.execute(
        'SELECT * FROM transitions WHERE batch_id=? ORDER BY revision', (batch_id,)).fetchall())


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _load_json(text):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))


@dataclass(frozen=True)
class JournalRecord:
    intent: ReservationIntent = field(repr=False)
    state: str
    revision: int
    created_at: str
    updated_at: str
    _mapping: str | None = field(repr=False)
    reason: str

    @property
    def mapping(self):
        return _load_json(self._mapping) if self._mapping is not None else None


_SCHEMA = [
    '''CREATE TABLE operations (
        batch_id TEXT PRIMARY KEY, project TEXT NOT NULL, issuer TEXT NOT NULL,
        document TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL,
        revision INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        mapping TEXT, mapping_digest TEXT)''',
    '''CREATE TABLE transitions (
        batch_id TEXT NOT NULL REFERENCES operations(batch_id), revision INTEGER NOT NULL,
        from_state TEXT, to_state TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL,
        mapping TEXT, mapping_digest TEXT, PRIMARY KEY(batch_id,revision))''',
    '''CREATE TRIGGER immutable_intent BEFORE UPDATE OF batch_id,project,issuer,document,digest,created_at
       ON operations BEGIN SELECT RAISE(ABORT,'immutable intent'); END''',
    '''CREATE TRIGGER immutable_history_update BEFORE UPDATE ON transitions
       BEGIN SELECT RAISE(ABORT,'immutable history'); END''',
    '''CREATE TRIGGER immutable_history_delete BEFORE DELETE ON transitions
       BEGIN SELECT RAISE(ABORT,'immutable history'); END''',
]

_SCHEMA_V1=list(_SCHEMA)
_RENDER_SCHEMA=[
    '''CREATE TABLE render_runs (
        batch_id TEXT NOT NULL REFERENCES operations(batch_id), attempt_id TEXT NOT NULL,
        base_revision INTEGER NOT NULL, mapping_hash TEXT NOT NULL, staging TEXT NOT NULL,
        state TEXT NOT NULL, revision INTEGER NOT NULL, artifacts TEXT NOT NULL,
        digest TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY(batch_id,attempt_id))''',
    '''CREATE TABLE render_events (
        batch_id TEXT NOT NULL, attempt_id TEXT NOT NULL, revision INTEGER NOT NULL,
        from_state TEXT, to_state TEXT NOT NULL, artifacts TEXT NOT NULL, digest TEXT NOT NULL,
        at TEXT NOT NULL, PRIMARY KEY(batch_id,attempt_id,revision),
        FOREIGN KEY(batch_id,attempt_id) REFERENCES render_runs(batch_id,attempt_id))''',
    '''CREATE UNIQUE INDEX one_active_render ON render_runs(batch_id) WHERE state='rendering_started' ''',
    '''CREATE TRIGGER immutable_render_identity BEFORE UPDATE OF batch_id,attempt_id,base_revision,mapping_hash,staging,created_at
       ON render_runs BEGIN SELECT RAISE(ABORT,'immutable render identity'); END''',
    '''CREATE TRIGGER immutable_render_history_update BEFORE UPDATE ON render_events
       BEGIN SELECT RAISE(ABORT,'immutable render history'); END''',
    '''CREATE TRIGGER immutable_render_history_delete BEFORE DELETE ON render_events
       BEGIN SELECT RAISE(ABORT,'immutable render history'); END''',
]
_SCHEMA=_SCHEMA_V1+_RENDER_SCHEMA
RENDER_TRANSITIONS={
    'rendering_started':{'rendering_started','partial_failure','interrupted','verification_failed','manifest_ready'},
    'partial_failure':{'rendering_started','verification_failed'},
    'interrupted':{'rendering_started','verification_failed'},
    'verification_failed':set(),
    'manifest_ready':{'verification_failed','interrupted'},
}


@dataclass(frozen=True)
class RenderRun:
    batch_id:str
    attempt_id:str
    base_revision:int
    mapping_hash:str
    staging:str=field(repr=False)
    state:str
    revision:int
    _artifacts:str=field(repr=False)
    created_at:str
    updated_at:str

    @property
    def artifacts(self):
        return _load_json(self._artifacts)


def default_journal_path():
    """Production Windows local app data only; no temp/home-cloud fallback."""
    root = os.environ.get('LOCALAPPDATA')
    if not root:
        raise JournalError('storage_unavailable')
    path = Path(root).resolve()
    from legacyFilesystem import native_data_root,FilesystemError
    try:
        if path!=native_data_root():raise JournalError('storage_unavailable')
    except FilesystemError:raise JournalError('storage_unavailable') from None
    if (not Path(root).is_absolute() or str(path).startswith('\\\\') or
            any(part.lower().startswith(('onedrive', 'dropbox', 'google drive', 'googledrive')) for part in path.parts)):
        raise JournalError('storage_unavailable')
    try:
        path.resolve().relative_to(Path.home().resolve())
    except ValueError:
        raise JournalError('storage_unavailable') from None
    return path / 'GDGoC-BME' / 'CertificateGenerator' / 'recovery.sqlite3'


class RecoveryJournal:
    def __init__(self, path=None, *, timeout=1.0):
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 5:
            raise JournalError('invalid_timeout')
        self.timeout = timeout
        candidate = Path(path) if path is not None else default_journal_path()
        try:
            self.path = candidate.resolve()
            repository = Path(__file__).resolve().parent
            if self.path == repository or repository in self.path.parents or candidate.is_symlink():
                raise JournalError('unsafe_storage_location')
            # On Windows these new paths inherit the user's LocalAppData ACL.
            # No existing permissions are changed. POSIX creation modes are private.
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path is None:
                # Retain evidence of Official initialization independently of the
                # database, even if Google OAuth was the first profile user.
                marker = self.path.parent / 'official-journal-initialized'
                try:
                    fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
            new_file = False
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                os.close(fd)
                new_file = True
            except FileExistsError:
                pass
            with self._transaction(write=True) as db:
                schema = db.execute('PRAGMA user_version').fetchone()[0]
                if new_file and schema == 0:
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute('PRAGMA user_version=2')
                elif schema == 1:
                    self._check_schema(db,version=1)
                    for row in db.execute('SELECT * FROM operations').fetchall():
                        self._record(db,row)
                    for statement in _RENDER_SCHEMA:
                        db.execute(statement)
                    db.execute('PRAGMA user_version=2')
                elif schema not in (2,3,4):
                    raise JournalError('incompatible_schema')
                self._check_schema(db)
                if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise JournalError('corrupt_database')
        except JournalError:
            raise
        except (OSError, sqlite3.Error, ValueError):
            raise JournalError() from None

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('PRAGMA journal_mode=DELETE')
            return db
        except sqlite3.Error:
            db.close()
            raise

    def _check_schema(self, db, *, version=None):
        actual_version=db.execute('PRAGMA user_version').fetchone()[0]
        if version is None:version=actual_version
        if actual_version != version or version not in (1,2,3,4):
            raise JournalError('incompatible_schema')
        actual = {row['name']: row['sql'] for row in db.execute(
            "SELECT name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
        # Compare definitions too: missing/replaced constraints must fail closed.
        def normalize(sql):
            return ' '.join(sql.split()).lower()
        expected=_SCHEMA_V1 if version==1 else list(_SCHEMA)
        if version>=3:
            from issuanceJournal import ISSUANCE_SCHEMA
            expected=expected+ISSUANCE_SCHEMA
        if version>=4:
            from distributionJournal import DISTRIBUTION_SCHEMA
            expected=expected+DISTRIBUTION_SCHEMA
        if sorted(normalize(v) for v in actual.values()) != sorted(normalize(s) for s in expected):
            raise JournalError('incompatible_schema')

    @contextmanager
    def _transaction(self, *, write=False):
        db = None
        try:
            db = self._connect()
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except JournalError:
            if db:
                try:
                    db.rollback()
                except sqlite3.Error:
                    pass
            raise
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, OverflowError):
            if db:
                try:
                    db.rollback()
                except sqlite3.Error:
                    pass
            raise JournalError() from None
        finally:
            if db:
                try:
                    db.close()
                except sqlite3.Error:
                    pass

    def _record(self, db, row):
        try:
            if row is None:
                raise JournalError('operation_unavailable')
            document = _load_json(row['document'])
            intent = ReservationIntent.from_document(document)
            if (digest(row['document']) != row['digest'] or row['document'] != canonical(document) or
                (intent.batch_id, intent.project, intent.issuer) != (row['batch_id'], row['project'], row['issuer']) or
                row['state'] not in STATES or type(row['revision']) is not int or row['revision'] < 0):
                raise ValueError()
            events = db.execute('SELECT * FROM transitions WHERE batch_id=? ORDER BY revision', (intent.batch_id,)).fetchall()
            if len(events) != row['revision'] + 1:
                raise ValueError()
            previous = None
            prior_mapping = None
            prior_evidence = None
            for revision, event in enumerate(events):
                if (event['revision'] != revision or event['from_state'] != previous or
                    event['to_state'] not in STATES or event['reason'] not in _REASONS):
                    raise ValueError()
                if revision == 0:
                    if event['to_state'] != 'prepared' or event['reason'] != 'created':
                        raise ValueError()
                elif event['to_state'] not in TRANSITIONS[previous]:
                    raise ValueError()
                if previous == 'blocked' and event['to_state'] == 'reserve_rejected':
                    if (event['reason'] != 'missing' or event['mapping'] is not None or prior_evidence is not None
                            or not _only_rejected_dispatches(events[:revision])):
                        raise ValueError()
                _mapping_check(event['mapping'], event['mapping_digest'])
                if event['mapping'] is not None:
                    loaded_mapping = _load_json(event['mapping'])
                    if prior_evidence is not None and loaded_mapping['intent_hash']!=prior_evidence['intent_hash']:raise ValueError()
                    from reservationLifecycle import TAG,validate_projection
                    if TAG in loaded_mapping:
                        validate_projection(loaded_mapping,intent,prior_mapping)
                        if event['to_state'] not in ('blocked','abandon_pending','abandon_uncertain','retired'):raise ValueError()
                        if (loaded_mapping['state'] in ('expired','abandoned'))!=(event['to_state']=='retired'):raise ValueError()
                    else:
                        validate_mapping(intent, loaded_mapping, prior_mapping)
                        prior_mapping = loaded_mapping
                    prior_evidence=loaded_mapping
                datetime.fromisoformat(event['at'])
                previous = event['to_state']
            last = events[-1]
            if (previous != row['state'] or last['at'] != row['updated_at'] or
                events[0]['at'] != row['created_at'] or last['mapping'] != row['mapping'] or
                last['mapping_digest'] != row['mapping_digest']):
                raise ValueError()
            _mapping_check(row['mapping'], row['mapping_digest'])
            if row['state'] in ('reserved', 'retired', 'completed_observed') and row['mapping'] is None:
                raise ValueError()
            if row['mapping'] is not None:
                lifecycle = _load_json(row['mapping'])['state']
                if ((row['state'] == 'reserved' and lifecycle != 'reserved') or
                    (row['state'] == 'retired' and lifecycle not in ('abandoned', 'expired')) or
                    (row['state'] == 'completed_observed' and lifecycle != 'completed') or
                    (row['state'] in ('abandon_pending', 'abandon_uncertain') and lifecycle != 'reserved') or
                    row['state'] in ('prepared', 'reserve_dispatching', 'reserve_uncertain', 'reserve_rejected')):
                    raise ValueError()
            elif row['state'] in ('abandon_pending', 'abandon_uncertain'):
                raise ValueError()
            return JournalRecord(intent, row['state'], row['revision'], row['created_at'],
                                 row['updated_at'], row['mapping'], last['reason'])
        except JournalError:
            raise
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            raise JournalError('invalid_record') from None

    def record(self, intent):
        """Idempotently persist immutable intent before any network mutation."""
        try:
            intent = ReservationIntent.from_document(intent.document)
        except (ValueError, AttributeError):
            raise JournalError('invalid_record') from None
        document = canonical(intent.document)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            existing = db.execute('SELECT * FROM operations WHERE batch_id=?', (intent.batch_id,)).fetchone()
            if existing is not None:
                row = self._record(db, existing)
                if row.intent != intent:
                    raise JournalError('immutable_intent')
                return row
            for existing in db.execute("SELECT * FROM operations WHERE project=? AND issuer=? AND state NOT IN ('retired','completed_observed') ORDER BY created_at,batch_id",
                                       (intent.project, intent.issuer)).fetchall():
                row = self._record(db, existing)
                if row.intent.semantic_key == intent.semantic_key:
                    return row
            now = _now()
            db.execute('INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (intent.batch_id, intent.project, intent.issuer, document, digest(document), 'prepared', 0, now, now, None, None))
            db.execute('INSERT INTO transitions VALUES (?,?,?,?,?,?,?,?)',
                (intent.batch_id, 0, None, 'prepared', 'created', now, None, None))
            return self._record(db, db.execute('SELECT * FROM operations WHERE batch_id=?', (intent.batch_id,)).fetchone())

    def get(self, batch_id, project, issuer):
        with self._transaction() as db:
            self._check_schema(db)
            row = db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                             (batch_id, project, issuer)).fetchone()
            return self._record(db, row)

    def unfinished(self, project, issuer):
        with self._transaction() as db:
            self._check_schema(db)
            rows = db.execute("SELECT * FROM operations WHERE project=? AND issuer=? AND state NOT IN ('retired','completed_observed') ORDER BY created_at,batch_id",
                              (project, issuer)).fetchall()
            return tuple(self._record(db, row) for row in rows)

    def is_sealed(self,record):
        """Scoped, current-record check; any immutable commit intent is sealed."""
        with self._transaction() as db:
            self._check_schema(db)
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
            if current!=record:raise JournalError('concurrent_change')
            return db.execute('PRAGMA user_version').fetchone()[0]>=3 and bool(db.execute(
                'SELECT 1 FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone())

    def history(self, batch_id, project, issuer):
        """Validated, issuer/project-scoped transition metadata (no participant values)."""
        with self._transaction() as db:
            self._check_schema(db)
            row = db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                             (batch_id, project, issuer)).fetchone()
            self._record(db, row)
            return tuple(dict(e) for e in db.execute(
                'SELECT revision,from_state,to_state,reason,at FROM transitions WHERE batch_id=? ORDER BY revision', (batch_id,)))

    @staticmethod
    def _has_abandonment_step(db,batch_id):
        return db.execute("SELECT 1 FROM transitions WHERE batch_id=? AND to_state='abandon_pending'",
                          (batch_id,)).fetchone() is not None

    def abandonment_started(self,record):
        intent=record.intent
        with self._transaction() as db:
            self._check_schema(db)
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (intent.batch_id,intent.project,intent.issuer)).fetchone())
            if current!=record:raise JournalError('concurrent_change')
            return self._has_abandonment_step(db,intent.batch_id)

    def definitive_rejection(self, record):
        if record.mapping is not None or record.state not in ('reserve_rejected', 'blocked'):
            return False
        intent = record.intent
        with self._transaction() as db:
            self._check_schema(db)
            current = self._record(db, db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (intent.batch_id, intent.project, intent.issuer)).fetchone())
            if current != record:
                raise JournalError('concurrent_change')
            return _rejection_history(db, intent.batch_id)

    def transition(self, record, state, reason, *, mapping=None,sealed_review=None):
        """Compare-and-set by revision; history and current state commit together."""
        if state not in TRANSITIONS.get(record.state, ()) or reason not in _REASONS:
            raise JournalError('illegal_transition')
        encoded = canonical(mapping) if mapping is not None else record._mapping
        checksum = digest(encoded) if encoded is not None else None
        _mapping_check(encoded, checksum)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            current = self._record(db, db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (record.intent.batch_id, record.intent.project, record.intent.issuer)).fetchone())
            if current != record:
                raise JournalError('concurrent_change')
            if state!='retired' and db.execute("SELECT 1 FROM transitions WHERE batch_id=? AND to_state='retired'",(record.intent.batch_id,)).fetchone():
                raise JournalError('terminal_operation')
            if (state=='retired' and db.execute('PRAGMA user_version').fetchone()[0]>=3 and
                db.execute("SELECT 1 FROM issuance_intents WHERE batch_id=? AND state='confirmed'",(record.intent.batch_id,)).fetchone()):
                raise JournalError('confirmed_operation')
            if (state in ('reserve_dispatching','reserve_rejected','abandon_pending') and
                    db.execute('PRAGMA user_version').fetchone()[0]>=3 and
                    db.execute('SELECT 1 FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone()):
                if state!='abandon_pending' or sealed_review is None:raise JournalError('commit_intent_sealed')
                from sealedRecovery import persist_review
                persist_review(self,db,record,sealed_review)
            if state == 'reserve_dispatching':
                # Atomic cross-process issuer guard. A crashed operation remains
                # reconcilable; no stale process-owned lock needs to be broken.
                conflicts = db.execute("SELECT * FROM operations WHERE project=? AND issuer=? AND batch_id<>? AND state IN ('reserve_dispatching','reserve_uncertain','reserve_rejected','reserved','blocked','abandon_pending','abandon_uncertain')",
                    (record.intent.project, record.intent.issuer, record.intent.batch_id)).fetchall()
                for other in conflicts:
                    if other['state'] == 'reserve_rejected':
                        self._record(db, other)
                        if _rejection_history(db, other['batch_id']):
                            continue
                    raise JournalError('issuer_operation_unresolved')
            now = _now()
            db.execute('UPDATE operations SET state=?,revision=?,updated_at=?,mapping=?,mapping_digest=? WHERE batch_id=? AND revision=?',
                (state, record.revision + 1, now, encoded, checksum, record.intent.batch_id, record.revision))
            db.execute('INSERT INTO transitions VALUES (?,?,?,?,?,?,?,?)',
                (record.intent.batch_id, record.revision + 1, record.state, state, reason, now, encoded, checksum))
            return self._record(db, db.execute('SELECT * FROM operations WHERE batch_id=?', (record.intent.batch_id,)).fetchone())

    def _render_record(self,db,row,record):
        try:
            if row is None:
                return None
            from reservationIntent import uuid_value
            uuid_value(row['attempt_id'])
            if row['state'] not in RENDER_TRANSITIONS or type(row['revision']) is not int or row['revision']<0:
                raise ValueError()
            base=db.execute('SELECT mapping FROM transitions WHERE batch_id=? AND revision=?',
                            (record.intent.batch_id,row['base_revision'])).fetchone()
            if base is None or base['mapping'] is None or digest(base['mapping'])!=row['mapping_hash']:
                raise ValueError()
            mapping=_load_json(base['mapping'])
            if mapping['state']!='reserved':
                raise ValueError()
            root=Path(row['staging'])
            import hashlib
            suffix=(hashlib.sha256(record.intent.project.encode('utf-8')).hexdigest(),record.intent.issuer,
                    record.intent.batch_id,row['attempt_id'])
            if (not root.is_absolute() or '..' in root.parts or tuple(root.parts[-4:])!=suffix
                    or Path(__file__).resolve().parent in root.parents):
                raise ValueError()
            events=db.execute('SELECT * FROM render_events WHERE batch_id=? AND attempt_id=? ORDER BY revision',
                              (record.intent.batch_id,row['attempt_id'])).fetchall()
            if len(events)!=row['revision']+1:
                raise ValueError()
            state=None; prior=[]
            for rev,event in enumerate(events):
                if event['revision']!=rev or event['from_state']!=state or event['to_state'] not in RENDER_TRANSITIONS:
                    raise ValueError()
                if rev==0:
                    if event['to_state']!='rendering_started': raise ValueError()
                elif event['to_state'] not in RENDER_TRANSITIONS[state]:
                    raise ValueError()
                artifacts=_load_json(event['artifacts'])
                if digest(event['artifacts'])!=event['digest'] or event['artifacts']!=canonical(artifacts):
                    raise ValueError()
                if artifacts[:len(prior)]!=prior:
                    raise ValueError()
                _validate_artifacts(artifacts,mapping,root,event['to_state']=='manifest_ready')
                state,prior=event['to_state'],artifacts
            last=events[-1]
            if (state!=row['state'] or last['artifacts']!=row['artifacts'] or last['digest']!=row['digest']
                    or last['at']!=row['updated_at'] or events[0]['at']!=row['created_at']):
                raise ValueError()
            return RenderRun(row['batch_id'],row['attempt_id'],row['base_revision'],row['mapping_hash'],row['staging'],
                row['state'],row['revision'],row['artifacts'],row['created_at'],row['updated_at'])
        except (ValueError,TypeError,KeyError,IndexError,AttributeError):
            raise JournalError('invalid_render_record') from None

    def latest_render(self,record):
        with self._transaction() as db:
            self._check_schema(db)
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
            if current!=record: raise JournalError('concurrent_change')
            row=db.execute('SELECT * FROM render_runs WHERE batch_id=? ORDER BY rowid DESC LIMIT 1',
                           (record.intent.batch_id,)).fetchone()
            return self._render_record(db,row,current)

    def begin_render(self,record,attempt_id,staging):
        from reservationIntent import uuid_value
        uuid_value(attempt_id)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            if db.execute('PRAGMA user_version').fetchone()[0]>=3 and db.execute('SELECT 1 FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone():
                raise JournalError('commit_intent_sealed')
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
            if current!=record or current.state!='reserved': raise JournalError('concurrent_change')
            if self._has_abandonment_step(db,record.intent.batch_id):
                raise JournalError('abandonment_requires_reconciliation')
            now=_now(); artifacts='[]'
            db.execute('INSERT INTO render_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (record.intent.batch_id,attempt_id,record.revision,digest(record._mapping),str(staging),
                 'rendering_started',0,artifacts,digest(artifacts),now,now))
            db.execute('INSERT INTO render_events VALUES (?,?,?,?,?,?,?,?)',
                (record.intent.batch_id,attempt_id,0,None,'rendering_started',artifacts,digest(artifacts),now))
            return self._render_record(db,db.execute('SELECT * FROM render_runs WHERE batch_id=? AND attempt_id=?',
                (record.intent.batch_id,attempt_id)).fetchone(),record)

    def update_render(self,record,run,state,*,artifacts=None):
        if state not in RENDER_TRANSITIONS.get(run.state,()): raise JournalError('illegal_render_transition')
        encoded=run._artifacts if artifacts is None else canonical(artifacts)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            if state in ('rendering_started','manifest_ready') and db.execute('PRAGMA user_version').fetchone()[0]>=3 and db.execute('SELECT 1 FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone():
                raise JournalError('commit_intent_sealed')
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
            # Failure/interruption can be recorded after authority/status changed;
            # adding artifacts/resuming/completing requires the original revision.
            if state in ('rendering_started','manifest_ready'):
                if current!=record or current.state!='reserved' or run.base_revision!=record.revision:
                    raise JournalError('concurrent_change')
                if self._has_abandonment_step(db,record.intent.batch_id):
                    raise JournalError('abandonment_requires_reconciliation')
            saved=self._render_record(db,db.execute('SELECT * FROM render_runs WHERE batch_id=? AND attempt_id=?',
                (record.intent.batch_id,run.attempt_id)).fetchone(),current)
            if saved!=run: raise JournalError('concurrent_change')
            now=_now()
            db.execute('UPDATE render_runs SET state=?,revision=?,artifacts=?,digest=?,updated_at=? WHERE batch_id=? AND attempt_id=? AND revision=?',
                (state,run.revision+1,encoded,digest(encoded),now,record.intent.batch_id,run.attempt_id,run.revision))
            db.execute('INSERT INTO render_events VALUES (?,?,?,?,?,?,?,?)',
                (record.intent.batch_id,run.attempt_id,run.revision+1,run.state,state,encoded,digest(encoded),now))
            return self._render_record(db,db.execute('SELECT * FROM render_runs WHERE batch_id=? AND attempt_id=?',
                (record.intent.batch_id,run.attempt_id)).fetchone(),current)


def _mapping_check(encoded, checksum):
    if encoded is None:
        if checksum is not None:
            raise JournalError('invalid_record')
        return
    try:
        from registryClient import _batch
        mapping = _load_json(encoded)
        if digest(encoded) != checksum or encoded != canonical(mapping):
            raise ValueError()
        from reservationLifecycle import TAG,validate_projection
        if TAG in mapping:validate_projection(mapping)
        else:_batch(mapping, 'issuance_rows' in mapping)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise JournalError('invalid_mapping') from None


def _validate_artifacts(artifacts,mapping,root,complete):
    import re
    if not isinstance(artifacts,list): raise ValueError()
    by_id={i['item_id']:i for i in mapping['items']}
    seen=set()
    for a in artifacts:
        if set(a)!={'item_id','certificate_id','code_id','format','sha256','byte_count','filename','path'}: raise ValueError()
        item=by_id[a['item_id']]
        key=a['item_id'],a['format']
        if key in seen or a['format'] not in mapping['formats']: raise ValueError()
        seen.add(key)
        if (a['certificate_id']!=item['certificate_id'] or a['code_id']!=item['code_id']
                or a['filename']!=item['code']+'.'+a['format'] or not isinstance(a['sha256'],str)
                or not re.fullmatch('[0-9a-f]{64}',a['sha256']) or type(a['byte_count']) is not int
                or not 0<a['byte_count']<2**53 or not isinstance(a['path'],str)
                or Path(a['path'])!=root/a['filename']): raise ValueError()
    if complete and seen!={(i['item_id'],f) for i in mapping['items'] for f in mapping['formats']}:
        raise ValueError()
