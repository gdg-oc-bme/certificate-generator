"""Deterministic, in-memory layout preflight; never encodes artifacts or allocates IDs."""
from officialProfile import official_manifest,preparation_assets,snapshot_assets,OfficialRenderError
from officialRenderer import compose_certificate
from issuancePreparation import PreparationError
from reservationIntent import asset_manifest,render_profile


def _frozen(assets):
    if assets.get('version')==1:
        # Baseline-only intent inspection accepts the verified historical bytes
        # or the equivalent editor's raw checkout form used by asset_manifest.
        # The caller still cannot use a baseline-only profile for issuance.
        template='template_certificate_no_line.jpg'
        historical=official_manifest(template)
        profile=render_profile(assets)
        if profile!=render_profile(historical['baseline']) and profile!=render_profile(asset_manifest(template)):
            raise OfficialRenderError('unsupported_historical_snapshot')
        return snapshot_assets(historical)
    return snapshot_assets(assets)


def check_items(client,event_id,items,assets,*,originals=None,fence=lambda:None):
    if not 1<=len(items)<=500:raise PreparationError('Preflight batch limit exceeded.')
    frozen=_frozen(assets)
    for index,wanted in enumerate(items):
        fence()
        if originals is None:
            found=client.lookup_certificate({'event_id':event_id,'email':wanted['email'],'certificate_type':'participation'})
        else:
            found=originals[index]
        fence()
        if found['found']:
            snapshot=found['snapshot']
            if (found['event_id']!=event_id or snapshot['name']!=wanted['name'] or
                snapshot['email'].lower()!=wanted['email'].lower()):raise PreparationError('Existing certificate identity conflicts with preparation.')
        else:
            snapshot=wanted
        if (snapshot['template_key']!='template_certificate_no_line.jpg' or snapshot['render_profile']!=frozen.profile or
            snapshot['template_sha256']!=assets.get('baseline',assets)['files']['template']['sha256']):
            # Baseline-only intent inspection is allowed for backwards compatible
            # service tests, but discovered historical profiles must be official.
            if found['found'] or assets.get('version')!=1:raise OfficialRenderError('unsupported_historical_snapshot')
        # Fixed synthetic overlay text validates the actual contract; never sent
        # to the registry, persisted, encoded, or exposed as an issued code.
        image=compose_certificate({**snapshot,'code':'GDG-0000-0000'},frozen)
        image.close();fence()
    # Re-read verified inputs after composition. Captured bytes alone cannot
    # promise that the selected assets remain current for subsequent dispatch.
    _frozen(assets);fence()


def preflight_prepared(preparer,prepared,*,assets=None):
    preparer.require_current(prepared)
    assets=assets or preparation_assets(prepared)
    items=[{'name':p.full_name,'email':p.email,'display_title':prepared.display_title,'display_date':prepared.display_date,
        'template_key':prepared.template_key,'template_sha256':assets['baseline']['files']['template']['sha256'],
        'render_profile':render_profile(assets)} for p in prepared.participants]
    originals=getattr(prepared,'lookups',None)
    check_items(preparer.client,prepared.event_id,items,assets,originals=originals,
        fence=lambda:preparer.require_current(prepared))
    return assets


def preflight_intent(intent,client,*,fence):
    originals=None
    if intent.document['version']==2:
        originals=[]
        for original in intent.document['regeneration']:
            fence();current=client.lookup_certificate({'code':original['code']});fence()
            if current!=original:raise PreparationError('Existing certificate lookup changed; dispatch blocked.')
            originals.append(current)
    check_items(client,intent.request['event_id'],intent.request['items'],intent.assets,originals=originals,fence=fence)
