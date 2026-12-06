"""Validation of authoritative completion and the SQL commit fingerprint v1."""
from datetime import datetime
from hashlib import sha256
import json
import re
from uuid import UUID


class ConfirmationError(RuntimeError):
    def __init__(self,code='confirmation_blocked',*,ambiguous=False):
        self.code,self.ambiguous=code,ambiguous
        super().__init__('Issuance confirmation: '+code)


def _need(value):
    if not value:raise ConfirmationError()


def validate_rows(rows):
    _need(isinstance(rows,list) and bool(rows))
    codes=set()
    for row in rows:
        _need(isinstance(row,dict) and set(row)=={'code','email','issued_at'})
        _need(isinstance(row['code'],str) and re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}',row['code']))
        _need(row['code'] not in codes);codes.add(row['code'])
        _need(isinstance(row['email'],str) and bool(row['email'].strip()))
        _need(isinstance(row['issued_at'],str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z',row['issued_at']))
        try:datetime.fromisoformat(row['issued_at'].replace('Z','+00:00'))
        except ValueError:raise ConfirmationError() from None
    return rows


def eligible_status(status,batch_id):
    """No local artifacts required. Historical generation is not a rejection."""
    try:
        from registryClient import _batch
        _batch(status,True)
        _need(status['batch_id']==batch_id and status['state']=='completed'
              and status['recovery_validation_required'] is False)
        rows=validate_rows(status['issuance_rows'])
        _need(len(rows)==len(status['items']))
        for key in ('item_id','client_item_id','certificate_id','code_id'):
            _need(len({str(UUID(i[key])) for i in status['items']})==len(status['items']))
        return rows
    except ConfirmationError:raise
    except (ValueError,TypeError,KeyError,AttributeError):raise ConfirmationError() from None


def _pg_jsonb(value):
    """Restricted ASCII-key/UUID/integer contract from migration 6, not general PG JSON.

    jsonb orders object keys by UTF-8 byte length then bytes and emits spaces.
    Manifest fields have no floating-point or arbitrary Unicode numeric values.
    """
    if isinstance(value,dict):
        return '{'+', '.join(json.dumps(k)+': '+_pg_jsonb(value[k]) for k in
            sorted(value,key=lambda k:(len(k.encode('utf-8')),k.encode('utf-8'))))+'}'
    if isinstance(value,list):return '['+', '.join(_pg_jsonb(v) for v in value)+']'
    return json.dumps(value,ensure_ascii=False,allow_nan=False)


def commit_fingerprint(manifest,snapshot):
    try:
        _need(set(manifest)=={'version','intent_hash','artifacts'} and type(manifest['version']) is int and manifest['version']==1)
        _need(isinstance(manifest['intent_hash'],str) and manifest['intent_hash'].lower()==snapshot['intent_hash'].lower())
        items={i['item_id'].lower():i for i in snapshot['items']}
        _need(isinstance(manifest['artifacts'],list) and len(manifest['artifacts'])==len(items)*len(snapshot['formats']))
        canonical=[];seen=set()
        for a in manifest['artifacts']:
            _need(set(a)=={'item_id','certificate_id','code_id','format','sha256','byte_count','filename'})
            item=items[str(UUID(a['item_id']))]
            _need(str(UUID(a['certificate_id']))==item['certificate_id'].lower() and str(UUID(a['code_id']))==item['code_id'].lower())
            _need(a['format'] in snapshot['formats'] and a['filename']==item['code']+'.'+a['format'])
            _need(type(a['byte_count']) is int and 0<a['byte_count']<2**53)
            _need(isinstance(a['sha256'],str) and re.fullmatch('[a-fA-F0-9]{64}',a['sha256']))
            key=item['item_id'],a['format'];_need(key not in seen);seen.add(key)
            canonical.append({**a,'item_id':str(UUID(a['item_id'])),'certificate_id':str(UUID(a['certificate_id'])),
                'code_id':str(UUID(a['code_id'])),'sha256':a['sha256'].lower(),'ordinal':item['ordinal']})
        canonical.sort(key=lambda a:(a['ordinal'],a['format']))
        value={'version':1,'intent_hash':manifest['intent_hash'].lower(),'artifacts':canonical}
        return sha256(_pg_jsonb(value).encode('utf-8')).hexdigest()
    except ConfirmationError:raise
    except (ValueError,KeyError,TypeError,AttributeError):raise ConfirmationError() from None


def validate_confirmation(record,manifest,status,previous=None):
    from reservationIntent import validate_mapping
    try:
        eligible_status(status,record.intent.batch_id)
        validate_mapping(record.intent,status,record.mapping)
        _need(status['commit_fingerprint_version']==1 and status['commit_hash']==commit_fingerprint(manifest,status))
        confirmed=datetime.fromisoformat(status['confirmed_at'].replace('Z','+00:00'))
        for item in status['items']:
            if item['kind']=='new':_need(datetime.fromisoformat(item['issued_at'].replace('Z','+00:00'))==confirmed)
        if previous is not None:
            for key in ('commit_hash','confirmed_at','issuance_rows','intent_hash','commit_fingerprint_version'):
                _need(status[key]==previous[key])
        return status
    except ConfirmationError:raise
    except (ValueError,KeyError,TypeError,AttributeError):raise ConfirmationError() from None


def registry_access(auth,client):
    if not client.uses_auth(auth):raise ConfirmationError('configuration_mismatch')
    lease=auth.lease();context=client.context
    if not context or context['mode']!='normal' or context['user_id']!=lease.user_id or context['role'] not in ('issuer','registry_admin'):
        raise ConfirmationError('authorization_required')
    return (auth.config.project_url,lease.user_id,context['registry_generation'],lease.revision,client.context_version)


def access_fence(auth,client,identity):
    if registry_access(auth,client)!=identity:raise ConfirmationError('authorization_changed',ambiguous=True)


def fresh_eligible(auth,client,batch_id):
    identity=registry_access(auth,client)
    status=client.get_batch_status(batch_id)
    access_fence(auth,client,identity)
    eligible_status(status,batch_id)
    return status,identity
