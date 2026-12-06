"""Official snapshot compositor. No legacy renderer changes, no registry mutation."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from datetime import date

from PIL import Image, ImageDraw, ImageOps

from officialProfile import CONTRACT, OfficialRenderError

SOURCE_SHA = sha256(Path(__file__).read_bytes()).hexdigest()


def compose_certificate(item, assets):
    """Draw server snapshot plus exact authoritative code, using verified bytes."""
    try:
        if not isinstance(item['code'],str) or not re.fullmatch(r'GDG-[0-9]{4}-[0-9]{4}',item['code']):
            raise OfficialRenderError('invalid_code')
        image=assets.template()
        draw=ImageDraw.Draw(image)
        b=assets.baseline
        sx,sy=image.width/b['REF_W'],image.height/b['REF_H']
        scale=(sx+sy)/2
        def x(value):return round(value*sx)
        def y(value):return round(value*sy)
        def size(value):return round(value*scale)
        lines=b['_layout_name'](draw,item['name'],x(b['NAME_X_R']),y(b['NAME_Y1_R']),
            x(b['MAX_NAME_WIDTH_R']),y(b['NAME_AREA_BOTTOM_R'])-y(b['NAME_Y1_R']),size(b['LINE_PADDING_R']),
            b['name_font_path'],b['arabic_name_font_path'],size(b['NAME_FONT_START_R']),size(b['NAME_FONT_MIN_R']))
        for text,font,origin in lines:
            draw.text(origin,text,fill=(0,0,0),font=font)
        title=item['display_title'].strip().upper()
        font=b['_fit_font'](draw,title,b['name_font_path'],size(b['EVENT_FONT_START_R']),size(b['EVENT_FONT_MIN_R']),x(b['MAX_EVENT_WIDTH_R']))
        draw.text((x(b['EVENT_X_R']),y(b['EVENT_Y_R'])),title,fill=(0,0,0),font=font)
        date_text='' if item['display_date'] is None else date.fromisoformat(item['display_date']).strftime('%d/%m/%Y')
        draw.text((x(b['DATE_X_R']),y(b['DATE_Y_R'])),b['_pretty_date_ddmmyyyy'](date_text),
                  fill=(120,120,120),font=b['_load_font'](b['regular_font_path'],size(b['DATE_FONT_R'])))
        text=CONTRACT['label']+item['code']
        origin=(x(CONTRACT['origin'][0]),y(CONTRACT['origin'][1]))
        font=b['_load_font'](b['regular_font_path'],size(CONTRACT['font_size']))
        box=draw.textbbox(origin,text,font=font)
        permitted=CONTRACT['bounds']
        if not (x(permitted[0])<=box[0]<box[2]<=x(permitted[2])<=image.width and
                y(permitted[1])<=box[1]<box[3]<=y(permitted[3])<=image.height):
            raise OfficialRenderError('code_layout_out_of_bounds')
        draw.text(origin,text,font=font,fill=tuple(CONTRACT['color']))
        return image
    except OfficialRenderError:
        raise
    except (ValueError,OSError,TypeError,KeyError):
        raise OfficialRenderError('snapshot_layout_failed') from None


def encode_certificate(image,format):
    """Actual legacy output settings, with code already part of the image pixels."""
    try:
        output=BytesIO()
        if format=='jpg':
            image.save(output,format='JPEG',quality=CONTRACT['jpg_quality'])
        elif format=='pdf':
            page=ImageOps.pad(image.convert('RGB'),tuple(CONTRACT['pdf_canvas']),
                method=Image.Resampling.LANCZOS,color='white',centering=(0.5,0.5))
            page.save(output,format='PDF',resolution=CONTRACT['pdf_dpi'],quality=CONTRACT['pdf_quality'],
                      optimize=CONTRACT['pdf_optimize'],subsampling=CONTRACT['pdf_subsampling'])
        else:
            raise OfficialRenderError('unsupported_format')
        return output.getvalue()
    except (OSError,ValueError):
        raise OfficialRenderError('encoding_failed') from None


def verify_output(data,format,dimensions):
    """Decode actual finalized bytes, including the single-image PDF contents."""
    try:
        if not data or len(data)>64*1024*1024:
            raise ValueError()
        if format=='jpg':
            with Image.open(BytesIO(data)) as image:
                if image.format!='JPEG' or image.size!=dimensions: raise ValueError()
                image.load()
        elif format=='pdf':
            from PIL import PdfParser
            with PdfParser.PdfParser(buf=data) as pdf:
                if len(pdf.pages)!=1: raise ValueError()
                page=pdf.read_indirect(pdf.pages[0])
                expected=[0,0,3508/300*72,2480/300*72]
                if len(page[b'MediaBox'])!=4 or any(abs(a-b)>0.1 for a,b in zip(page[b'MediaBox'],expected)):
                    raise ValueError()
                embedded=pdf.read_indirect(page[b'Resources'][b'XObject'][b'image'])
                with Image.open(BytesIO(embedded.buf)) as image:
                    if image.format!='JPEG' or image.size!=(3508,2480): raise ValueError()
                    image.load()
        else:
            raise ValueError()
    except Exception:
        raise OfficialRenderError('artifact_verification_failed') from None


from dataclasses import dataclass,field
from contextlib import ExitStack,contextmanager
import json
import os
from uuid import uuid4

from officialProfile import snapshot_assets
from officialStaging import ArtifactStaging,batch_lock,pinned_file,_native
from recoveryJournal import JournalError
from reservationIntent import canonical,digest,validate_mapping
from registryTransport import RegistryError


@dataclass(frozen=True)
class RenderedBatch:
    batch_id:str
    attempt_id:str
    _manifest:str=field(repr=False)
    _artifacts:str=field(repr=False)
    _metadata:str=field(repr=False)

    @property
    def manifest(self):return json.loads(self._manifest)
    @property
    def artifacts(self):return json.loads(self._artifacts)
    @property
    def item_metadata(self):return json.loads(self._metadata)


class OfficialRenderer:
    """Service-only staging. No registry method or final destination is invoked.

    render resumes only verified journal-associated artifacts. new_attempt=True
    explicitly rerenders into a fresh directory, keeping all prior files intact.
    manifest revalidates current authority, associations and actual staged bytes.
    """
    def __init__(self,journal,auth,client,*,staging=None):
        if not client.uses_auth(auth):raise OfficialRenderError('configuration_mismatch')
        self.journal,self.auth,self.client=journal,auth,client
        self.staging=staging or ArtifactStaging()

    def _identity(self):
        try:
            lease=self.auth.lease();context=self.client.context
            if not context or context['mode']!='normal' or context['user_id']!=lease.user_id or context['role'] not in ('issuer','registry_admin'):
                raise OfficialRenderError('authorization_unavailable')
            return (lease.revision,self.client.context_version,self.auth.config.project_url,
                    lease.user_id,context['registry_generation'])
        except RegistryError:
            raise OfficialRenderError('authorization_unavailable') from None

    def _load(self,batch_id):
        identity=self._identity()
        record=self.journal.get(batch_id,identity[2],identity[3])
        if record.state!='reserved' or not record.mapping or record.mapping['state']!='reserved' or not record.mapping['year_valid']:
            raise OfficialRenderError('reservation_not_renderable')
        if record.intent.generation!=identity[4]:raise OfficialRenderError('generation_changed')
        validate_mapping(record.intent,record.mapping)
        return record,identity

    def _fence(self,record,identity):
        if self._identity()!=identity:raise OfficialRenderError('authorization_changed')
        current=self.journal.get(record.intent.batch_id,identity[2],identity[3])
        if current!=record:raise OfficialRenderError('reservation_changed')

    def _assets(self,record):
        frozen=snapshot_assets(record.intent.assets)
        expected=record.intent.assets['baseline']['files']['template']['sha256']
        for item in record.mapping['items']:
            if (item['render_profile']!=frozen.profile or item['template_sha256']!=expected
                    or item['template_key']!='template_certificate_no_line.jpg'):
                raise OfficialRenderError('unsupported_historical_snapshot')
        return frozen

    def _verify_directory(self,directory,artifacts,frozen,stack):
        if set(os.listdir(_native(directory)))!={a['filename'] for a in artifacts}:
            raise OfficialRenderError('unexpected_artifact')
        dimensions=frozen.template().size
        for a in artifacts:
            if Path(a['path'])!=directory/a['filename']:
                raise OfficialRenderError('invalid_artifact_path')
            source=stack.enter_context(pinned_file(directory/a['filename']))
            data=source.read(64*1024*1024+1)
            if len(data)!=a['byte_count'] or sha256(data).hexdigest()!=a['sha256']:
                raise OfficialRenderError('artifact_verification_failed')
            verify_output(data,a['format'],dimensions)

    def _result(self,record,run):
        items=record.mapping['items']
        ordinal={item['item_id']:index for index,item in enumerate(items)}
        artifacts=sorted(run.artifacts,key=lambda a:(ordinal[a['item_id']],a['format']))
        manifest={'version':1,'intent_hash':record.mapping['intent_hash'],
                  'artifacts':[{k:v for k,v in a.items() if k!='path'} for a in artifacts]}
        metadata=[{k:i[k] for k in ('item_id','certificate_id','code_id','code','kind','issued_at')}
                  for i in items]
        return RenderedBatch(record.intent.batch_id,run.attempt_id,canonical(manifest),canonical(artifacts),canonical(metadata))

    def _check_run(self,record,run):
        if (run is None or run.base_revision!=record.revision or run.mapping_hash!=digest(record._mapping)
                or Path(run.staging)!=self.staging.directory(record.intent,run.attempt_id)):
            raise OfficialRenderError('stale_render_attempt')

    def render(self,batch_id,*,new_attempt=False):
        record,identity=self._load(batch_id)
        frozen=self._assets(record)
        with batch_lock(self.journal,batch_id):
            self._fence(record,identity)
            run=self.journal.latest_render(record)
            if run and run.state=='rendering_started':
                # Exclusive OS lock proves no live renderer holds this batch lock.
                run=self.journal.update_render(record,run,'interrupted')
            if new_attempt or run is None:
                attempt=str(uuid4())
                run=self.journal.begin_render(record,attempt,self.staging.directory(record.intent,attempt))
            else:
                self._check_run(record,run)
                if run.state=='verification_failed':raise OfficialRenderError('explicit_new_attempt_required')
                if run.state in ('partial_failure','interrupted'):
                    run=self.journal.update_render(record,run,'rendering_started')
            return self._perform(record,identity,run,frozen)

    def _perform(self,record,identity,run,frozen):
        try:
            self._check_run(record,run)
            with self.staging.attempt(record.intent,run.attempt_id,create=run.state=='rendering_started') as directory,ExitStack() as pins:
                self._verify_directory(directory,run.artifacts,frozen,pins)
                if run.state=='manifest_ready':
                    self._fence(record,identity)
                    return self._result(record,run)
                artifacts=run.artifacts
                present={(a['item_id'],a['format']) for a in artifacts}
                for item in record.mapping['items']:
                    needed=[f for f in sorted(record.mapping['formats']) if (item['item_id'],f) not in present]
                    if not needed:continue
                    self._fence(record,identity)
                    image=compose_certificate(item,frozen)
                    for format in needed:
                        self._fence(record,identity)
                        data=encode_certificate(image,format)
                        self._fence(record,identity)
                        filename=item['code']+'.'+format
                        path=self.staging.write(directory,filename,data)
                        source=pins.enter_context(pinned_file(path))
                        finalized=source.read(64*1024*1024+1)
                        if finalized!=data:raise OfficialRenderError('artifact_verification_failed')
                        verify_output(finalized,format,image.size)
                        association={k:item[k] for k in ('item_id','certificate_id','code_id')}
                        association.update(format=format,sha256=sha256(finalized).hexdigest(),
                            byte_count=len(finalized),filename=filename,path=str(path))
                        self._fence(record,identity)
                        artifacts=artifacts+[association]
                        run=self.journal.update_render(record,run,'rendering_started',artifacts=artifacts)
                if set(os.listdir(_native(directory)))!={a['filename'] for a in artifacts}:
                    raise OfficialRenderError('unexpected_artifact')
                self._fence(record,identity)
                run=self.journal.update_render(record,run,'manifest_ready',artifacts=artifacts)
                self._fence(record,identity)
                return self._result(record,run)
        except JournalError:
            # A file may have finalized, or a commit acknowledgment may be lost.
            # Do not expose readiness or guess whether persistence committed.
            raise
        except OfficialRenderError as error:
            if error.code in ('authorization_unavailable','authorization_changed','reservation_changed'):
                state='interrupted'
            elif error.code in ('artifact_verification_failed','unexpected_artifact','invalid_artifact_path',
                                'filesystem_redirection','staging_unavailable','staging_io_failure','unsafe_staging_path'):
                state='verification_failed'
            else:
                state='partial_failure'
            if run.state=='manifest_ready' and state!='interrupted':state='verification_failed'
            self.journal.update_render(record,run,state)
            raise
        except (OSError,ValueError,TypeError):
            self.journal.update_render(record,run,'partial_failure')
            raise OfficialRenderError('rendering_failed') from None

    def manifest(self,batch_id):
        """Verify manifest readiness only; never submits or confirms issuance."""
        with self.verified_manifest(batch_id) as result:
            return result

    @contextmanager
    def verified_manifest(self,batch_id):
        """Keep files/directories/batch pinned until the consumer exits.

        No SQLite transaction is held. Caller exceptions never imply file failure
        or trigger any commit, retry, abandonment or operation-state change.
        """
        record,identity=self._load(batch_id)
        frozen=self._assets(record)
        with batch_lock(self.journal,batch_id):
            run=self.journal.latest_render(record)
            self._check_run(record,run)
            if run.state!='manifest_ready':raise OfficialRenderError('manifest_not_ready')
            validated=False
            try:
                with self.staging.attempt(record.intent,run.attempt_id) as directory,ExitStack() as pins:
                    self._verify_directory(directory,run.artifacts,frozen,pins)
                    self._fence(record,identity)
                    validated=True
                    yield self._result(record,run)
            except OfficialRenderError:
                if not validated:
                    self.journal.update_render(record,run,'verification_failed')
                raise
