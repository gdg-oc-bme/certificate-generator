"""Main-thread official UI state; workers own all network/filesystem/rendering I/O."""
from queue import Queue,Empty
from pathlib import Path
import tempfile
from weakref import ref
from registryUI import RegistryController,_MESSAGES
from registryTransport import RegistryError
from issuanceEvidence import registry_access,access_fence
from issuancePreparation import IssuancePreparer,PreparationError
from participantData import read_official_participants,ParticipantError
from issuanceFiles import destination
from distributionJournal import DistributionJournal
from issuanceWorkflow import IssuanceWorkflow,WorkflowError
from officialDistribution import OfficialEligibility,DistributionError
from officialDelivery import OfficialGmail,OfficialDrive
from regenerationPreparation import RegenerationPreparer
from reservationRecovery import RecoveryError


class OfficialWorkspace:
    def __init__(self,auth,client,*,journal=None,staging=None):
        self.journal=journal if journal is not None else DistributionJournal()
        self.workflow=IssuanceWorkflow(self.journal,auth,client,staging=staging)
        self.gate=OfficialEligibility(self.journal,auth,client)


def google_adapter(channel):
    from officialGoogle import GmailAdapter,DriveAdapter
    if channel=='gmail':
        from certificateDistribution import get_gmail_service
        root=Path(__file__).resolve().parent
        return GmailAdapter(get_gmail_service(str(root/'client_secret.json'),str(root/'gmail_token.json')))
    if channel=='drive':
        from driveUpload import Authenticate
        return DriveAdapter(Authenticate())
    raise DistributionError('invalid_channel')


STAGES={'preparing':'Preparing immutable intent.', 'reserved':'Reserved; certificates are not yet issued.',
    'reservation_uncertain':'Reservation outcome unresolved. Reconcile the original batch; never allocate a replacement.',
    'reservation_rejected':'The reservation request was rejected. Review the reason and use Resume / reconcile to check the original batch.',
    'reservation_replay_available':'The registry reported this batch UUID missing. Select Replay missing reservation to review the original intent. Registry status will be checked again before dispatch.',
    'rejected_reservation_replay_available':'The registry definitively rejected this reservation and reports the batch UUID missing. You can leave the request as recorded or select Replay missing reservation to review the original intent.',
    'reservation_stale_generation':'The registry reports this batch UUID missing in a different generation. The original request is still unresolved. Keep its journal and contact the registry administrator before issuing again.',
    'issuer_operation_unresolved':'Another local reservation is unresolved. Use Discover local operations and remote reservations, then review the original batch before issuing again.',
    'completed_observed':'The registry reports the original batch completed. Use Export / retry authoritative CSV to verify and export its issuance rows. Local confirmation and publication were not established.',
    'delivery_uncertain':'Delivery may have succeeded. Review durable delivery history; no automatic resend or re-upload.',
    'rendering':'Rendering authoritative snapshots.', 'rendering_failed':'Rendering failed; resume the original batch.',
    'confirmation_pending':'Confirmation pending; a dispatched request cannot be safely cancelled.',
    'confirmation_uncertain':'Confirmation uncertain. Reconcile the original batch; do not issue again.',
    'confirmation_blocked':'Confirmation blocked. Reconcile; no replacement identifiers were allocated.',
    'retired':'Reservation authoritatively retired. Code claims remain permanently unavailable; no issuance or export was confirmed.',
    'abandonment_not_dispatched':'The abandonment request was not sent by this attempt. Reconcile the original batch and check eligibility again.',
    'abandonment_rejected':'The registry rejected this abandonment attempt. Revalidate authorization, reconcile the original batch, then check abandonment eligibility again.',
    'abandonment_unresolved':'The original batch is still reserved after an abandonment attempt. Check safe abandonment eligibility and explicitly confirm retirement. Issuance cannot resume for this batch.',
    'abandonment_uncertain':'Abandonment outcome uncertain. Reconcile the original batch; do not assume cancellation.',
    'authoritatively_confirmed':'Issuance authoritatively confirmed.',
    'publication_pending':'Issuance confirmed; publication pending.',
    'csv_export_pending':'Issuance confirmed; CSV export pending.',
    'completed':'Issuance confirmed, published and exported. Distribution requires fresh eligibility checks.',
    'publication_failed':'Issuance confirmed; publication failed/pending. Retry publication separately.',
    'csv_export_failed':'Issuance confirmed; CSV export failed/pending. Retry export separately.'}


