"""Verified source-only profiles. v2 raw bytes; v3 UTF-8/LF sources."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import platform
import sys
from PIL import features
from reservationIntent import asset_manifest,canonical,digest,_validate_assets,_fingerprint

CONTRACT={'version':2,'reference':[2048,1447],'origin':[115,1385],
    'bounds':[90,1370,1080,1435],'font_size':24,'font_role':'latin_regular',
    'color':[60,64,67],'label':'Certificate ID: ','jpg_quality':95,
    'pdf_canvas':[3508,2480],'pdf_dpi':300,'pdf_quality':90,'pdf_subsampling':0,'pdf_optimize':True}
ARCHIVE={'officialProfile':'21205f8b7fe14d97ee772fe6c0c7389fc11d6c28552cd1c1f75382bc72e180b4',
    'officialRenderer':'4adbfa7ffea47fdf8251994daf98ab12a5f18723f5158c63b5c9840388f16da7',
    'certificateEditor':'f99babe62dbe18bc6e83eb8cc7cf54386afa24318131a5cdee53590c37e6e125'}


class OfficialRenderError(RuntimeError):
    def __init__(self,code='unsupported_or_changed_assets'):
        self.code=code;super().__init__('Official staging: '+code)


def source_bytes(data):
    data.decode('utf-8')
    return data.replace(b'\r\n',b'\n')


def source_fingerprint(data):
    value=source_bytes(data)
    return {'sha256':sha256(value).hexdigest(),'bytes':len(value)}


SOURCE_SHA=None if getattr(sys,'frozen',False) else source_fingerprint(Path(__file__).read_bytes())['sha256']
_original=None


def require_source_runtime():
    if getattr(sys,'frozen',False):raise OfficialRenderError('official_frozen_build_unavailable')
    if sys.platform!='win32':raise OfficialRenderError('unsupported_staging_platform')


def _archive(name):
    path=Path(__file__).parent/'rendering'/'official-v2'/(name+'.source')
    data=path.read_bytes()
    if sha256(data).hexdigest()!=ARCHIVE[name]:raise OfficialRenderError('historical_source_unavailable')
    return path,data


def _original_profile():
    global _original
    if _original is None:
        path,data=_archive('officialProfile')
        namespace={'__file__':str(path),'__name__':'gdg_verified_original_profile'}
        exec(compile(data,str(path),'exec'),namespace)
        _original=namespace
    return _original


def _source_entry(path,*,raw_sha=None,canonical_sha=None):
    path=Path(path).resolve(strict=True)
    data=path.read_bytes();identity=source_fingerprint(data)
    if ((raw_sha is not None and sha256(data).hexdigest()!=raw_sha) or
        (canonical_sha is not None and identity['sha256']!=canonical_sha)):
        raise OfficialRenderError('rendering_source_changed')
    return {'path':str(path),**identity}


def _implementation():
    require_source_runtime()
    import officialRenderer
    import certificateEditor
    root=Path(__file__).resolve().parent
    if any(Path(module.__file__).resolve().parent!=root for module in (officialRenderer,certificateEditor)):
        raise OfficialRenderError('rendering_source_origin_mismatch')
    if (_source_entry(__file__)['sha256']!=SOURCE_SHA or
        _fingerprint(officialRenderer.__file__)['sha256']!=officialRenderer.SOURCE_SHA):
        raise OfficialRenderError('rendering_source_changed')
    return officialRenderer


def official_manifest(template_key):
    """Compatibility v2 catalog; exact archived sources, never a v2 upgrade."""
    try:
        _implementation();base=asset_manifest(template_key)
        original_path=base['files']['renderer']['path']
        base['files']['renderer']=_fingerprint(_archive('certificateEditor')[0])
        base['files']['renderer']['path']=original_path
        return {'version':2,'baseline':base,'official':{k:_fingerprint(_archive(k)[0]) for k in ('officialProfile','officialRenderer')},
            'contract':deepcopy(CONTRACT)}
    except (OSError,ValueError,TypeError):raise OfficialRenderError() from None


def current_manifest(template_key):
    """Future issuance: canonical sources, original binary assets and engines."""
    try:
        renderer=_implementation();base=asset_manifest(template_key)
        base['files']['renderer']=_source_entry(base['files']['renderer']['path'])
        return {'version':3,'baseline':base,'official':{'officialProfile':_source_entry(__file__,canonical_sha=SOURCE_SHA),
            'officialRenderer':_source_entry(renderer.__file__,raw_sha=renderer.SOURCE_SHA)},'contract':deepcopy(CONTRACT),'source_fingerprint':'utf8-lf-v1',
            'encoding':{'jpeg':features.version_codec('jpg'),'zlib':features.version_codec('zlib'),
                'python_implementation':platform.python_implementation(),'machine':platform.machine(),'byteorder':sys.byteorder}}
    except (OSError,ValueError,TypeError):raise OfficialRenderError() from None


def _validate(assets):
    if assets.get('version')==2:
        _original_profile()['_validate'](assets);return
    if (type(assets.get('version')) is not int or assets['version']!=3 or
        set(assets)!={'version','baseline','official','contract','source_fingerprint','encoding'} or
        assets['source_fingerprint']!='utf8-lf-v1' or assets['contract']!=CONTRACT):raise OfficialRenderError()
    _validate_assets(assets['baseline'])
    legacy={k:assets[k] for k in ('baseline','official','contract')};legacy['version']=2
    _original_profile()['_validate'](legacy)
    if (set(assets['encoding'])!={'jpeg','zlib','python_implementation','machine','byteorder'} or
        any(not isinstance(v,str) or not v or len(v)>128 for v in assets['encoding'].values())):raise OfficialRenderError()


def official_profile(assets):
    try:
        _validate(assets)
        if assets['version']==2:return _original_profile()['official_profile'](assets)
        identity={k:assets[k] for k in ('version','contract','source_fingerprint','encoding')}
        identity['baseline']={k:assets['baseline'][k] for k in ('version','packages','engine')}
        identity['baseline']['files']={k:{f:v[f] for f in ('sha256','bytes')} for k,v in assets['baseline']['files'].items()}
        identity['official']={k:{f:v[f] for f in ('sha256','bytes')} for k,v in assets['official'].items()}
        return 'gdg-official-v3-'+digest(canonical(identity))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):raise OfficialRenderError() from None


def preparation_assets(prepared):
    lookups=getattr(prepared,'lookups',None)
    if lookups and all(v['snapshot']['render_profile'].startswith('gdg-official-v2-') for v in lookups):
        return official_manifest(prepared.template_key)
    return current_manifest(prepared.template_key)


def snapshot_assets(assets):
    try:
        _validate(assets);renderer=_implementation()
        expected=(official_manifest if assets['version']==2 else current_manifest)('template_certificate_no_line.jpg')
        if official_profile(expected)!=official_profile(assets):raise OfficialRenderError('unsupported_historical_snapshot')
        if assets['version']==2 and source_bytes(Path(renderer.__file__).read_bytes())!=source_bytes(_archive('officialRenderer')[1]):
            raise OfficialRenderError('historical_renderer_unavailable')
        blobs={}
        for role,entry in expected['baseline']['files'].items():
            data=Path(entry['path']).read_bytes()
            actual=source_fingerprint(data) if role=='renderer' and assets['version']==3 else {'sha256':sha256(data).hexdigest(),'bytes':len(data)}
            if actual!={k:assets['baseline']['files'][role][k] for k in ('sha256','bytes')}:raise OfficialRenderError()
            blobs[role]=data
        # Installation references cannot alter role associations. Every blob was
        # matched against the persisted identity; draw using trusted catalog roles.
        legacy={k:deepcopy(expected[k]) for k in ('baseline','official','contract')};legacy['version']=2
        frozen=_original_profile()['AssetSnapshot'](legacy,blobs)
        frozen.profile=official_profile(assets);frozen._assets=deepcopy(assets)
        return frozen
    except OfficialRenderError:raise
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):raise OfficialRenderError() from None


def diagnostics():
    """Non-secret metadata; no participant, credential or path output."""
    assets=current_manifest('template_certificate_no_line.jpg')
    return {'profile':official_profile(assets),'packages':assets['baseline']['packages'],'engine':assets['baseline']['engine'],
        'encoding':assets['encoding'],'files':{k:{f:v[f] for f in ('sha256','bytes')} for k,v in assets['baseline']['files'].items()},
        'official':{k:{f:v[f] for f in ('sha256','bytes')} for k,v in assets['official'].items()}}


if __name__=='__main__':
    import json
    try:print(json.dumps(diagnostics(),sort_keys=True,indent=2))
    except OfficialRenderError as error:print(json.dumps({'official_available':False,'reason':error.code}))
