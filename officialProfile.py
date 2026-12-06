"""Official rendering profiles and historical v2 source verification."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import officialProfileV3 as _v3
from officialProfileV3 import (
    ARCHIVE,
    CONTRACT,
    OfficialRenderError,
    SOURCE_SHA,
    official_profile,
    require_source_runtime,
    source_bytes,
    source_fingerprint,
)
from reservationIntent import asset_manifest


def _require_profile_origin():
    if Path(_v3.__file__).resolve().parent != Path(__file__).resolve().parent:
        raise OfficialRenderError('rendering_source_origin_mismatch')


def _historical_catalog(template_key):
    _require_profile_origin()
    renderer = _v3._implementation()
    baseline = asset_manifest(template_key)
    editor = baseline['files']['renderer']
    archived = {name: _v3._archive(name) for name in ARCHIVE}
    editor_source = archived['certificateEditor'][1]
    if source_bytes(Path(editor['path']).read_bytes()) != source_bytes(editor_source):
        raise OfficialRenderError('historical_renderer_unavailable')
    if source_bytes(Path(renderer.__file__).read_bytes()) != source_bytes(archived['officialRenderer'][1]):
        raise OfficialRenderError('historical_renderer_unavailable')
    editor.update(sha256=ARCHIVE['certificateEditor'], bytes=len(editor_source))
    official = {
        name: {'path': str(archived[name][0].resolve()), 'sha256': ARCHIVE[name], 'bytes': len(archived[name][1])}
        for name in ('officialProfile', 'officialRenderer')
    }
    return {
        'version': 2, 'baseline': baseline, 'official': official, 'contract': deepcopy(CONTRACT)
    }, editor_source


def official_manifest(template_key):
    """Describe the original v2 identity using verified byte-exact source evidence."""
    try:
        return _historical_catalog(template_key)[0]
    except (OSError, ValueError, TypeError):
        raise OfficialRenderError() from None


def current_manifest(template_key):
    _require_profile_origin()
    return _v3.current_manifest(template_key)


def preparation_assets(prepared):
    lookups = getattr(prepared, 'lookups', None)
    if lookups and all(v['snapshot']['render_profile'].startswith('gdg-official-v2-') for v in lookups):
        return official_manifest(prepared.template_key)
    return current_manifest(prepared.template_key)


def snapshot_assets(assets):
    _require_profile_origin()
    if not isinstance(assets, dict) or assets.get('version') != 2:
        return _v3.snapshot_assets(assets)
    try:
        expected, editor_source = _historical_catalog('template_certificate_no_line.jpg')
        if official_profile(expected) != official_profile(assets):
            raise OfficialRenderError('unsupported_historical_snapshot')
        blobs = {}
        for role, entry in expected['baseline']['files'].items():
            data = editor_source if role == 'renderer' else Path(entry['path']).read_bytes()
            if len(data) != entry['bytes'] or sha256(data).hexdigest() != entry['sha256']:
                raise OfficialRenderError()
            blobs[role] = data
        # The original snapshot compiles the captured editor bytes with the local
        # catalog's filename so its font paths resolve independently of checkout.
        frozen = _v3._original_profile()['AssetSnapshot'](expected, blobs)
        frozen._assets = deepcopy(assets)
        return frozen
    except OfficialRenderError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        raise OfficialRenderError() from None


def diagnostics():
    _require_profile_origin()
    return _v3.diagnostics()


if __name__ == '__main__':
    import json
    try:
        print(json.dumps(diagnostics(), sort_keys=True, indent=2))
    except OfficialRenderError as error:
        print(json.dumps({'official_available': False, 'reason': error.code}))
