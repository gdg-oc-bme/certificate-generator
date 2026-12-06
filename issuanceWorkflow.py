"""Reservation, rendering and confirmation orchestration for the official desktop worker."""
from dataclasses import dataclass,field
from threading import Lock
from weakref import WeakKeyDictionary,ref

from issuanceJournal import IssuanceJournal
from issuanceEvidence import registry_access
from issuanceFiles import destination
from issuanceConfirmation import IssuanceConfirmation
from reservationRecovery import RecoveryError, ReservationCoordinator
from recoveryJournal import JournalError
from officialRenderer import OfficialRenderer
from registryTransport import RegistryError


class WorkflowError(RuntimeError):
    def __init__(self,stage,batch_id,*,category=None,registry_error=None):
        self.stage,self.batch_id=stage,batch_id
        self.registry_error=registry_error
        self.category=registry_error.category if registry_error is not None else category
        super().__init__('Issuance workflow stopped at '+stage)


@dataclass(frozen=True)
class WorkflowResult:
    batch_id:str
    stage:str
    confirmation:object=field(default=None,repr=False)
    definitive_rejection:bool=False


class IssuanceWorkflow:
    def __init__(self,journal,auth,client,*,staging=None,progress=None):
        self.progress=progress
        self.journal=journal if isinstance(journal,IssuanceJournal) else IssuanceJournal(journal.path)
        self.auth,self.client=auth,client
        self.reservations=ReservationCoordinator(self.journal,auth,client)
        self.renderer=OfficialRenderer(self.journal,auth,client,staging=staging)
        self.confirmation=IssuanceConfirmation(self.journal,auth,client,self.renderer,progress=self._emit)
        self._starts=WeakKeyDictionary()
        self._start_lock=Lock()

    def _emit(self,stage,batch_id):
        if self.progress:
            try:self.progress(stage,batch_id)
            except Exception:pass  # Presentation cannot change a durable outcome.

    def start(self,preparer,prepared,*,csv_destination,publication_destination=None):
        # Validate selection before any reservation; creating directories is deferred.
        destination(csv_destination)
        if publication_destination is not None:destination(publication_destination)
        with self._start_lock:
            preparer.require_current(prepared)
            previous=self._starts.get(preparer)
            if previous is not None and previous[0]() is prepared:
                batch_id=previous[1]
                row=None
            else:
                row=self.reservations.prepare(preparer,prepared)
                batch_id=row.intent.batch_id
                self._starts[preparer]=(ref(prepared),batch_id)
        if row is None:
            return self.resume(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        batch_id=row.intent.batch_id
        self._emit('preparing',batch_id)
        issue=self.journal.get_issue(batch_id,row.intent.project,row.intent.issuer)
        if issue is not None:return self.resume(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        if row.state=='prepared':
            try:
                row=self.reservations.reserve(batch_id)
                self._emit('reserved',batch_id)
            except RegistryError as error:
                raise WorkflowError('reservation',batch_id,registry_error=error) from None
            except Exception as error:
                category = getattr(error, 'category', None)
                if getattr(error, 'code', None) == 'issuer_operation_unresolved':
                    category = 'issuer_operation_unresolved'
                raise WorkflowError('reservation',batch_id,category=category) from None
        elif row.state!='reserved':return self.resume(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        return self._finish(row,csv_destination,publication_destination)

    def _finish(self,row,csv_destination,publication_destination):
        try:
            if self.journal.abandonment_started(row):
                return WorkflowResult(row.intent.batch_id,'abandonment_unresolved')
            if csv_destination is None:
                return WorkflowResult(row.intent.batch_id,'reserved_ready')
            self._emit('rendering',row.intent.batch_id)
            run=self.journal.latest_render(row)
            if run and run.state=='verification_failed':raise WorkflowError('rendering',row.intent.batch_id)
            # Fresh status may append a reservation revision (including endpoint-
            # specific metadata). Old render runs remain immutable. A new private
            # attempt uses the same pinned registry IDs; it never overwrites files.
            new_attempt=run is not None and run.base_revision!=row.revision
            self.renderer.render(row.intent.batch_id,new_attempt=new_attempt)
        except Exception as error:
            if isinstance(error,JournalError) and error.code=='abandonment_requires_reconciliation':
                return WorkflowResult(row.intent.batch_id,'abandonment_unresolved')
            raise WorkflowError('rendering',row.intent.batch_id) from None
        try:result=self.confirmation.confirm(row.intent.batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
        except Exception as error:
            if isinstance(error,JournalError) and error.code=='abandonment_requires_reconciliation':
                return WorkflowResult(row.intent.batch_id,'abandonment_unresolved')
            raise WorkflowError('confirmation',row.intent.batch_id,category=getattr(error,'category',None)) from None
        return WorkflowResult(row.intent.batch_id,'confirmed',result)

    def resume(self,batch_id,*,csv_destination=None,publication_destination=None):
        identity=registry_access(self.auth,self.client)
        row=self.journal.get(batch_id,identity[0],identity[1])
        issue=self.journal.get_issue(batch_id,identity[0],identity[1])
        if issue:
            result=self.confirmation.reconcile(batch_id,csv_destination=csv_destination,publication_destination=publication_destination)
            return WorkflowResult(batch_id,'confirmed' if result.confirmed else 'retired' if result.state=='retired' else 'reconciliation_required',result)
        if row.state=='prepared':return WorkflowResult(batch_id,'prepared_not_dispatched')
        try:row=self.reservations.reconcile(batch_id)
        except RegistryError as error:
            raise WorkflowError('reservation',batch_id,registry_error=error) from None
        except RecoveryError as error:
            if error.code=='abandonment_unresolved':return WorkflowResult(batch_id,'abandonment_uncertain')
            raise
        if row.state=='retired':return WorkflowResult(batch_id,'retired')
        if row.state=='completed_observed':return WorkflowResult(batch_id,'completed_observed')
        if row.state=='reserve_rejected' and self.reservations.replay_candidate(row,identity[2]):
            return WorkflowResult(batch_id,'reservation_replay_available',definitive_rejection=True)
        if row.state=='blocked' and row.reason=='missing':
            if self.reservations.replay_candidate(row,identity[2]):
                return WorkflowResult(batch_id,'reservation_replay_available')
            if row.mapping is None and row.intent.generation!=identity[2]:
                return WorkflowResult(batch_id,'reservation_stale_generation')
        if row.state!='reserved':return WorkflowResult(batch_id,'reconciliation_required')
        return self._finish(row,csv_destination,publication_destination)
