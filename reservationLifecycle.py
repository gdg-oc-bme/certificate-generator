"""Local lifecycle evidence is never a rendering or issuance mapping."""
from reservationIntent import canonical,digest,uuid_value

TAG='_local_registry_lifecycle'
FIELDS=('batch_id','state','registry_generation','intent_hash','year_valid','recovery_validation_required')


def validate_metadata(value):
    import re
    if not isinstance(value,dict) or not set(FIELDS)<=set(value):raise ValueError()
    for name in ('batch_id','registry_generation'):uuid_value(value[name])
    if value['state'] not in ('reserved','completed','expired','abandoned'):raise ValueError()
    if type(value['year_valid']) is not bool or type(value['recovery_validation_required']) is not bool:raise ValueError()
    if value['state']!='completed' and value['recovery_validation_required']:raise ValueError()
    if not isinstance(value['intent_hash'],str) or not re.fullmatch('[0-9a-fA-F]{64}',value['intent_hash']):raise ValueError()


def projection(intent,status,observed_generation):
    result={name:status[name] for name in FIELDS}
    result[TAG]={'version':1,'project':intent.project,'issuer_id':intent.issuer,'event_id':intent.request['event_id'],
        'observed_generation':observed_generation,'intent_sha256':digest(canonical(intent.document))}
    validate_projection(result,intent)
    return result


def validate_projection(value,intent=None,previous=None):
    validate_metadata(value)
    if set(value)!={*FIELDS,TAG} or value['state']=='completed':raise ValueError()
    proof=value[TAG]
    if set(proof)!={'version','project','issuer_id','event_id','observed_generation','intent_sha256'} or type(proof['version']) is not int or proof['version']!=1:raise ValueError()
    for field in ('issuer_id','event_id','observed_generation'):uuid_value(proof[field])
    import re
    if not isinstance(proof['intent_sha256'],str) or not re.fullmatch('[0-9a-f]{64}',proof['intent_sha256']):raise ValueError()
    if intent is not None:
        if (value['batch_id']!=intent.batch_id or value['registry_generation']!=intent.generation or
            proof['project']!=intent.project or proof['issuer_id']!=intent.issuer or proof['event_id']!=intent.request['event_id'] or
            proof['intent_sha256']!=digest(canonical(intent.document))):raise ValueError()
    if previous is not None and value['intent_hash']!=previous['intent_hash']:raise ValueError()
    if value['state']=='reserved' and proof['observed_generation']!=value['registry_generation']:raise ValueError()
