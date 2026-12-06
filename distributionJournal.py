"""Schema-4 outbound identity/attempt journal. No token or raw error persistence."""
from dataclasses import dataclass,field
import re
from issuanceJournal import IssuanceJournal
from recoveryJournal import JournalError,_now,_load_json
from reservationIntent import canonical,digest,uuid_value

DISTRIBUTION_SCHEMA=[
    '''CREATE TABLE outbound (identity TEXT PRIMARY KEY, project TEXT NOT NULL, issuer TEXT NOT NULL,
       document TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL,
       operation TEXT NOT NULL, evidence TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
    '''CREATE TABLE outbound_events (identity TEXT NOT NULL REFERENCES outbound(identity), revision INTEGER NOT NULL,
       from_state TEXT, to_state TEXT NOT NULL, operation TEXT NOT NULL, evidence TEXT, at TEXT NOT NULL,
       PRIMARY KEY(identity,revision))''',
    '''CREATE TRIGGER immutable_outbound BEFORE UPDATE OF identity,project,issuer,document,digest,created_at ON outbound
       BEGIN SELECT RAISE(ABORT,'immutable outbound identity'); END''',
    '''CREATE TRIGGER immutable_outbound_events_update BEFORE UPDATE ON outbound_events
       BEGIN SELECT RAISE(ABORT,'immutable outbound history'); END''',
    '''CREATE TRIGGER immutable_outbound_events_delete BEFORE DELETE ON outbound_events
       BEGIN SELECT RAISE(ABORT,'immutable outbound history'); END'''
]


@dataclass(frozen=True)
class OutboundRecord:
    identity:str
    state:str
    revision:int
    _document:str=field(repr=False)
    _operation:str=field(repr=False)
    evidence:str|None=field(repr=False)
    @property
    def document(self):return _load_json(self._document)
    @property
    def drive_creation(self):
        return _load_json(self.evidence) if self.state=='created_unverified' else None


def valid_external_id(value):
    return isinstance(value,str) and re.fullmatch('[A-Za-z0-9_-]{1,256}',value) is not None


def _validate_drive_creation(encoded):
    value=_load_json(encoded)
    if set(value)!={'file_id','byte_count','sha256','md5'} or canonical(value)!=encoded:
        raise ValueError()
    if value['file_id'] is not None and not valid_external_id(value['file_id']):raise ValueError()
    size=value['byte_count']
    if size is not None and (type(size) is not int or not 0<=size<10**19):raise ValueError()
    for key,length in (('sha256',64),('md5',32)):
        checksum=value[key]
        if checksum is not None and (not isinstance(checksum,str) or not re.fullmatch(f'[0-9a-f]{{{length}}}',checksum)):
            raise ValueError()
    return value


def _validate(document,operation):
    if set(document)!={'project','issuer','channel','certificate_id','code_id','recipient','sender','artifact','format','destination'}:raise ValueError()
    if document['channel'] not in ('gmail','drive') or document['format'] not in ('jpg','pdf'):raise ValueError()
    from urllib.parse import urlsplit
    origin=urlsplit(document['project'])
    if origin.scheme!='https' or not origin.netloc or origin.username or origin.password or origin.path or origin.query or origin.fragment:raise ValueError()
    for key in ('issuer','certificate_id','code_id'):uuid_value(document[key])
    for key in ('recipient','sender','artifact','destination'):
        if not isinstance(document[key],str) or not re.fullmatch('[0-9a-f]{64}',document[key]):raise ValueError()
    if set(operation)!={'batch_id','item_id','payload_sha256'}:raise ValueError()
    uuid_value(operation['batch_id']);uuid_value(operation['item_id'])
    if not isinstance(operation['payload_sha256'],str) or not re.fullmatch('[0-9a-f]{64}',operation['payload_sha256']):raise ValueError()


class DistributionJournal(IssuanceJournal):
    def __init__(self,path=None,*,timeout=1.0):
        super().__init__(path,timeout=timeout)
        with self._transaction(write=True) as db:
            if db.execute('PRAGMA user_version').fetchone()[0]==3:
                self._check_schema(db,version=3)
                for sql in DISTRIBUTION_SCHEMA:db.execute(sql)
                db.execute('PRAGMA user_version=4')
            self._check_schema(db,version=4)

    def _outbound(self,db,row):
        if row is None:return None
        try:
            document=_load_json(row['document']);operation=_load_json(row['operation'])
            _validate(document,operation)
            if (canonical(document)!=row['document'] or digest(row['document'])!=row['digest'] or
                row['identity']!=digest(row['document']) or (row['project'],row['issuer'])!=(document['project'],document['issuer'])):raise ValueError()
            events=db.execute('SELECT * FROM outbound_events WHERE identity=? ORDER BY revision',(row['identity'],)).fetchall()
            if type(row['revision']) is not int or len(events)!=row['revision']+1:raise ValueError()
            state=None
            creation=None
            for index,event in enumerate(events):
                if event['revision']!=index or event['from_state']!=state:raise ValueError()
                next_state=event['to_state'];op=_load_json(event['operation']);_validate(document,op)
                if canonical(op)!=event['operation']:raise ValueError()
                if next_state=='dispatching':
                    if state not in (None,'uncertain','rejected','succeeded','dispatching'):raise ValueError()
                    if event['evidence'] is not None:raise ValueError()
                    creation=None
                elif next_state=='created_unverified':
                    if state!='dispatching' or document['channel']!='drive':raise ValueError()
                    creation=_validate_drive_creation(event['evidence'])
                elif next_state=='succeeded':
                    if state not in ('dispatching','created_unverified') or not valid_external_id(event['evidence']):
                        raise ValueError()
                    if creation and creation['file_id'] not in (None,event['evidence']):raise ValueError()
                elif state!='dispatching' or next_state not in ('uncertain','rejected') or event['evidence'] is not None:
                    raise ValueError()
                state=next_state
            last=events[-1]
            if (row['state']!=state or row['operation']!=last['operation'] or row['evidence']!=last['evidence'] or
                row['updated_at']!=last['at'] or row['created_at']!=events[0]['at']):raise ValueError()
            return OutboundRecord(row['identity'],state,row['revision'],row['document'],row['operation'],row['evidence'])
        except (ValueError,TypeError,KeyError,IndexError,AttributeError):raise JournalError('invalid_outbound_record') from None

    def outbound(self,document):
        with self._transaction() as db:
            self._check_schema(db)
            return self._outbound(db,db.execute('SELECT * FROM outbound WHERE identity=? AND project=? AND issuer=?',
                (digest(canonical(document)),document['project'],document['issuer'])).fetchone())

    def begin_outbound(self,document,operation,*,reviewed=False):
        _validate(document,operation)
        encoded=canonical(document);key=digest(encoded);op=canonical(operation)
        with self._transaction(write=True) as db:
            self._check_schema(db)
            row=self._outbound(db,db.execute('SELECT * FROM outbound WHERE identity=?',(key,)).fetchone())
            if row and row.state=='created_unverified':raise JournalError('delivery_reconciliation_required')
            if row and (not reviewed or row._document!=encoded):raise JournalError('delivery_review_required')
            now=_now();rev=row.revision+1 if row else 0
            if row:
                db.execute("UPDATE outbound SET state='dispatching',revision=?,operation=?,evidence=NULL,updated_at=? WHERE identity=? AND revision=?",(rev,op,now,key,row.revision))
            else:
                db.execute('INSERT INTO outbound VALUES (?,?,?,?,?,?,?,?,?,?,?)',(key,document['project'],document['issuer'],encoded,key,'dispatching',0,op,None,now,now))
            db.execute('INSERT INTO outbound_events VALUES (?,?,?,?,?,?,?)',(key,rev,row.state if row else None,'dispatching',op,None,now))
            return self._outbound(db,db.execute('SELECT * FROM outbound WHERE identity=?',(key,)).fetchone())

    def finish_outbound(self,record,state,evidence=None):
        if not ((record.state=='dispatching' and state in ('succeeded','uncertain','rejected','created_unverified')) or
                (record.state=='created_unverified' and state=='succeeded')):
            raise JournalError('illegal_outbound_transition')
        with self._transaction(write=True) as db:
            self._check_schema(db)
            current=self._outbound(db,db.execute('SELECT * FROM outbound WHERE identity=?',(record.identity,)).fetchone())
            if current!=record:raise JournalError('concurrent_change')
            now=_now()
            db.execute('UPDATE outbound SET state=?,revision=?,evidence=?,updated_at=? WHERE identity=? AND revision=?',
                (state,record.revision+1,evidence,now,record.identity,record.revision))
            db.execute('INSERT INTO outbound_events VALUES (?,?,?,?,?,?,?)',
                (record.identity,record.revision+1,record.state,state,record._operation,evidence,now))
            return self._outbound(db,db.execute('SELECT * FROM outbound WHERE identity=?',(record.identity,)).fetchone())