_RESERVATION_RESTRICTIONS={
    'authentication':'Sign in again to continue.',
    'expired_session':'Refresh the session or sign in again.',
    'forbidden':'This account is not authorized to reserve certificates.',
    'maintenance':'Registry maintenance is active. Revalidate when it ends.',
    'recovery_required':'Registry recovery restrictions apply. Contact the registry administrator.',
    'generation_changed':'The registry generation changed. Revalidate before reviewing the original batch.',
}


def _reservation_failure(journal,identity,error):
    if error.category=='issuer_operation_unresolved':
        return 'issuer_operation_unresolved',None
    try:
        row=journal.get(error.batch_id,identity[0],identity[1])
    except Exception:
        return 'reservation_uncertain',None
    if row.state=='retired':
        return 'retired',None
    registry_error=error.registry_error
    if registry_error is None or registry_error.side_effect_possible:
        if (registry_error is not None and not registry_error.ambiguous and
                registry_error.code=='BATCH_EXPIRED_OR_YEAR_CHANGED'):
            return 'reservation_uncertain','The registry may have retired code claims after a year change. Reconcile the original batch to verify its status.'
        return 'reservation_uncertain',None
    if row.state=='reserve_rejected':
        if registry_error.code=='ISSUER_BUSY':
            return 'reservation_rejected','The registry rejected this request because the issuer already has an active reservation. Use Discover local operations and remote reservations to find it.'
        if registry_error.code=='EVENT_UNAVAILABLE':
            return 'reservation_rejected','The registry rejected this request because the event is unavailable. Use Resume / reconcile to check the original batch.'
        if error.category in _RESERVATION_RESTRICTIONS:
            return error.category,'The reservation request was rejected. '+_RESERVATION_RESTRICTIONS[error.category]
        return 'reservation_rejected',None
    if error.category in _RESERVATION_RESTRICTIONS:
        return error.category,_RESERVATION_RESTRICTIONS[error.category]+' Reconcile the original batch before continuing.'
    return 'reservation_uncertain',None


