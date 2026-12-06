"""Authenticated registry-v1 client. No retries, UUID allocation or orchestration.

Configuration and authentication must belong to the same immutable project.
Call get_context after sign-in/refresh. Batch history retains its original
generation; only context establishes the generation sent on subsequent requests.
"""
from copy import deepcopy
from datetime import date, datetime
import re
import threading
from uuid import UUID

from registryTransport import RegistryError


def _require(condition):
    if not condition:
        raise ValueError('invalid contract')


def _obj(value, fields):
    _require(isinstance(value, dict) and set(fields) <= value.keys())


def _uuid(value):
    _require(isinstance(value, str) and re.fullmatch(
        r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', value))
    UUID(value)


def _text(value, *, blank=False):
    _require(isinstance(value, str) and (blank or bool(value.strip()))
             and not re.search(r'[\x00-\x1f\x7f]', value))


def _integer(value, minimum=0, maximum=None):
    _require(type(value) is int and value >= minimum and (maximum is None or value <= maximum))


def _boolean(value):
    _require(type(value) is bool)


def _hash(value):
    _require(isinstance(value, str) and re.fullmatch('[0-9a-fA-F]{64}', value))


def _code(value):
    _require(isinstance(value, str) and re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}', value))


def _timestamp(value, nullable=False):
    if nullable and value is None:
        return
    _text(value)
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    _require(parsed.tzinfo is not None)


def _display_date(value):
    if value is not None:
        _require(isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value))
        date.fromisoformat(value)


def _capacity(value):
    _obj(value, ('year', 'reserved', 'issued', 'retired', 'available'))
    _integer(value['year'], 1, 9999)
    for key in ('reserved', 'issued', 'retired', 'available'):
        _integer(value[key], 0, 10000)
    _require(sum(value[k] for k in ('reserved', 'issued', 'retired', 'available')) == 10000)


def _formats(value):
    _require(isinstance(value, list) and bool(value) and len(value) <= 2
             and all(type(v) is str and v in ('jpg', 'pdf') for v in value)
             and len(value) == len(set(value)))


def _snapshot(value):
    _obj(value, ('name', 'email', 'display_title', 'display_date', 'template_key', 'template_sha256', 'render_profile'))
    for key in ('name', 'email', 'template_key', 'render_profile'):
        _text(value[key])
    _text(value['display_title'], blank=True)
    _display_date(value['display_date'])
    _hash(value['template_sha256'])


def _state(value):
    _require(value in ('reserved', 'completed', 'abandoned', 'expired'))


def _batch(value, extended):
    _obj(value, ('batch_id', 'state', 'registry_generation', 'intent_hash', 'formats', 'stale',
                 'year_valid', 'items', 'capacity'))
    _uuid(value['batch_id'])
    _uuid(value['registry_generation'])  # Historical provenance, never adopted as fence.
    _state(value['state'])
    _hash(value['intent_hash'])
    _formats(value['formats'])
    _boolean(value['stale'])
    _boolean(value['year_valid'])
    _capacity(value['capacity'])
    items = value['items']
    _require(isinstance(items, list) and 1 <= len(items) <= 500)
    seen = set()
    clients = set()
    codes = set()
    for ordinal, item in enumerate(items, 1):
        _obj(item, ('item_id', 'client_item_id', 'ordinal', 'source_row', 'certificate_id', 'code',
                    'code_id', 'kind', 'code_state', 'issued_at'))
        _snapshot(item)
        for key in ('item_id', 'client_item_id', 'certificate_id', 'code_id'):
            _uuid(item[key])
        _integer(item['ordinal'], 1)
        _require(item['ordinal'] == ordinal)
        if item['source_row'] is not None:
            _integer(item['source_row'], 2)
        _code(item['code'])
        _require(item['kind'] in ('new', 'existing') and item['code_state'] in ('reserved', 'issued', 'retired'))
        _timestamp(item['issued_at'], nullable=True)
        _require((item['issued_at'] is not None) == (item['code_state'] == 'issued'))
        _require(item['item_id'] not in seen and item['client_item_id'] not in clients and item['code'] not in codes)
        seen.add(item['item_id']); clients.add(item['client_item_id']); codes.add(item['code'])
        if value['state'] == 'completed':
            _require(item['code_state'] == 'issued')
    if not extended:
        _require(not set(value).intersection({'issuance_rows', 'confirmed_at', 'commit_hash',
                    'commit_fingerprint_version', 'recovery_validation_required'}))
        return
    _obj(value, ('confirmed_at', 'commit_hash', 'commit_fingerprint_version',
                 'recovery_validation_required', 'issuance_rows'))
    _boolean(value['recovery_validation_required'])
    _integer(value['commit_fingerprint_version'], 1, 1)
    completed = value['state'] == 'completed'
    _timestamp(value['confirmed_at'], nullable=not completed)
    if completed:
        _hash(value['commit_hash'])
    else:
        _require(value['confirmed_at'] is None and value['commit_hash'] is None
                 and not value['recovery_validation_required'])
    rows = value['issuance_rows']
    _require(isinstance(rows, list))
    if not completed or value['recovery_validation_required']:
        _require(rows == [])
    else:
        _require(len(rows) == len(items))
        for row, item in zip(rows, items):
            _obj(row, ('code', 'email', 'issued_at'))
            _require(set(row) == {'code', 'email', 'issued_at'})
            _timestamp(row['issued_at'])
            _require(row['code'] == item['code'] and row['email'] == item['email'])
            _require(datetime.fromisoformat(row['issued_at'].replace('Z', '+00:00')) ==
                     datetime.fromisoformat(item['issued_at'].replace('Z', '+00:00')))


def _context(value, user):
    _obj(value, ('user_id', 'role', 'registry_generation', 'mode', 'events', 'events_truncated',
                 'formats', 'certificate_types', 'max_batch_items', 'daily_new_code_limit', 'capacity'))
    _uuid(value['user_id']); _uuid(value['registry_generation'])
    _require(value['user_id'].lower() == user.lower() and value['role'] in ('issuer', 'registry_admin'))
    _require(value['mode'] == 'normal')
    _formats(value['formats'])
    _require(value['certificate_types'] == ['participation'])
    _integer(value['max_batch_items'], 1, 500); _integer(value['daily_new_code_limit'], 1, 10000)
    _capacity(value['capacity']); _boolean(value['events_truncated'])
    _require(isinstance(value['events'], list) and len(value['events']) <= 200)
    for event in value['events']:
        _obj(event, ('id', 'event_key', 'internal_label', 'display_title', 'display_date', 'state'))
        _uuid(event['id']); _text(event['event_key']); _text(event['internal_label'])
        _text(event['display_title'], blank=True); _display_date(event['display_date'])
        _require(event['state'] in ('active', 'closed'))


# Only known contract rejections establish a definitive API outcome. A rollover
# rejection may commit retirement. Unknown/5xx service failures never prove rollback.
_DEFINITIVE = {
    'INVALID_REQUEST': (400, 422), 'UNAUTHENTICATED': (401,), 'FORBIDDEN': (403,),
    'BATCH_NOT_FOUND': (404,), 'IDEMPOTENCY_CONFLICT': (409,), 'COMMIT_CONFLICT': (409,),
    'CERTIFICATE_BUSY': (409,), 'ISSUER_BUSY': (409,), 'YEAR_EXHAUSTED': (409,),
    'BATCH_EXPIRED_OR_YEAR_CHANGED': (409,), 'BATCH_COMPLETED': (409,),
    'GENERATION_CHANGED': (409,), 'EVENT_UNAVAILABLE': (409,), 'CONTENT_CONFLICT': (409,),
    'REQUEST_TOO_LARGE': (413,), 'INCOMPLETE_MANIFEST': (422,), 'ALLOCATION_LIMIT': (429,),
    'REGISTRY_MAINTENANCE': (503,), 'RECOVERY_REQUIRED': (503,), 'REGISTRY_RECOVERY_MODE': (503,),
}
_CATEGORIES = {'UNAUTHENTICATED': 'authentication', 'FORBIDDEN': 'forbidden',
    'GENERATION_CHANGED': 'generation_changed', 'RECOVERY_REQUIRED': 'recovery_required',
    'REGISTRY_RECOVERY_MODE': 'recovery_required', 'REGISTRY_MAINTENANCE': 'maintenance',
    'ALLOCATION_LIMIT': 'allocation_limit'}


class RegistryClient:
    """Pass existing batch UUIDs/requests/manifests; this layer creates none.

    Instantiate a new matched config/auth/client pair to change configuration.
    `context` is a defensive copy, None when stale. No mutation is ever retried.
    All methods return validated dictionaries, preserving authoritative strings.
    """
    def __init__(self, config, auth, transport):
        if config != auth.config:
            raise RegistryError('configuration', 'CONFIGURATION_MISMATCH')
        self._config, self._auth, self._transport = config, auth, transport
        self._lock = threading.RLock()
        self._epoch, self._context, self._revision = 0, None, None

    @property
    def context_version(self):
        """Monotonic local fence, including replacement with identical context."""
        with self._lock:
            return self._epoch

    def uses_auth(self, auth):
        """Identity check for coordinators; never forwards tokens between services."""
        return self._auth is auth

    @property
    def context(self):
        with self._lock:
            if self._revision != self._auth.revision:
                return None
            return deepcopy(self._context)

    def invalidate_context(self):
        with self._lock:
            self._epoch += 1
            self._context = self._revision = None

    def _current(self, lease, epoch):
        return self._auth.revision == lease.revision and self._epoch == epoch

    def _call(self, method, path, validator, *, body=None, mutation=False, context=False):
        lease = self._auth.lease()
        with self._lock:
            if context:
                self.invalidate_context()
            elif self._context is None or self._revision != lease.revision:
                raise RegistryError('context_required')
            epoch = self._epoch
            headers = {'apikey': self._config.publishable_key, 'Authorization': 'Bearer ' + lease.access_token}
            if not context:
                headers['X-Registry-Generation'] = self._context['registry_generation']
            if method == 'POST':
                headers['Content-Type'] = 'application/json'
            if not self._current(lease, epoch):
                raise RegistryError('session_changed')
        try:
            response = self._transport.request(method, self._config.edge_url + path, headers=headers, body=body)
            payload = response.data
            if response.status != 200:
                code = payload.get('error', {}).get('code') if isinstance(payload, dict) and isinstance(payload.get('error'), dict) else None
                if not isinstance(code, str) or code not in {*_DEFINITIVE, 'SERVICE_UNAVAILABLE'}:
                    code = None
                request_id = (payload.get('request_id') if isinstance(payload, dict) else None) or response.request_id
                envelope_valid = False
                try:
                    _require(set(payload) == {'error', 'request_id'} and set(payload['error']) == {'code'})
                    _uuid(payload['request_id'])
                    envelope_valid = True
                except (ValueError, TypeError, KeyError):
                    pass
                definitive = envelope_valid and code in _DEFINITIVE and response.status in _DEFINITIVE[code]
                # A missing-status claim authorizes exact-intent replay only
                # when it comes from a valid registry 404 envelope.
                if code == 'BATCH_NOT_FOUND' and not definitive:
                    code = None
                # The gateway can reject authentication before the handler runs.
                if response.status == 401:
                    definitive = True
                category = _CATEGORIES.get(code, 'server_failure' if response.status >= 500 else
                    ('authentication' if response.status == 401 else 'conflict' if response.status == 409 else
                     'invalid_request' if response.status in (400, 413, 422) else 'unexpected_response'))
                raise RegistryError(category, code, response.status, request_id,
                    ambiguous=mutation and not definitive,
                    side_effect_possible=code == 'BATCH_EXPIRED_OR_YEAR_CHANGED')
            try:
                _obj(payload, ('data', 'request_id'))
                _uuid(payload['request_id'])
                _require('error' not in payload)
                validator(payload['data'])
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                raise RegistryError('malformed_response', status=response.status,
                                    request_id=response.request_id, ambiguous=mutation) from None
            with self._lock:
                if not self._current(lease, epoch):
                    raise RegistryError('session_changed', ambiguous=mutation)
                if context:
                    self._context, self._revision = deepcopy(payload['data']), lease.revision
                return deepcopy(payload['data'])
        except RegistryError as error:
            with self._lock:
                if not self._current(lease, epoch):
                    raise RegistryError('session_changed', status=error.status,
                        request_id=error.request_id, ambiguous=mutation) from None
                if error.code in ('GENERATION_CHANGED', 'RECOVERY_REQUIRED', 'REGISTRY_RECOVERY_MODE',
                                  'REGISTRY_MAINTENANCE', 'UNAUTHENTICATED', 'FORBIDDEN') or error.status == 401:
                    self.invalidate_context()
            uncertain = mutation and (error.ambiguous or error.category in
                ('timeout', 'connectivity', 'malformed_response', 'unexpected_response', 'server_failure'))
            raise RegistryError(error.category, error.code, error.status, error.request_id,
                ambiguous=uncertain, side_effect_possible=error.side_effect_possible) from None

    @staticmethod
    def _input(validator):
        try:
            validator()
        except (ValueError, TypeError, KeyError, AttributeError):
            raise RegistryError('invalid_request', 'INVALID_REQUEST') from None

    def get_context(self):
        """Authenticate issuer authority; invalidates previous context before I/O."""
        return self._call('GET', '/context', lambda d: _context(d, self._auth.lease().user_id), context=True)

    def lookup_certificate(self, query):
        def validate_input():
            _require(isinstance(query, dict))
            if set(query) == {'code'}:
                _code(query['code'])
            else:
                _obj(query, ('event_id', 'email'))
                _require(set(query) <= {'event_id', 'email', 'certificate_type'})
                _uuid(query['event_id']); _text(query['email'])
                _require(query.get('certificate_type', 'participation') == 'participation')
        self._input(validate_input)
        def validate(d):
            _obj(d, ('found',)); _boolean(d['found'])
            if d['found']:
                _obj(d, ('certificate_id', 'code_id', 'code', 'event_id', 'issued_at', 'snapshot'))
                for k in ('certificate_id', 'code_id', 'event_id'):
                    _uuid(d[k])
                _code(d['code']); _timestamp(d['issued_at']); _snapshot(d['snapshot'])
        return self._call('POST', '/certificates/lookup', validate, body=deepcopy(query))

    def reserve_batch(self, batch_id, request):
        def validate():
            _uuid(batch_id); _obj(request, ('event_id', 'formats', 'items'))
            _require(set(request) == {'event_id', 'formats', 'items'})
            _uuid(request['event_id']); _formats(request['formats'])
            _require(isinstance(request['items'], list) and 1 <= len(request['items']) <= 500)
            ids, emails = set(), set()
            for item in request['items']:
                _obj(item, ('client_item_id', 'name', 'email', 'template_key', 'template_sha256', 'render_profile'))
                _require(set(item) <= {'client_item_id', 'name', 'email', 'template_key', 'template_sha256',
                                      'render_profile', 'source_row', 'display_title', 'display_date'})
                _uuid(item['client_item_id']); _hash(item['template_sha256'])
                for k in ('name', 'email', 'template_key', 'render_profile'):
                    _text(item[k])
                if item.get('source_row') is not None:
                    _integer(item['source_row'], 2)
                if 'display_title' in item:
                    _text(item['display_title'], blank=True)
                _display_date(item.get('display_date'))
                identity = item['email'].strip().lower()
                _require(identity not in emails and item['client_item_id'].lower() not in ids)
                emails.add(identity); ids.add(item['client_item_id'].lower())
        self._input(validate)
        return self._call('POST', '/batches', lambda d: self._batch_result(d, batch_id, False),
                          body={'batch_id': batch_id, 'request': deepcopy(request)}, mutation=True)

    def list_batches(self, *, limit=25, offset=0, state=None):
        def validate_input():
            _integer(limit, 1, 100); _integer(offset, 0, 10000)
            if state is not None:
                _state(state)
        self._input(validate_input)
        def validate(d):
            _obj(d, ('batches', 'next_offset'))
            _require(isinstance(d['batches'], list) and len(d['batches']) <= limit)
            if d['next_offset'] is not None:
                _integer(d['next_offset'], 0, 10000)
                _require(d['next_offset'] == offset + limit)
            for row in d['batches']:
                _obj(row, ('id', 'event_id', 'issuer_id', 'state', 'created_at', 'review_after',
                           'confirmed_at', 'registry_generation', 'stale'))
                for k in ('id', 'event_id', 'issuer_id', 'registry_generation'):
                    _uuid(row[k])
                _state(row['state']); _boolean(row['stale'])
                _timestamp(row['created_at']); _timestamp(row['review_after'])
                _timestamp(row['confirmed_at'], nullable=row['state'] != 'completed')
        path = f'/batches?limit={limit}&offset={offset}' + (f'&state={state}' if state else '')
        return self._call('GET', path, validate)

    @staticmethod
    def _batch_result(data, batch_id, extended):
        _batch(data, extended)
        _require(data['batch_id'].lower() == batch_id.lower())

    def get_batch_status(self, batch_id):
        self._input(lambda: _uuid(batch_id))
        return self._call('GET', '/batches/' + batch_id, lambda d: self._batch_result(d, batch_id, True))

    def get_batch_lifecycle(self,batch_id):
        """Same GET endpoint, minimal validated metadata for safe lifecycle exits.

        It intentionally grants no rendering/completion/export capability.
        Ownership/event are separately verified through authenticated list summaries.
        """
        self._input(lambda:_uuid(batch_id))
        from reservationLifecycle import FIELDS,validate_metadata
        def validate(value):
            validate_metadata(value)
            _require(value['batch_id']==batch_id)
        result=self._call('GET','/batches/'+batch_id,validate)
        return {field:result[field] for field in FIELDS}

    def commit_batch(self, batch_id, manifest):
        def validate():
            _uuid(batch_id); _obj(manifest, ('version', 'intent_hash', 'artifacts'))
            _require(set(manifest) == {'version', 'intent_hash', 'artifacts'})
            _integer(manifest['version'], 1, 1); _hash(manifest['intent_hash'])
            _require(isinstance(manifest['artifacts'], list) and 1 <= len(manifest['artifacts']) <= 1000)
            for a in manifest['artifacts']:
                _obj(a, ('item_id', 'certificate_id', 'code_id', 'format', 'sha256', 'byte_count', 'filename'))
                _require(len(a) == 7)
                for k in ('item_id', 'certificate_id', 'code_id'):
                    _uuid(a[k])
                _require(a['format'] in ('jpg', 'pdf'))
                _hash(a['sha256']); _integer(a['byte_count'], 1, 2**53 - 1)
                _require(isinstance(a['filename'], str) and re.fullmatch(r'GDG-\d{4}-\d{4}\.' + a['format'], a['filename']))
        self._input(validate)
        def result(d):
            self._batch_result(d, batch_id, True)
            _require(d['state'] == 'completed' and not d['recovery_validation_required'])
        return self._call('POST', '/batches/' + batch_id + '/commit', result, body=deepcopy(manifest), mutation=True)

    def abandon_batch(self, batch_id):
        self._input(lambda: _uuid(batch_id))
        def result(d):
            self._batch_result(d, batch_id, False)
            _require(d['state'] in ('abandoned', 'expired'))
        return self._call('POST', '/batches/' + batch_id + '/abandon', result, body={}, mutation=True)
