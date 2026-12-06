"""Immutable reservation documents and real, versioned asset fingerprints.

No files are rendered, no mutation is dispatched, and no tokens are serialized.
The profile pins actual baseline rendering inputs; it is not an issuance proof.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4
import re
import locale
import platform
import unicodedata
from PIL import Image, ImageFont, features

import certificateEditor as editor
from participantData import Participant


class IntentError(ValueError):
    def __init__(self):
        super().__init__('Reservation intent or rendering assets are invalid or unavailable.')


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def uuid_value(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise IntentError()


def _need(condition):
    if not condition:
        raise IntentError()


_FILES = {'template', 'latin_bold', 'latin_regular', 'arabic_bold', 'arabic_regular', 'renderer'}
_PACKAGES = ('pillow', 'arabic-reshaper', 'python-bidi')
_TEMPLATE = 'template_certificate_no_line.jpg'


def _fingerprint(path):
    path = Path(path).resolve(strict=True)
    h = sha256()
    size = 0
    with path.open('rb') as source:
        for block in iter(lambda: source.read(65536), b''):
            h.update(block)
            size += len(block)
    _need(size > 0)
    return {'path': str(path), 'sha256': h.hexdigest(), 'bytes': size}


def asset_manifest(template_key):
    """Only the selected bundled template supported by current official preparation.

    Fixed asset roles prevent this API becoming an arbitrary-file fingerprinting
    interface. Future custom-template support needs an explicit catalog contract.
    """
    try:
        _need(template_key == _TEMPLATE)
        paths = {'template': editor.resource_path(_TEMPLATE), 'latin_bold': editor.name_font_path,
            'latin_regular': editor.regular_font_path, 'arabic_bold': editor.arabic_name_font_path,
            'arabic_regular': editor.arabic_regular_font_path, 'renderer': editor.__file__}
        with Image.open(paths['template']) as template:
            _need(template.format == 'JPEG' and template.width > 0 and template.height > 0)
            template.verify()
        for role in ('latin_bold', 'latin_regular', 'arabic_bold', 'arabic_regular'):
            ImageFont.truetype(str(paths[role]), 20)
        return {'version': 1, 'files': {role: _fingerprint(path) for role, path in paths.items()},
                'packages': {name: version(name) for name in _PACKAGES},
                'engine': {'freetype': features.version_module('freetype2'),
                           'raqm': features.version_feature('raqm'), 'python': platform.python_version(),
                           'unicode': unicodedata.unidata_version, 'time_locale': locale.setlocale(locale.LC_TIME)}}
    except (OSError, ValueError, TypeError):
        raise IntentError() from None


def _validate_assets(assets):
    _need(isinstance(assets, dict) and set(assets) == {'version', 'files', 'packages', 'engine'}
          and type(assets['version']) is int and assets['version'] == 1)
    _need(set(assets['files']) == _FILES and set(assets['packages']) == set(_PACKAGES))
    for item in assets['files'].values():
        _need(set(item) == {'path', 'sha256', 'bytes'})
        _need(isinstance(item['path'], str) and Path(item['path']).is_absolute())
        _need(isinstance(item['sha256'], str) and re.fullmatch('[0-9a-f]{64}', item['sha256']))
        _need(type(item['bytes']) is int and item['bytes'] > 0)
    _need(all(isinstance(v, str) and v and len(v) < 128 for v in assets['packages'].values()))
    _need(set(assets['engine']) == {'freetype', 'raqm', 'python', 'unicode', 'time_locale'})
    _need(isinstance(assets['engine']['freetype'], str) and bool(assets['engine']['freetype']))
    _need(assets['engine']['raqm'] is None or isinstance(assets['engine']['raqm'], str))
    _need(all(isinstance(assets['engine'][k], str) and assets['engine'][k] for k in ('python', 'unicode', 'time_locale')))


def render_profile(assets):
    if isinstance(assets,dict) and assets.get('version') in (2,3):
        from officialProfile import official_profile
        try:
            return official_profile(assets)
        except RuntimeError:
            raise IntentError() from None
    _validate_assets(assets)
    # Paths may differ across installations; byte identity, sizes and versions
    # determine the profile, not a machine-specific absolute filename.
    identity = {'version': 1, 'files': {k: {f: v[f] for f in ('sha256', 'bytes')}
                for k, v in assets['files'].items()}, 'packages': assets['packages'], 'engine': assets['engine']}
    return 'gdg-assets-v1-' + digest(canonical(identity))


def verify_assets(assets):
    """Rehash before future rendering. Missing/changed bytes or versions block use."""
    if isinstance(assets,dict) and assets.get('version') in (2,3):
        from officialProfile import snapshot_assets
        try:
            snapshot_assets(assets)
            return
        except RuntimeError:
            raise IntentError() from None
    try:
        _validate_assets(assets)
        expected = asset_manifest(_TEMPLATE)
        _need(render_profile(expected) == render_profile(assets))
        # Verify persisted paths as well as the currently installed catalog.
        for role, item in assets['files'].items():
            _need(item['path'] == expected['files'][role]['path'])
            _need(_fingerprint(item['path']) == item)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise IntentError() from None


@dataclass(frozen=True)
class ReservationIntent:
    _json: str = field(repr=False)

    @classmethod
    def from_document(cls, data):
        try:
            _need(type(data['version']) is int and data['version'] in (1,2))
            expected={'version','batch_id','project','issuer','generation','request','assets'}
            _need(set(data)==(expected|{'regeneration'} if data['version']==2 else expected))
            for key in ('batch_id', 'issuer', 'generation'):
                uuid_value(data[key])
            origin = urlsplit(data['project'])
            _need(origin.scheme == 'https' and origin.netloc and not origin.username and not origin.password
                  and not origin.path and not origin.query and not origin.fragment)
            request = data['request']
            _need(set(request) == {'event_id', 'formats', 'items'})
            uuid_value(request['event_id'])
            _need(request['formats'] in (['jpg'], ['pdf'], ['jpg', 'pdf']))
            _need(isinstance(request['items'], list) and 1 <= len(request['items']) <= 500)
            profile = render_profile(data['assets'])
            ids, emails = set(), set()
            for item in request['items']:
                _need(set(item) == {'client_item_id', 'source_row', 'name', 'email', 'display_title',
                                   'display_date', 'template_key', 'template_sha256', 'render_profile'})
                uuid_value(item['client_item_id'])
                p = Participant(item['name'], item['email'], item['source_row'])
                _need(p.full_name == item['name'] and p.email == item['email'])
                _need(p.email_identity not in emails and item['client_item_id'] not in ids)
                emails.add(p.email_identity); ids.add(item['client_item_id'])
                _need(item['template_key'] == _TEMPLATE and item['render_profile'] == profile)
                baseline=data['assets']['baseline'] if data['assets']['version'] in (2,3) else data['assets']
                _need(item['template_sha256'] == baseline['files']['template']['sha256'])
                title = item['display_title']
                _need(isinstance(title, str) and len(title.encode('utf-16-le')) // 2 <= 1024
                      and not re.search(r'[\x00-\x1f\x7f]', title))
                if item['display_date'] is not None:
                    from datetime import date
                    _need(isinstance(item['display_date'], str) and date.fromisoformat(item['display_date']).isoformat() == item['display_date'])
            encoded = canonical({'batch_id': data['batch_id'], 'request': request}).encode('utf-8')
            _need(len(encoded) <= 2 * 1024 * 1024)
            if data['version']==2:
                from regenerationPreparation import validate_existing
                validate_existing(data['regeneration'],request['event_id'],data['assets'])
                _need(len(data['regeneration'])==len(request['items']))
                for item,original in zip(request['items'],data['regeneration']):
                    _need(all(item[k]==original['snapshot'][k] for k in ('name','email','display_title','display_date','template_key','template_sha256','render_profile')))
            return cls(canonical(data))
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, UnicodeError):
            raise IntentError() from None

    @property
    def document(self):
        return json.loads(self._json)

    @property
    def batch_id(self): return self.document['batch_id']
    @property
    def project(self): return self.document['project']
    @property
    def issuer(self): return self.document['issuer']
    @property
    def generation(self): return self.document['generation']
    @property
    def request(self): return self.document['request']
    @property
    def assets(self): return self.document['assets']

    @property
    def semantic_key(self):
        """Deduplicate unresolved identical preparation without replacing UUIDs."""
        value = self.document
        value.pop('batch_id')
        for item in value['request']['items']:
            item.pop('client_item_id')
        return digest(canonical(value))


def build_intent(preparer, prepared):
    """Call the real currency interface both before and after expensive hashing."""
    preparer.require_current(prepared)
    assets = asset_manifest(prepared.template_key)
    items = [{'client_item_id': str(uuid4()), 'name': p.full_name, 'email': p.email,
        'source_row': p.source_row, 'display_title': prepared.display_title, 'display_date': prepared.display_date,
        'template_key': prepared.template_key, 'template_sha256': assets['files']['template']['sha256'],
        'render_profile': render_profile(assets)} for p in prepared.participants]
    preparer.require_current(prepared)
    return ReservationIntent.from_document({'version': 1, 'batch_id': str(uuid4()),
        'project': preparer.auth.config.project_url, 'issuer': prepared.user_id,
        'generation': prepared.registry_generation,
        'request': {'event_id': prepared.event_id, 'formats': list(prepared.formats), 'items': items}, 'assets': assets})


def build_official_intent(preparer,prepared):
    """Explicit new official-v2 intents; never upgrades persisted v1 documents."""
    preparer.require_current(prepared)
    from officialProfile import preparation_assets
    assets=preparation_assets(prepared)
    from renderPreflight import preflight_prepared
    preflight_prepared(preparer,prepared,assets=assets)
    profile=render_profile(assets)
    items=[{'client_item_id':str(uuid4()),'name':p.full_name,'email':p.email,'source_row':p.source_row,
        'display_title':prepared.display_title,'display_date':prepared.display_date,
        'template_key':prepared.template_key,'template_sha256':assets['baseline']['files']['template']['sha256'],
        'render_profile':profile} for p in prepared.participants]
    prepared_lookups=getattr(prepared,'lookups',None)
    if prepared_lookups is not None:
        for item,original in zip(items,prepared_lookups):
            item.update({k:original['snapshot'][k] for k in ('name','email','display_title','display_date','template_key','template_sha256','render_profile')})
    preparer.require_current(prepared)
    document={'version':2 if prepared_lookups is not None else 1,'batch_id':str(uuid4()),
        'project':preparer.auth.config.project_url,'issuer':prepared.user_id,'generation':prepared.registry_generation,
        'request':{'event_id':prepared.event_id,'formats':list(prepared.formats),'items':items},'assets':assets}
    if prepared_lookups is not None:document['regeneration']=prepared_lookups
    return ReservationIntent.from_document(document)


def validate_mapping(intent, mapping, previous=None):
    """Validate coverage/provenance, preserving original existing snapshots.

    Event/issuer are absent from snapshots; the coordinator separately verifies
    them through authorized batch-list metadata before accepting first mappings.
    """
    try:
        _need('_local_registry_lifecycle' not in mapping)
        from registryClient import _batch
        _batch(mapping, 'issuance_rows' in mapping)
        request = intent.request
        _need(mapping['batch_id'] == intent.batch_id and mapping['registry_generation'] == intent.generation
              and set(mapping['formats']) == set(request['formats'])
              and len(mapping['items']) == len(request['items']))
        for key in ('item_id', 'certificate_id', 'code_id'):
            _need(len({i[key] for i in mapping['items']}) == len(mapping['items']))
        if previous is not None:
            _need(mapping['intent_hash'] == previous['intent_hash'])
        for index, (wanted, got) in enumerate(zip(request['items'], mapping['items'])):
            _need(got['client_item_id'] == wanted['client_item_id'] and got['source_row'] == wanted['source_row'])
            _need(got['name'] == wanted['name'] and got['email'].strip(' ').lower() == wanted['email'].lower())
            if intent.document['version']==2:
                original=intent.document['regeneration'][index]
                from registryTime import same_instant
                _need(got['kind']=='existing' and all(got[k]==original[k] for k in ('certificate_id','code_id','code'))
                    and same_instant(got['issued_at'],original['issued_at']))
                _need(all(got[k]==original['snapshot'][k] for k in ('name','email','display_title','display_date','template_key','template_sha256','render_profile')))
            if got['kind'] == 'new':
                expected_state = {'reserved': 'reserved', 'completed': 'issued',
                                  'abandoned': 'retired', 'expired': 'retired'}[mapping['state']]
                _need(got['code_state'] == expected_state)
                for key in ('email', 'display_title', 'display_date', 'template_key', 'template_sha256', 'render_profile'):
                    _need(got[key] == wanted[key])
            else:
                _need(got['code_state'] == 'issued' and got['issued_at'] is not None)
            if previous is not None:
                old = previous['items'][index]
                for key in ('client_item_id', 'item_id', 'certificate_id', 'code_id', 'code', 'kind',
                            'name', 'email', 'source_row', 'display_title', 'display_date',
                            'template_key', 'template_sha256', 'render_profile'):
                    _need(got[key] == old[key])
                if old['issued_at'] is not None:
                    from datetime import datetime
                    _need(got['issued_at'] is not None and
                        datetime.fromisoformat(got['issued_at'].replace('Z', '+00:00')) ==
                        datetime.fromisoformat(old['issued_at'].replace('Z', '+00:00')))
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise IntentError() from None
