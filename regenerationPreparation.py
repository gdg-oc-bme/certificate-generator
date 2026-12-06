"""Explicit existing-only preparation; ordinary new issuance is unchanged."""
from dataclasses import dataclass,field
import json
from issuancePreparation import IssuancePreparer,PreparedIssuance,PreparationError
from participantData import Participant,validate_participants
from reservationIntent import canonical


@dataclass(frozen=True)
class RegenerationPrepared(PreparedIssuance):
    _lookups:tuple=field(repr=False)
    @property
    def lookups(self):return [json.loads(v) for v in self._lookups]


def validate_existing(values,event_id,assets):
    from registryClient import _snapshot,_uuid,_timestamp,_code
    from officialProfile import official_profile
    try:
        if not isinstance(values,list) or not 1<=len(values)<=500:raise ValueError()
        certificates=set();codes=set();participants=[]
        for value in values:
            if (not isinstance(value,dict) or set(value)!={'found','certificate_id','code_id','code','event_id','issued_at','snapshot'} or
                value['found'] is not True or value['event_id']!=event_id):raise ValueError()
            for key in ('certificate_id','code_id','event_id'):_uuid(value[key])
            _timestamp(value['issued_at']);_code(value['code']);snapshot=value['snapshot'];_snapshot(snapshot)
            if value['certificate_id'] in certificates or value['code_id'] in codes:raise ValueError()
            certificates.add(value['certificate_id']);codes.add(value['code_id'])
            if (snapshot['template_key']!='template_certificate_no_line.jpg' or
                snapshot['template_sha256']!=assets['baseline']['files']['template']['sha256'] or
                snapshot['render_profile']!=official_profile(assets)):raise ValueError()
            participants.append(Participant(snapshot['name'],snapshot['email']))
        return validate_participants(participants)
    except (ValueError,KeyError,TypeError,RuntimeError):raise PreparationError('Existing certificate snapshot or historical assets are unavailable.') from None


class RegenerationPreparer(IssuancePreparer):
    def prepare_existing(self,values,*,output_format='PDF',output_directory=None):
        self.invalidate(selection=True)
        lease,context,binding=self._context()
        from officialProfile import official_manifest,current_manifest,snapshot_assets
        factory=official_manifest if values and all(v.get('snapshot',{}).get('render_profile','').startswith('gdg-official-v2-') for v in values) else current_manifest
        assets=factory('template_certificate_no_line.jpg');snapshot_assets(assets)
        if not values:raise PreparationError('Select an existing certificate.')
        event_id=values[0].get('event_id')
        participants=validate_existing(values,event_id,assets)
        if not any(e['id']==event_id and e['state'] in ('active','closed') for e in context['events']):
            raise PreparationError('The registered event is unavailable in the current catalog.')
        if len(participants)>min(context['max_batch_items'],500):raise PreparationError('Regeneration exceeds the batch limit.')
        formats={'PDF':('pdf',),'JPG':('jpg',),'Both':('jpg','pdf')}.get(output_format)
        if not formats or not set(formats)<=set(context['formats']) or 'participation' not in context['certificate_types']:
            raise PreparationError('Unsupported certificate type or format.')
        first=values[0]['snapshot']
        self._event_id,self._selection_binding=event_id,binding
        prepared=RegenerationPrepared(lease.user_id,context['registry_generation'],lease.revision,binding[1],
            self._input_revision,event_id,tuple(participants),'participation',formats,first['display_title'],
            first['display_date'],first['template_key'],output_directory,tuple(canonical(v) for v in values))
        self._prepared=prepared;self.require_current(prepared)
        from renderPreflight import preflight_prepared
        try:preflight_prepared(self,prepared,assets=assets)
        except Exception:
            self.invalidate(selection=True)
            raise
        return prepared
