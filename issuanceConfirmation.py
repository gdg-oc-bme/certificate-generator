"""Durable commit/reconciliation and independent automatic post-confirmation stages."""
from dataclasses import dataclass,field
from types import SimpleNamespace

from issuanceEvidence import (ConfirmationError,registry_access,access_fence,validate_confirmation)
from issuanceFiles import ArtifactPublisher,destination
from issuanceCsv import IssuanceCsvService
from issuanceJournal import IssuanceJournal
from registryTransport import RegistryError
from recoveryJournal import JournalError
from reservationIntent import validate_mapping


@dataclass(frozen=True)
class StageResult:
    state:str
    count:int=0
    _paths:tuple=field(default=(),repr=False)
    @property
    def paths(self):return self._paths


@dataclass(frozen=True)
class ConfirmationResult:
    batch_id:str
    confirmed:bool
    state:str
    publication:object
    export:object


class IssuanceConfirmation:
    def __init__(self,journal,auth,client,renderer,*,progress=None):
        self.progress=progress
        if not client.uses_auth(auth) or renderer.auth is not auth or renderer.client is not client:
            raise ConfirmationError('configuration_mismatch')
        self.journal=journal if isinstance(journal,IssuanceJournal) else IssuanceJournal(journal.path)
        self.auth,self.client,self.renderer=auth,client,renderer
        self.publisher=ArtifactPublisher(self.journal,auth,client)
        self.csv=IssuanceCsvService(self.journal,auth,client)

    def _emit(self,stage,batch_id):
        if self.progress:
            try:self.progress(stage,batch_id)
            except Exception:pass

    def _load(self,batch_id):
        identity=registry_access(self.auth,self.client)
        op=self.journal.get(batch_id,identity[0],identity[1])
        issue=self.journal.get_issue(batch_id,identity[0],identity[1])
        access_fence(self.auth,self.client,identity)
        return op,issue,identity

    def _source(self,op,issue):
        return SimpleNamespace(intent=op.intent,mapping=issue.snapshot)

    def _complete_reservation(self,op,status):
        current=self.journal.get(op.intent.batch_id,op.intent.project,op.intent.issuer)
        if current.state=='completed_observed' and current.mapping==status:return current
        return self.journal.transition(current,'completed_observed','observed',mapping=status)

    def _after(self,issue,*,csv_destination=None,publication_destination=None):
        identity=registry_access(self.auth,self.client)
        if (identity[0],identity[1])!=(issue.project,issue.issuer):raise ConfirmationError('identity_mismatch')
        csv_target=csv_destination or issue.plan['csv_destination']
        pub_target=publication_destination or issue.plan['publication_destination']
        publication=StageResult('not_requested')
        if pub_target is not None:
            self._emit('publication_pending',issue.batch_id)
            try:publication=self.publisher.publish(issue.batch_id,pub_target)
            except Exception:publication=StageResult('failed')
        self._emit('csv_export_pending',issue.batch_id)
        try:export=self.csv.export(issue.batch_id,csv_target)
        except Exception:export=StageResult('failed')
        return ConfirmationResult(issue.batch_id,True,'confirmed',publication,export)

    def confirm(self,batch_id,*,csv_destination=None,publication_destination=None):
        op,issue,identity=self._load(batch_id)
        if issue is not None and issue.state=='confirmed':
            return self.reconcile(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        if issue is not None and issue.state!='commit_intent':raise ConfirmationError('reconciliation_required',ambiguous=True)
        if op.intent.generation!=identity[2]:raise ConfirmationError('generation_changed')
        if issue is None:
            if csv_destination is None:raise ConfirmationError('csv_destination_required')
            plan={'csv_destination':str(destination(csv_destination)),
                  'publication_destination':str(destination(publication_destination)) if publication_destination is not None else None}
        else:plan=issue.plan
        # This context retains Windows file/directory pins through POST and the
        # authoritative-evidence commit. No SQLite transaction spans the network.
        with self.renderer.verified_manifest(batch_id) as rendered:
            if issue is None:
                run=self.renderer.journal.latest_render(op)
                issue=self.journal.seal(op,run,rendered.manifest,rendered.artifacts,plan)
            elif issue.manifest!=rendered.manifest or issue.files!=rendered.artifacts:
                raise ConfirmationError('immutable_manifest_conflict')
            access_fence(self.auth,self.client,identity)
            issue=self._dispatch(op,issue,identity)
        return self._after(issue,csv_destination=csv_destination,publication_destination=publication_destination)

    def _dispatch(self,op,issue,identity):
        if op.intent.generation!=identity[2]:raise ConfirmationError('generation_changed')
        access_fence(self.auth,self.client,identity)
        dispatched=self.journal.update_issue(issue,'commit_dispatching','dispatch')
        self._emit('confirmation_pending',issue.batch_id)
        try:
            access_fence(self.auth,self.client,identity)
            status=self.client.commit_batch(issue.batch_id,issue.manifest)
        except RegistryError as error:
            state=('commit_uncertain' if error.ambiguous else 'confirmation_blocked' if error.side_effect_possible or
                error.code in ('GENERATION_CHANGED','RECOVERY_REQUIRED','REGISTRY_RECOVERY_MODE','REGISTRY_MAINTENANCE') else 'commit_rejected')
            from sealedRecovery import rejection_evidence
            evidence=rejection_evidence(issue,dispatched,error,op.intent.generation) if state=='commit_rejected' else None
            self.journal.update_issue(dispatched,state,'uncertain' if error.ambiguous else 'blocked' if state=='confirmation_blocked' else 'rejected',evidence=evidence)
            raise
        except ConfirmationError:
            self.journal.update_issue(dispatched,'commit_uncertain','uncertain')
            raise
        try:
            access_fence(self.auth,self.client,identity)
            validate_confirmation(self._source(op,issue),issue.manifest,status)
        except (ConfirmationError,RegistryError):
            self.journal.update_issue(dispatched,'confirmation_blocked','blocked')
            raise ConfirmationError('conflicting_or_stale_confirmation',ambiguous=True) from None
        confirmed=self.journal.update_issue(dispatched,'confirmed','confirmed',evidence=status)
        self._complete_reservation(op,status)
        self._emit('authoritatively_confirmed',issue.batch_id)
        # A post-commit session change must not expose the result or undo the
        # durable remote fact. A fresh original-issuer session can reconcile it.
        access_fence(self.auth,self.client,identity)
        return confirmed

    def reconcile(self,batch_id,*,csv_destination=None,publication_destination=None):
        op,issue,identity=self._load(batch_id)
        if issue is None:raise ConfirmationError('commit_intent_required')
        def terminal():
            if issue.state=='confirmed':raise ConfirmationError('conflicting_status')
            from reservationRecovery import ReservationCoordinator
            expected=(identity[3],identity[4],identity[0],identity[1],identity[2])
            ReservationCoordinator(self.journal,self.auth,self.client).reconcile_terminal(
                batch_id,expected=expected,record=op)
            access_fence(self.auth,self.client,identity)
            if issue.state!='confirmation_blocked':self.journal.update_issue(issue,'confirmation_blocked','observed')
            return ConfirmationResult(batch_id,False,'retired',StageResult('not_requested'),StageResult('not_requested'))
        try:
            try:status=self.client.get_batch_status(batch_id)
            except RegistryError as error:
                # A separate, fresh authenticated lifecycle/ownership read may
                # establish retirement even when rendering fields are unusable.
                if error.category=='malformed_response':return terminal()
                raise
            access_fence(self.auth,self.client,identity)
            if status['state'] in ('expired','abandoned'):return terminal()
            if status['state']!='completed':
                if issue.state=='confirmed':raise ConfirmationError('conflicting_status')
                validate_mapping(op.intent,status,issue.snapshot)
                if issue.state!='confirmed':self.journal.update_issue(issue,'confirmation_blocked','observed')
                if any(e['to_state']=='abandon_pending' for e in self.journal.history(batch_id,op.intent.project,op.intent.issuer)):
                    return ConfirmationResult(batch_id,False,'abandonment_unresolved',StageResult('not_requested'),StageResult('not_requested'))
                return ConfirmationResult(batch_id,False,'confirmation_blocked',StageResult('not_requested'),StageResult('not_requested'))
            validate_confirmation(self._source(op,issue),issue.manifest,status,issue.evidence if issue.state=='confirmed' else None)
        except (RegistryError,ConfirmationError,ValueError):
            if issue.state!='confirmed':self.journal.update_issue(issue,'confirmation_blocked','blocked')
            raise
        if issue.state!='confirmed' or issue.evidence!=status:
            issue=self.journal.update_issue(issue,'confirmed','observed',evidence=status)
        self._complete_reservation(op,status)
        access_fence(self.auth,self.client,identity)
        return self._after(issue,csv_destination=csv_destination,publication_destination=publication_destination)

    def replay(self,batch_id,*,csv_destination=None,publication_destination=None):
        """Explicit exact-manifest replay only after fresh reserved status."""
        op,issue,identity=self._load(batch_id)
        if issue is None:raise ConfirmationError('commit_intent_required')
        status=self.client.get_batch_status(batch_id)
        access_fence(self.auth,self.client,identity)
        if status['state']=='completed':
            return self.reconcile(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        if any(e['to_state']=='abandon_pending' for e in self.journal.history(batch_id,op.intent.project,op.intent.issuer)):
            raise ConfirmationError('abandonment_requires_reconciliation')
        validate_mapping(op.intent,status,issue.snapshot)
        if (status['state']!='reserved' or not status['year_valid'] or op.intent.generation!=identity[2]
                or issue.state=='confirmed'):raise ConfirmationError('replay_blocked')
        with self.renderer.verified_manifest(batch_id) as rendered:
            if rendered.manifest!=issue.manifest or rendered.artifacts!=issue.files:raise ConfirmationError('immutable_manifest_conflict')
            issue=self._dispatch(op,issue,identity)
        return self._after(issue,csv_destination=csv_destination,publication_destination=publication_destination)