class OfficialController(RegistryController):
    def __init__(self,*,workspace_factory=OfficialWorkspace,google_factory=google_adapter,**kwargs):
        super().__init__(**kwargs)
        self._workspace_factory,self._google_factory=workspace_factory,google_factory
        self._workspace=None;self._operation_results=Queue();self._input_epoch=0
        self.stage='idle';self.batch_id=None;self.last_result=None;self.operations=()
        self.page={'batches':[],'next_offset':None};self.google={};self.delivery_plan=None
        self._delivery_revision = {'gmail': 0, 'drive': 0}
        self._preview_channel = None
        self._presentation_binding=None
        self._generate_binding = None
        self.abandon_plan=None

    def _clear_preparation(self):
        super()._clear_preparation()
        self._generate_binding = None

    def select_event(self, event_id):
        self._main()
        try:
            super().select_event(event_id)
        finally:
            if self.selected_event_id is None:
                self._generate_binding = None
        self._generate_binding = (self.auth.revision, self.client.context_version)

    def prepared_event(self):
        """Resolve the reviewed event from the current authorized catalog."""
        prepared = self.prepared
        if not self.authorized or prepared is None:
            return None
        regeneration = hasattr(prepared, 'lookups')
        if not regeneration and (prepared.event_id != self.selected_event_id
                                 or self._generate_binding != (self.auth.revision, self.client.context_version)):
            return None
        states = ('active', 'closed') if regeneration else ('active',)
        context = self.client.context
        if not context:
            return None
        return next((event for event in context['events']
                     if event['id'] == prepared.event_id and event['state'] in states), None)

    def sign_out(self):
        running=self.busy
        super().sign_out()
        self._workspace=None;self.google={};self.delivery_plan=None;self.last_result=None
        self.operations=();self.page={'batches':[],'next_offset':None};self.batch_id=None;self.stage='signed_out'
        self._presentation_binding=None
        self.abandon_plan=None
        while True:
            try:
                self._operation_results.get_nowait()
            except Empty:
                break
        if running:self.status='Signed out. In-flight remote work was not cancelled; sign in and reconcile the original batch.'

    def inputs_changed(self):
        self._main()
        self._input_epoch+=1
        self.abandon_plan=None
        super().inputs_changed()

    @property
    def can_issue(self):
        if not self.authorized or self.prepared is None or not self.prepared.output_directory:return False
        try:
            self.preparer.require_current(self.prepared)
            return self.prepared_event() is not None
        except (RegistryError,ValueError):return False

    def _run(self,kind,action,*,preview_channel=None):
        self._main()
        if not self.authorized:return False
        identity=registry_access(self.auth,self.client)
        self._ticket+=1;ticket=self._ticket;epoch=self._input_epoch
        self._preview_channel = preview_channel
        preview_revision = self._delivery_revision.get(preview_channel)
        auth,client=self.auth,self.client;workspace=self._workspace
        self.abandon_plan=None
        self.busy=True;self.stage=kind;self.status='Working: '+kind+'. No remote cancellation is implied by closing this window.'
        owner = ref(self)
        lock = self._lock
        workspace_factory = self._workspace_factory

        def publish(kind, payload, result_workspace=None):
            with lock:
                controller = owner()
                if controller is not None and not controller.closed and ticket == controller._ticket:
                    controller._operation_results.put((ticket,kind,payload,result_workspace,identity,epoch,preview_revision))

        def progress(stage, batch):
            publish('progress', (stage, batch))

        def work():
            nonlocal workspace
            action_started=False
            try:
                access_fence(auth,client,identity)
                workspace=workspace or workspace_factory(auth,client)
                workspace.workflow.progress=progress
                action_started=True
                result=action(workspace,auth,client)
                access_fence(auth,client,identity)
                payload=(kind,result)
            except Exception as error:
                stage='operation_blocked';batch=getattr(error,'batch_id',None);feedback=None
                if isinstance(error,WorkflowError) and error.stage=='reservation':
                    stage,feedback=_reservation_failure(workspace.journal,identity,error)
                elif isinstance(error,WorkflowError):
                    stage='rendering_failed' if error.stage=='rendering' else 'confirmation_blocked'
                    if error.category in ('maintenance','recovery_required','forbidden','generation_changed','expired_session'):stage=error.category
                    try:
                        issue=workspace.journal.get_issue(batch,identity[0],identity[1])
                        if issue and issue.state in ('commit_dispatching','commit_uncertain'):stage='confirmation_uncertain'
                        if issue and issue.state=='confirmed':stage='authoritatively_confirmed'
                    except Exception:pass
                elif isinstance(error,RegistryError):stage=error.category
                elif isinstance(error,(PreparationError,ParticipantError)):feedback=str(error)
                elif kind=='delivering':stage='delivery_uncertain'
                elif kind=='connecting':feedback='Google setup failed safely. Connect the Google account separately; registry issuance is unchanged.'
                elif isinstance(error,DistributionError):feedback='Official distribution blocked: '+error.code
                if kind=='abandoning':
                    before_dispatch=(not action_started or getattr(error,'abandonment_not_dispatched',False) or
                                     isinstance(error,RecoveryError) and error.code=='operation_busy')
                    if before_dispatch:stage='abandonment_not_dispatched'
                    elif getattr(error,'abandonment_rejected',False):stage='abandonment_rejected'
                    else:stage='abandonment_uncertain'
                    feedback=None
                elif kind=='checking_abandonment':
                    feedback='Safe abandonment unavailable. A sealed reservation requires durable EVENT_UNAVAILABLE rejection evidence and fresh same-generation reserved status. Uncertain commits require reconciliation.'
                payload=('error',(stage,batch,feedback))
            finally:
                if workspace is not None:
                    workspace.workflow.progress = None
            publish('done', payload, workspace)
        self._launch(work)
        return True

    def poll(self):
        self._main()
        auth_pending=self._pending_pair is not None
        super().poll()
        try:binding=registry_access(self.auth,self.client) if self.auth else None
        except Exception:binding=None
        if self._pending_pair is None and self._presentation_binding is not None and binding!=self._presentation_binding:
            self._workspace=None;self._clear_preparation()
            self.operations=();self.page={'batches':[],'next_offset':None};self.delivery_plan=None
            self.last_result=None;self.batch_id=None;self.google={};self.stage='authorization_changed'
            self.abandon_plan=None
            if not auth_pending:self.status='Authorization/context changed. Old view data cleared. Reconcile any in-flight operation after signing in.'
        if self._pending_pair is None:self._presentation_binding=binding
        if auth_pending and self._pending_pair is None and self.authorized:
            self.status='Signed in and authorized. Select an event and validate; issuance never starts automatically.'
        while True:
            try:ticket,kind,payload,workspace,identity,epoch,preview_revision=self._operation_results.get_nowait()
            except Empty:break
            if self.closed or ticket!=self._ticket:continue
            try:access_fence(self.auth,self.client,identity)
            except Exception:
                self.busy=False;self.stage='authorization_changed'
                self.status='Authorization changed. Remote work may have completed; re-authenticate and reconcile.'
                if (kind=='done' and payload[0]=='error' and self.auth and self.auth.revision==identity[3]
                    and self.auth.config.project_url==identity[0] and self.client.context is None):
                    stage,_,feedback=payload[1]
                    self.stage=stage;self.status=feedback or STAGES.get(stage,_MESSAGES.get(stage,self.status))
                self._clear_preparation();continue
            if kind=='progress':
                self.stage,self.batch_id=payload;self.status=STAGES.get(self.stage,'Working: '+self.stage);continue
            self.busy=False;self._workspace=workspace;operation,result=payload
            preview_channel, self._preview_channel = self._preview_channel, None
            if preview_channel and preview_revision != self._delivery_revision[preview_channel]:
                self.stage = 'idle'
                self.status = 'Delivery inputs changed. Prepare a fresh preview before confirming.'
                continue
            if operation=='error':
                self.stage,batch,feedback=result
                if batch:self.batch_id=batch
                self.status=feedback or STAGES.get(self.stage,_MESSAGES.get(self.stage,'Operation blocked safely. Inspect recovery; do not retry an uncertain mutation automatically.'))
            elif operation=='preparing':
                if epoch!=self._input_epoch:
                    self.prepared=None;self.status='Inputs changed; preparation discarded.';continue
                self.preparer,self.prepared=result
                self.stage='prepared'
                self.status=f'Validated {len(self.prepared.participants)} recipient(s). Review and explicitly confirm issuance.'
            elif operation in ('issuing','recovering'):
                self.last_result=result;self.batch_id=result.batch_id
                confirmation=getattr(result,'confirmation',None)
                if confirmation and confirmation.confirmed:
                    self.stage=('publication_failed' if confirmation.publication.state=='failed' else
                        'publication_pending' if confirmation.publication.state!='complete' else
                        'csv_export_failed' if confirmation.export.state=='failed' else 'completed')
                    # Publication and export failures remain separately visible.
                    self.status=STAGES[self.stage]+f' Publication: {confirmation.publication.state}; CSV: {confirmation.export.state}.'
                elif result.stage=='retired':self.stage='retired';self.status=STAGES['retired']
                elif result.stage in ('reservation_replay_available','reservation_stale_generation','completed_observed',
                                      'abandonment_unresolved','abandonment_uncertain'):
                    self.stage=result.stage;self.status=STAGES[self.stage]
                    if result.definitive_rejection:
                        self.status=STAGES['rejected_reservation_replay_available']
                elif confirmation and confirmation.state=='abandonment_unresolved':self.stage='abandonment_uncertain';self.status=STAGES['abandonment_uncertain']
                else:self.stage='confirmation_blocked';self.status='Original batch retained. Explicit continuation or reconciliation is required.'
                self.prepared=None
            elif operation=='checking_abandonment':
                if epoch!=self._input_epoch:
                    self.abandon_plan=None;self.status='Inputs changed. Check abandonment eligibility again.';continue
                self.abandon_plan=result;self.batch_id=result.batch_id;self.stage='abandonment_review'
                self.status=('Sealed commit definitively rejected with EVENT_UNAVAILABLE; reserved batch verified. ' if result.sealed else 'Unsealed reserved batch verified. ')+\
                    'Review permanent retirement of applicable reserved code claims before explicitly confirming abandonment.'
            elif operation=='abandoning':
                self.batch_id=result.intent.batch_id;self.stage='retired';self.status=STAGES['retired'];self.prepared=None
            elif operation=='discovering':self.operations=result;self.stage='inventory';self.status=f'{len(result)} scoped local/remote operation(s). Discovery dispatched no mutations.'
            elif operation=='listing':self.page=result;self.stage='listed';self.status='Authorized completed batch page loaded; selection uses batch UUID.'
            elif operation=='connecting':
                channel,adapter,account=result
                self.google[channel]=(adapter,account)
                invalidated = self.invalidate_delivery(channel)
                self.status='Connected Google account: '+account
                if invalidated:
                    self.status += '. Prepare a fresh preview before confirming.'
            elif operation=='previewing':self.delivery_plan=result;self.stage='delivery_review';self.status='Review connected sender, recipients, attachments and destination before delivery.'
            elif operation=='delivering':
                self.last_result=result;self.stage='delivery_results'
                self.status=(f'Delivery: {result.succeeded} succeeded, {result.rejected} rejected, {result.uncertain} uncertain, '
                    f'{result.excluded} already successful, {result.blocked} require review.')
                if result.created_unverified:
                    self.status+=f' Drive files: {result.created_unverified} created with verification pending. Review existing files before another upload.'
            else:
                self.last_result=result;self.stage='csv_export_complete' if operation=='exporting' else 'publication_complete'
                self.status='CSV export complete.' if operation=='exporting' else 'Confirmed publication complete.'

    def prepare_inputs(self,source,*,name='',email='',csv_path='',checked_in_only=True,**options):
        self._main()
        if not self.authorized:return False
        if not self.selected_event_id or self._generate_binding != (self.auth.revision, self.client.context_version):
            self._clear_preparation()
            self.status = 'Select an active registered event before validating certificates.'
            return False
        event=self.selected_event_id
        self.prepared=None
        def prepare(workspace,auth,client):
            output=options.get('output_directory')
            if not output:raise PreparationError('Select an output directory.')
            OfficialController._validate_output(output)
            p=IssuancePreparer(auth,client);p.select_event(event)
            if source=='CSV batch':prepared=p.prepare(read_official_participants(csv_path,checked_in_only=checked_in_only).require_valid(),**options)
            else:prepared=p.prepare_single(name,email,**options)
            from renderPreflight import preflight_prepared
            preflight_prepared(p,prepared);p.require_current(prepared)
            return p,prepared
        return self._run('preparing',prepare)

    def prepare_regeneration(self,codes,*,output_format,output_directory):
        self._main()
        if not self.authorized:return False
        self.prepared=None
        codes=tuple(codes)
        def prepare(workspace,auth,client):
            if not output_directory or not 1<=len(codes)<=500:raise PreparationError('Select codes and output directory.')
            OfficialController._validate_output(output_directory)
            values=[client.lookup_certificate({'code':code}) for code in codes]
            p=RegenerationPreparer(auth,client)
            return p,p.prepare_existing(values,output_format=output_format,output_directory=output_directory)
        return self._run('preparing',prepare)

    @staticmethod
    def _validate_output(output):
        from officialStaging import guarded_directory,_native
        path=destination(output)
        with guarded_directory(path,create=True):
            # Test actual write access. Only this newly created probe is removed.
            with tempfile.TemporaryFile(prefix='.gdg-write-check-',dir=_native(path)) as probe:
                probe.write(b'');probe.flush()

    def generate(self,*,confirmed=False):
        self._main()
        if not confirmed or not self.can_issue:return False
        p,prepared=self.preparer,self.prepared;p.require_current(prepared)
        return self._run('issuing',lambda w,a,c:w.workflow.start(p,prepared,
            csv_destination=prepared.output_directory,publication_destination=prepared.output_directory))

    def discover(self):
        def inspect(w,a,c):
            identity=registry_access(a,c);rows={}
            for op in w.journal.unfinished(identity[0],identity[1]):
                run=w.journal.latest_render(op)
                rows[op.intent.batch_id]={'batch_id':op.intent.batch_id,'stage':run.state if run else op.state,'local':True}
            for issue in w.journal.issues(identity[0],identity[1]):
                receipts=w.journal.deliveries(identity[0],identity[1],issue.batch_id)
                rows[issue.batch_id]={'batch_id':issue.batch_id,'stage':issue.state+' / '+','.join(sorted({r.key[3]+':'+r.state for r in receipts})),'local':True}
            for remote in w.workflow.reservations.inspect_reserved():
                rows.setdefault(remote['id'],{'batch_id':remote['id'],'stage':'Remote reservation; local intent unavailable. No fabricated recovery is possible.','local':False})
            return tuple(rows.values())
        return self._run('discovering',inspect)

    def recover(self,batch_id,*,action='resume',confirmed=False,output_directory=None):
        if not confirmed:return False
        def recover(w,a,c):
            if action=='replay_commit':
                from issuanceWorkflow import WorkflowResult
                result=w.workflow.confirmation.replay(batch_id)
                return WorkflowResult(batch_id,'confirmed' if result.confirmed else 'reconciliation_required',result)
            if action in ('continue','replay_reservation'):
                # Compatibility readers retain baseline-only historical intents,
                # but the connected UI must not dispatch an unrenderable profile.
                from officialProfile import snapshot_assets
                identity=registry_access(a,c)
                original=w.journal.get(batch_id,identity[0],identity[1])
                snapshot_assets(original.intent.assets)
                if not output_directory:raise PreparationError('Select an output directory before continuing reservation.')
                OfficialController._validate_output(output_directory)
            if action=='replay_reservation':
                try:w.workflow.reservations.replay_missing(batch_id)
                except RecoveryError as error:
                    if error.code!='remote_batch_exists':
                        if error.code=='generation_changed':
                            raise PreparationError('The original reservation belongs to another registry generation. Use Resume / reconcile to inspect authoritative history.') from None
                        raise
                    # The registry now has this UUID. Resume using fresh status
                    # and the same render/confirmation path as ordinary recovery.
            elif action=='continue':w.workflow.reservations.reserve(batch_id)
            elif action!='resume':raise DistributionError('invalid_recovery_action')
            return w.workflow.resume(batch_id,csv_destination=output_directory,publication_destination=output_directory)
        def reviewed_recovery(w,a,c):
            try:return recover(w,a,c)
            except RegistryError as error:
                # Authentication-only timeout wording must never replace the
                # durable uncertainty of an explicitly replayed mutation.
                phase='confirmation' if action=='replay_commit' else 'reservation'
                raise WorkflowError(phase,batch_id,registry_error=error) from None
        return self._run('recovering',reviewed_recovery)

    def retry_export(self,batch_id,output_directory):return self._run('exporting',lambda w,a,c:w.workflow.confirmation.csv.export(batch_id,output_directory))

    def check_abandonment(self,batch_id):
        return self._run('checking_abandonment',lambda w,a,c:w.workflow.reservations.abandonment_eligibility(batch_id))

    def abandon_checked(self,batch_id,*,confirmed=False):
        self._main()
        plan=self.abandon_plan
        if not confirmed or not plan or plan.batch_id!=batch_id:return False
        return self._run('abandoning',lambda w,a,c:w.workflow.reservations.abandon(batch_id,plan=plan))
    def retry_publication(self,batch_id,output_directory):return self._run('publishing',lambda w,a,c:w.workflow.confirmation.publisher.publish(batch_id,output_directory))
    def list_completed(self,*,offset=0):return self._run('listing',lambda w,a,c:w.workflow.confirmation.csv.list_completed(limit=25,offset=offset))
    def connect_google(self,channel):
        factory = self._google_factory
        def connect(w,a,c):
            adapter=factory(channel);return channel,adapter,adapter.identity()
        return self._run('connecting',connect)
    def invalidate_delivery(self,channel=None):
        self._main()
        channels = (channel,) if channel else self._delivery_revision
        for affected in channels:
            self._delivery_revision[affected] += 1
        cleared = self.delivery_plan is not None and self.delivery_plan.channel in channels
        if cleared:
            self.delivery_plan = None
        if cleared or (self.busy and self._preview_channel in channels):
            if self.stage == 'delivery_review':
                self.stage = 'idle'
            self.status = 'Delivery inputs changed. Prepare a fresh preview before confirming.'
            return True
        return False

    def preview_delivery(self,channel,batch_id,*,subject='',body='',folder='',selection=None):
        if channel not in self.google:return False
        adapter=self.google[channel][0]
        return self._run('previewing',lambda w,a,c:
            OfficialGmail(w.gate,adapter).preview(batch_id,subject,body,selection=selection or 'preferred') if channel=='gmail' else
            OfficialDrive(w.gate,adapter).preview(batch_id,folder,selection=selection or 'all'),
            preview_channel=channel)
    def deliver(self,*,confirmed=False,typed=None,reviewed=False):
        self._main();plan=self.delivery_plan
        if not plan or not confirmed or plan.channel not in self.google:return False
        adapter=self.google[plan.channel][0]
        return self._run('delivering',lambda w,a,c:OfficialGmail(w.gate,adapter).send(plan,confirmed=True,typed=typed,reviewed=reviewed)
            if plan.channel=='gmail' else OfficialDrive(w.gate,adapter).upload(plan,confirmed=True,reviewed=reviewed))
