"""Narrow sealed-abandonment evidence in existing append-only journal events.

No manifest mutation, credential persistence or network calls. SQL schema unchanged.
"""
from recoveryJournal import JournalError,_load_json,_now
from reservationIntent import canonical,digest,uuid_value


def rejection_evidence(issue,dispatch,error,generation):
    if (error.code!='EVENT_UNAVAILABLE' or error.status!=409 or error.ambiguous or
            error.side_effect_possible or error.request_id is None):return None
    value={'version':1,'kind':'definitive_commit_rejection','code':error.code,'status':error.status,
        'request_id':error.request_id,'registry_generation':generation,'dispatch_revision':dispatch.revision,
        'manifest_sha256':digest(canonical(issue.manifest))}
    validate_rejection(value,issue.manifest,generation,dispatch.revision)
    return value


def validate_rejection(value,manifest,generation,dispatch_revision):
    if (not isinstance(value,dict) or set(value)!={'version','kind','code','status','request_id',
        'registry_generation','dispatch_revision','manifest_sha256'} or
        type(value['version']) is not int or value['version']!=1 or value['kind']!='definitive_commit_rejection' or
        value['code']!='EVENT_UNAVAILABLE' or type(value['status']) is not int or value['status']!=409 or
        value['registry_generation']!=generation or type(value['dispatch_revision']) is not int or
        value['dispatch_revision']!=dispatch_revision or value['manifest_sha256']!=digest(canonical(manifest))):raise ValueError()
    uuid_value(value['request_id']);uuid_value(value['registry_generation'])


def validate_event(db,source,document,event):
    value=_load_json(event['evidence'])
    if canonical(value)!=event['evidence']:raise ValueError()
    if value.get('kind')=='definitive_commit_rejection':
        if event['from_state']!='commit_dispatching' or event['to_state']!='commit_rejected' or event['reason']!='rejected':raise ValueError()
        validate_rejection(value,document['manifest'],source.intent.generation,event['revision']-1)
    elif value.get('kind')=='sealed_abandonment_review':
        if (set(value)!={'version','kind','manifest_sha256','rejection_revision','reservation_revision'} or
            type(value['version']) is not int or value['version']!=1 or
            event['to_state']!='confirmation_blocked' or event['reason']!='blocked' or event['from_state'] not in ('commit_rejected','confirmation_blocked') or
            value['manifest_sha256']!=digest(canonical(document['manifest'])) or
            type(value['rejection_revision']) is not int or not 0<value['rejection_revision']<event['revision'] or
            type(value['reservation_revision']) is not int):raise ValueError()
        rejected=db.execute('SELECT * FROM issuance_events WHERE batch_id=? AND revision=?',
            (source.intent.batch_id,value['rejection_revision'])).fetchone()
        if rejected is None or rejected['to_state']!='commit_rejected' or rejected['evidence'] is None:raise ValueError()
        validate_rejection(_load_json(rejected['evidence']),document['manifest'],source.intent.generation,rejected['revision']-1)
        if db.execute("SELECT 1 FROM issuance_events WHERE batch_id=? AND revision>? AND revision<? AND to_state IN ('commit_dispatching','confirmed')",
            (source.intent.batch_id,rejected['revision'],event['revision'])).fetchone():raise ValueError()
        boundary=db.execute('SELECT * FROM transitions WHERE batch_id=? AND revision=?',
            (source.intent.batch_id,value['reservation_revision'])).fetchone()
        if boundary is None or boundary['to_state']!='abandon_pending' or boundary['reason']!='abandon':raise ValueError()
    else:raise ValueError()


def _eligible(reader,db,record):
    from issuanceJournal import IssuanceJournal
    issue=IssuanceJournal._issue(reader,db,db.execute('SELECT * FROM issuance_intents WHERE batch_id=? AND project=? AND issuer=?',
        (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
    if issue is None or issue.state not in ('commit_rejected','confirmation_blocked'):raise JournalError('sealed_rejection_required')
    dispatch=db.execute("SELECT revision FROM issuance_events WHERE batch_id=? AND to_state='commit_dispatching' ORDER BY revision DESC LIMIT 1",
        (record.intent.batch_id,)).fetchone()
    rejected=db.execute('SELECT * FROM issuance_events WHERE batch_id=? AND revision=?',
        (record.intent.batch_id,dispatch['revision']+1)).fetchone() if dispatch else None
    if rejected is None or rejected['to_state']!='commit_rejected' or rejected['evidence'] is None:raise JournalError('sealed_rejection_required')
    try:validate_rejection(_load_json(rejected['evidence']),issue.manifest,record.intent.generation,dispatch['revision'])
    except (ValueError,TypeError,KeyError):raise JournalError('sealed_rejection_required') from None
    return issue,{'issue_revision':issue.revision,'rejection_revision':rejected['revision'],
        'rejection_sha256':digest(rejected['evidence']),'manifest_sha256':digest(canonical(issue.manifest))}


def eligibility(journal,record):
    with journal._transaction() as db:
        journal._check_schema(db)
        current=journal._record(db,db.execute('SELECT * FROM operations WHERE batch_id=? AND project=? AND issuer=?',
            (record.intent.batch_id,record.intent.project,record.intent.issuer)).fetchone())
        if current!=record:raise JournalError('concurrent_change')
        return _eligible(journal,db,record)[1]


def persist_review(reader,db,record,plan):
    """Called inside the same transaction that appends abandon_pending."""
    issue,token=_eligible(reader,db,record)
    if (plan is None or plan.batch_id!=record.intent.batch_id or plan.revision!=record.revision or
            plan._sealed!=token or record.mapping is None or plan._intent_hash!=record.mapping['intent_hash']):
        raise JournalError('stale_abandonment_review')
    evidence=canonical({'version':1,'kind':'sealed_abandonment_review','manifest_sha256':token['manifest_sha256'],
        'rejection_revision':token['rejection_revision'],'reservation_revision':record.revision+1})
    now=_now();checksum=digest(evidence)
    db.execute("UPDATE issuance_intents SET state='confirmation_blocked',revision=?,evidence=?,evidence_digest=?,updated_at=? WHERE batch_id=? AND revision=?",
        (issue.revision+1,evidence,checksum,now,issue.batch_id,issue.revision))
    db.execute('INSERT INTO issuance_events VALUES (?,?,?,?,?,?,?,?)',
        (issue.batch_id,issue.revision+1,issue.state,'confirmation_blocked','blocked',evidence,checksum,now))
