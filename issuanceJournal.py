"""Explicit schema-3 issuance capability. Original journal records remain immutable."""
from dataclasses import dataclass,field
from pathlib import Path
from types import SimpleNamespace

from recoveryJournal import RecoveryJournal,JournalError,_now,_load_json,_validate_artifacts
from reservationIntent import canonical,digest,validate_mapping
from issuanceEvidence import commit_fingerprint,validate_confirmation,ConfirmationError

ISSUANCE_SCHEMA=[
    '''CREATE TABLE issuance_intents (batch_id TEXT PRIMARY KEY REFERENCES operations(batch_id),
       project TEXT NOT NULL, issuer TEXT NOT NULL, document TEXT NOT NULL, digest TEXT NOT NULL,
       state TEXT NOT NULL, revision INTEGER NOT NULL, evidence TEXT, evidence_digest TEXT,
       created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
    '''CREATE TABLE issuance_events (batch_id TEXT NOT NULL REFERENCES issuance_intents(batch_id),
       revision INTEGER NOT NULL, from_state TEXT, to_state TEXT NOT NULL, reason TEXT NOT NULL,
       evidence TEXT, evidence_digest TEXT, at TEXT NOT NULL, PRIMARY KEY(batch_id,revision))''',
    '''CREATE TABLE delivery_receipts (project TEXT NOT NULL, actor TEXT NOT NULL, batch_id TEXT NOT NULL,
       kind TEXT NOT NULL, target TEXT NOT NULL, document TEXT NOT NULL, digest TEXT NOT NULL,
       exclusive_absence INTEGER NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL,
       created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(project,actor,batch_id,kind,target))''',
    '''CREATE TABLE delivery_events (project TEXT NOT NULL, actor TEXT NOT NULL, batch_id TEXT NOT NULL,
       kind TEXT NOT NULL, target TEXT NOT NULL, revision INTEGER NOT NULL, from_state TEXT,
       to_state TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(project,actor,batch_id,kind,target,revision))''',
    '''CREATE TRIGGER immutable_issuance_intent BEFORE UPDATE OF batch_id,project,issuer,document,digest,created_at
       ON issuance_intents BEGIN SELECT RAISE(ABORT,'immutable commit intent'); END''',
    '''CREATE TRIGGER immutable_issuance_history_update BEFORE UPDATE ON issuance_events
       BEGIN SELECT RAISE(ABORT,'immutable commit history'); END''',
    '''CREATE TRIGGER immutable_issuance_history_delete BEFORE DELETE ON issuance_events
       BEGIN SELECT RAISE(ABORT,'immutable commit history'); END''',
    '''CREATE TRIGGER immutable_delivery_intent BEFORE UPDATE OF project,actor,batch_id,kind,target,document,digest,exclusive_absence,created_at
       ON delivery_receipts BEGIN SELECT RAISE(ABORT,'immutable delivery intent'); END''',
    '''CREATE TRIGGER immutable_delivery_history_update BEFORE UPDATE ON delivery_events
       BEGIN SELECT RAISE(ABORT,'immutable delivery history'); END''',
    '''CREATE TRIGGER immutable_delivery_history_delete BEFORE DELETE ON delivery_events
       BEGIN SELECT RAISE(ABORT,'immutable delivery history'); END''',
]
COMMIT_TRANSITIONS={'commit_intent':{'commit_dispatching','confirmation_blocked','confirmed'},
    'commit_dispatching':{'commit_uncertain','commit_rejected','confirmation_blocked','confirmed'},
    'commit_uncertain':{'commit_dispatching','confirmation_blocked','confirmed'},
    'commit_rejected':{'commit_dispatching','confirmation_blocked','confirmed'},
    'confirmation_blocked':{'commit_dispatching','confirmation_blocked','confirmed'},'confirmed':{'confirmed'}}


@dataclass(frozen=True)
class CommitRecord:
    batch_id:str
    project:str=field(repr=False)
    issuer:str=field(repr=False)
    state:str
    revision:int
    _document:str=field(repr=False)
    _evidence:str|None=field(repr=False)
    @property
    def document(self):return _load_json(self._document)
    @property
    def manifest(self):return self.document['manifest']
    @property
    def files(self):return self.document['files']
    @property
    def plan(self):return self.document['plan']
    @property
    def snapshot(self):return self.document['snapshot']
    @property
    def evidence(self):return _load_json(self._evidence) if self._evidence else None


@dataclass(frozen=True)
class DeliveryReceipt:
    key:tuple=field(repr=False)
    state:str
    revision:int
    absent:bool
    _document:str=field(repr=False)
    @property
    def document(self):return _load_json(self._document)


class IssuanceJournal(RecoveryJournal):
    def __init__(self,path=None,*,timeout=1.0):
        super().__init__(path,timeout=timeout)
        with self._transaction(write=True) as db:
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if version==2:
                self._check_schema(db,version=2)
                for row in db.execute('SELECT * FROM operations').fetchall():self._record(db,row)
                for sql in ISSUANCE_SCHEMA:db.execute(sql)
                db.execute('PRAGMA user_version=3')
            self._check_schema(db)

    def _issue(self,db,row):
        if row is None:return None
        try:
            source=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
                (row['batch_id'],row['project'],row['issuer'])).fetchone())
            document=_load_json(row['document'])
            if set(document)!={'manifest','files','plan','render_attempt','base_revision','snapshot','dimensions'}:raise ValueError()
            if canonical(document)!=row['document'] or digest(row['document'])!=row['digest']:raise ValueError()
            base=db.execute('SELECT mapping FROM transitions WHERE batch_id=? AND revision=?',
                (row['batch_id'],document['base_revision'])).fetchone()
            if base is None or _load_json(base['mapping'])!=document['snapshot']:raise ValueError()
            validate_mapping(source.intent,document['snapshot'])
            commit_fingerprint(document['manifest'],document['snapshot'])
            run=self._render_record(db,db.execute('SELECT * FROM render_runs WHERE batch_id=? AND attempt_id=?',
                (row['batch_id'],document['render_attempt'])).fetchone(),source)
            if run is None or run.artifacts!=document['files'] or run.base_revision!=document['base_revision']:raise ValueError()
            _validate_artifacts(document['files'],document['snapshot'],Path(run.staging),True)
            expected=[{k:v for k,v in a.items() if k!='path'} for a in document['files']]
            if document['manifest']['artifacts']!=expected or document['dimensions']!=[3508,2480]:raise ValueError()
            if set(document['plan'])!={'csv_destination','publication_destination'}:raise ValueError()
            for destination in document['plan'].values():
                if destination is not None and (not isinstance(destination,str) or not Path(destination).is_absolute()):raise ValueError()
            if not document['plan']['csv_destination']:raise ValueError()
            events=db.execute('SELECT * FROM issuance_events WHERE batch_id=? ORDER BY revision',(row['batch_id'],)).fetchall()
            if type(row['revision']) is not int or len(events)!=row['revision']+1:raise ValueError()
            state=None;previous=None
            reservation=SimpleNamespace(intent=source.intent,mapping=document['snapshot'])
            for index,event in enumerate(events):
                if event['revision']!=index or event['from_state']!=state:raise ValueError()
                if index==0:
                    if event['to_state']!='commit_intent':raise ValueError()
                elif event['to_state'] not in COMMIT_TRANSITIONS[state]:raise ValueError()
                if event['reason'] not in ('sealed','dispatch','uncertain','rejected','blocked','confirmed','observed'):raise ValueError()
                if event['evidence'] is not None:
                    if digest(event['evidence'])!=event['evidence_digest']:raise ValueError()
                    if event['to_state']=='confirmed':
                        value=_load_json(event['evidence'])
                        validate_confirmation(reservation,document['manifest'],value,previous)
                        previous=value
                    else:
                        from sealedRecovery import validate_event
                        validate_event(db,source,document,event)
                elif event['to_state']=='confirmed' or event['evidence_digest'] is not None:raise ValueError()
                state=event['to_state']
            last=events[-1]
            if (state!=row['state'] or last['evidence']!=row['evidence'] or last['evidence_digest']!=row['evidence_digest']
                or last['at']!=row['updated_at'] or events[0]['at']!=row['created_at']):raise ValueError()
            return CommitRecord(row['batch_id'],row['project'],row['issuer'],state,row['revision'],row['document'],row['evidence'])
        except (ValueError,TypeError,KeyError,AttributeError,IndexError,ConfirmationError):
            raise JournalError('invalid_commit_record') from None

    def get_issue(self,batch_id,project,issuer):
        with self._transaction() as db:
            self._check_schema(db)
            return self._issue(db,db.execute('SELECT * FROM issuance_intents WHERE batch_id=? AND project=? AND issuer=?',
                (batch_id,project,issuer)).fetchone())

    def issues(self,project,issuer):
        """Original-issuer scoped restart inventory, including confirmed delivery work."""
        with self._transaction() as db:
            self._check_schema(db)
            return tuple(self._issue(db,row) for row in db.execute(
                'SELECT * FROM issuance_intents WHERE project=? AND issuer=? ORDER BY created_at,batch_id',
                (project,issuer)).fetchall())

    def seal(self,record,run,manifest,files,plan):
        # Renderer pins all verified files until this transaction commits.
        document=canonical({'manifest':manifest,'files':files,'plan':plan,'render_attempt':run.attempt_id,
            'base_revision':record.revision,'snapshot':record.mapping,'dimensions':[3508,2480]})
        with self._transaction(write=True) as db:
            self._check_schema(db)
            old=db.execute('SELECT * FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone()
            if old is not None:
                saved=self._issue(db,old)
                if saved._document!=document:raise JournalError('immutable_commit_intent')
                return saved
            current=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=?',(record.intent.batch_id,)).fetchone())
            if current!=record or current.state!='reserved' or run.state!='manifest_ready':raise JournalError('concurrent_change')
            if self._has_abandonment_step(db,record.intent.batch_id):
                raise JournalError('abandonment_requires_reconciliation')
            if run.base_revision!=record.revision:raise JournalError('concurrent_change')
            now=_now()
            db.execute('INSERT INTO issuance_intents VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (record.intent.batch_id,record.intent.project,record.intent.issuer,document,digest(document),'commit_intent',0,None,None,now,now))
            db.execute('INSERT INTO issuance_events VALUES (?,?,?,?,?,?,?,?)',
                (record.intent.batch_id,0,None,'commit_intent','sealed',None,None,now))
            return self._issue(db,db.execute('SELECT * FROM issuance_intents WHERE batch_id=?',(record.intent.batch_id,)).fetchone())

    def update_issue(self,record,state,reason,*,evidence=None):
        if state not in COMMIT_TRANSITIONS.get(record.state,()):raise JournalError('illegal_commit_transition')
        encoded=canonical(evidence) if evidence is not None else None
        with self._transaction(write=True) as db:
            self._check_schema(db)
            row=db.execute('SELECT * FROM issuance_intents WHERE batch_id=? AND project=? AND issuer=?',
                (record.batch_id,record.project,record.issuer)).fetchone()
            if self._issue(db,row)!=record:raise JournalError('concurrent_change')
            if state=='confirmed' and db.execute("SELECT 1 FROM transitions WHERE batch_id=? AND to_state='retired'",(record.batch_id,)).fetchone():
                raise JournalError('terminal_operation')
            if state=='commit_dispatching':
                if self._has_abandonment_step(db,record.batch_id):
                    raise JournalError('abandonment_requires_reconciliation')
                operation=self._record(db,db.execute('SELECT * FROM operations WHERE batch_id=?',
                    (record.batch_id,)).fetchone())
                if (operation.state!='reserved' or operation.revision!=record.document['base_revision'] or
                        operation.mapping!=record.snapshot):raise JournalError('concurrent_change')
            now=_now();checksum=digest(encoded) if encoded else None
            db.execute('UPDATE issuance_intents SET state=?,revision=?,evidence=?,evidence_digest=?,updated_at=? WHERE batch_id=? AND revision=?',
                (state,record.revision+1,encoded,checksum,now,record.batch_id,record.revision))
            db.execute('INSERT INTO issuance_events VALUES (?,?,?,?,?,?,?,?)',
                (record.batch_id,record.revision+1,record.state,state,reason,encoded,checksum,now))
            return self._issue(db,db.execute('SELECT * FROM issuance_intents WHERE batch_id=?',(record.batch_id,)).fetchone())

    def _receipt(self,db,row):
        if row is None:return None
        try:
            from reservationIntent import uuid_value
            uuid_value(row['actor']);uuid_value(row['batch_id'])
            key=tuple(row[k] for k in ('project','actor','batch_id','kind','target'))
            value=_load_json(row['document'])
            if (row['kind'] not in ('publication','export') or not Path(row['target']).is_absolute()
                or row['exclusive_absence'] not in (0,1) or digest(row['document'])!=row['digest']
                or canonical(value)!=row['document'] or type(value['byte_count']) is not int or value['byte_count']<=0):raise ValueError()
            import re
            if any(not isinstance(value[k],str) or not re.fullmatch('[0-9a-f]{64}',value[k]) for k in ('sha256','commit_hash')):raise ValueError()
            allowed={'sha256','byte_count','commit_hash'}
            if row['kind']=='publication':
                allowed|={'item_id','certificate_id','code_id','format','filename'}
                for name in ('item_id','certificate_id','code_id'):uuid_value(value[name])
                if (value['format'] not in ('jpg','pdf') or not isinstance(value['filename'],str) or
                        not re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}\.'+value['format'],value['filename']) or
                        Path(row['target']).name!=value['filename']):raise ValueError()
            if set(value)!=allowed:raise ValueError()
            events=db.execute('SELECT * FROM delivery_events WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=? ORDER BY revision',key).fetchall()
            if len(events)!=row['revision']+1:raise ValueError()
            state=None
            for rev,event in enumerate(events):
                if event['revision']!=rev or event['from_state']!=state or event['to_state'] not in ('pending','failed','complete'):raise ValueError()
                if rev==0 and event['to_state']!='pending':raise ValueError()
                if event['to_state']=='complete' and not row['exclusive_absence']:raise ValueError()
                state=event['to_state']
            if state!=row['state'] or events[-1]['at']!=row['updated_at'] or events[0]['at']!=row['created_at']:raise ValueError()
            return DeliveryReceipt(key,state,row['revision'],bool(row['exclusive_absence']),row['document'])
        except (ValueError,KeyError,TypeError,AttributeError,IndexError):raise JournalError('invalid_delivery_record') from None

    def receipt(self,*key):
        with self._transaction() as db:
            self._check_schema(db)
            return self._receipt(db,db.execute('SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=?',key).fetchone())

    def deliveries(self,project,actor,batch_id):
        """Scoped durable publication/export boundaries, including pending/failed ones."""
        with self._transaction() as db:
            self._check_schema(db)
            return tuple(self._receipt(db,row) for row in db.execute(
                'SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? ORDER BY kind,target',
                (project,actor,batch_id)).fetchall())

    def begin_receipt(self,project,actor,batch_id,kind,target,document,absent):
        key=(project,actor,batch_id,kind,target);encoded=canonical(document)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            old=self._receipt(db,db.execute('SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=?',key).fetchone())
            if old:
                if old._document!=encoded:raise JournalError('delivery_collision')
                return old
            now=_now()
            db.execute('INSERT INTO delivery_receipts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (*key,encoded,digest(encoded),int(absent),'pending',0,now,now))
            db.execute('INSERT INTO delivery_events VALUES (?,?,?,?,?,?,?,?,?)',(*key,0,None,'pending',now))
            return self._receipt(db,db.execute('SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=?',key).fetchone())

    def update_receipt(self,record,state):
        if state not in ('pending','failed','complete'):raise JournalError('illegal_delivery_transition')
        with self._transaction(write=True) as db:
            self._check_schema(db)
            saved=self._receipt(db,db.execute('SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=?',record.key).fetchone())
            if saved!=record:raise JournalError('concurrent_change')
            now=_now()
            db.execute('UPDATE delivery_receipts SET state=?,revision=?,updated_at=? WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=? AND revision=?',
                (state,record.revision+1,now,*record.key,record.revision))
            db.execute('INSERT INTO delivery_events VALUES (?,?,?,?,?,?,?,?,?)',(*record.key,record.revision+1,record.state,state,now))
            return self._receipt(db,db.execute('SELECT * FROM delivery_receipts WHERE project=? AND actor=? AND batch_id=? AND kind=? AND target=?',record.key).fetchone())
