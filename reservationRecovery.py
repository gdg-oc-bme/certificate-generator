"""Durable reservation and recovery for the connected official desktop workflow.

Never retries automatically, never commits issuance, and never exports files.
All returned observations have committed to the journal before exposure.
"""
from registryTransport import RegistryError
from recoveryJournal import JournalError, TRANSITIONS
from reservationIntent import build_official_intent, validate_mapping, verify_assets, IntentError
from functools import wraps
from contextlib import ExitStack
from dataclasses import dataclass,field


def _locked(method):
    @wraps(method)
    def guarded(self,batch_id,*args,**kwargs):
        from officialStaging import batch_lock
        from officialProfile import OfficialRenderError
        with ExitStack() as locks:
            try:locks.enter_context(batch_lock(self.journal,batch_id))
            except OfficialRenderError:raise RecoveryError('operation_busy') from None
            return method(self,batch_id,*args,**kwargs)
    return guarded


@dataclass(frozen=True)
class AbandonmentPlan:
    batch_id:str
    revision:int
    _identity:tuple=field(repr=False)
    _intent_hash:str=field(repr=False)
    _sealed:dict|None=field(default=None,repr=False)
    @property
    def sealed(self):return self._sealed is not None


class RecoveryError(RuntimeError):
    def __init__(self, code='reconciliation_required', *, ambiguous=False):
        self.code, self.ambiguous = code, ambiguous
        super().__init__('Reservation recovery: ' + code)


class ReservationCoordinator:
    def __init__(self, journal, auth, client):
        if not client.uses_auth(auth):
            raise RecoveryError('configuration_mismatch')
        self.journal, self.auth, self.client = journal, auth, client

    def _identity(self):
        lease = self.auth.lease()
        ctx = self.client.context
        if (not ctx or ctx['user_id'] != lease.user_id or ctx['mode'] != 'normal'
                or ctx['role'] not in ('issuer', 'registry_admin')):
            raise RecoveryError('authorization_required')
        return (lease.revision, self.client.context_version, self.auth.config.project_url,
                lease.user_id, ctx['registry_generation'])

    def _load(self, batch_id):
        identity = self._identity()
        return self.journal.get(batch_id, identity[2], identity[3])

    def _bound(self, record, *, mutation=False, initial=False):
        identity = self._identity()
        intent = record.intent
        if (intent.project, intent.issuer) != identity[2:4]:
            raise RecoveryError('identity_mismatch')
        if mutation and intent.generation != identity[4]:
            raise RecoveryError('generation_changed')
        ctx = self.client.context
        if mutation:
            if not set(intent.request['formats']) <= set(ctx['formats']) or 'participation' not in ctx['certificate_types']:
                raise RecoveryError('unsupported_intent')
            if initial:
                event = next((e for e in ctx['events'] if e['id'] == intent.request['event_id']), None)
                existing_only=intent.document.get('version')==2
                if not event or (event['state'] != 'active' and not (existing_only and event['state']=='closed')) or len(intent.request['items']) > ctx['max_batch_items']:
                    raise RecoveryError('context_changed')
        return identity

    def _fence(self, expected):
        if self._identity() != expected:
            raise RecoveryError('session_changed', ambiguous=True)

    def prepare(self, preparer, prepared):
        """Durably create intent; never dispatch. Identical unresolved preparation
        reuses its recorded UUIDs. Retain that UUID for all later actions.
        """
        if preparer.auth is not self.auth or preparer.client is not self.client:
            raise RecoveryError('identity_mismatch')
        document = build_official_intent(preparer, prepared)
        preparer.require_current(prepared)
        return self.journal.record(document)

    def discover(self):
        """Only unfinished operations for the currently authorized original issuer."""
        identity = self._identity()
        result = self.journal.unfinished(identity[2], identity[3])
        self._fence(identity)
        return result

    def inspect_reserved(self):
        """Bounded authoritative summaries, without inventing missing local intent."""
        identity = self._identity()
        result = self.client.list_batches(limit=100, state='reserved')
        self._fence(identity)
        # Administrators must not adopt another issuer's operations.
        return tuple(b for b in result['batches'] if b['issuer_id'] == identity[3])

    def inspect_remote(self, batch_id):
        """Inspect a same-issuer remote batch even when no local intent exists."""
        identity = self._identity()
        self._event_evidence(batch_id, identity[3])
        status = self.client.get_batch_status(batch_id)
        self._fence(identity)
        return status

    def _event_evidence(self, batch_id, issuer, event_id=None):
        offset = 0
        for _ in range(101):
            page = self.client.list_batches(limit=100, offset=offset)
            found = next((b for b in page['batches'] if b['id'] == batch_id), None)
            if found:
                if found['issuer_id'] != issuer or (event_id is not None and found['event_id'] != event_id):
                    raise RecoveryError('mapping_mismatch', ambiguous=True)
                return found
            if page['next_offset'] is None:
                break
            offset = page['next_offset']
        raise RecoveryError('event_evidence_unavailable', ambiguous=True)

    def _accept(self, record, mapping, expected):
        self._fence(expected)
        validate_mapping(record.intent, mapping, record.mapping)
        evidence = self._event_evidence(record.intent.batch_id, record.intent.issuer, record.intent.request['event_id'])
        if evidence['registry_generation'] != mapping['registry_generation'] or evidence['state'] != mapping['state']:
            raise RecoveryError('mapping_mismatch', ambiguous=True)
        lifecycle = mapping['state']
        reason = 'observed'
        if lifecycle == 'completed':
            state = 'completed_observed'  # No export/distribution capability implied.
        elif lifecycle in ('abandoned', 'expired'):
            state = 'retired'
        elif lifecycle == 'reserved':
            state = 'reserved'
            if expected[4] != record.intent.generation or not mapping['year_valid']:
                state, reason = 'blocked', 'generation'
            else:
                # Existing origins may legitimately retain different assets. Store
                # those snapshots, but do not pretend new selected assets match.
                try:
                    verify_assets(record.intent.assets)
                    wanted = record.intent.request['items']
                    for original, current in zip(wanted, mapping['items']):
                        if any(original[k] != current[k] for k in ('template_key', 'template_sha256', 'render_profile')):
                            raise IntentError()
                except IntentError:
                    state, reason = 'blocked', 'blocked'
        else:
            raise RecoveryError('mapping_mismatch', ambiguous=True)
        self._fence(expected)
        if record.state == state and record.mapping == mapping:
            return record
        return self.journal.transition(record, state, reason, mapping=mapping)

    def _lifecycle(self,record,expected):
        """Ownership and lifecycle only; never a renderable mapping."""
        self._fence(expected)
        summary=self._event_evidence(record.intent.batch_id,record.intent.issuer,record.intent.request['event_id'])
        status=self.client.get_batch_lifecycle(record.intent.batch_id)
        self._fence(expected)
        if (status['batch_id']!=record.intent.batch_id or status['registry_generation']!=record.intent.generation or
            summary['registry_generation']!=status['registry_generation'] or summary['state']!=status['state'] or
            (record.mapping and record.mapping['intent_hash']!=status['intent_hash'])):
            raise RecoveryError('lifecycle_conflict')
        if status['state']=='completed':raise RecoveryError('batch_completed')
        from reservationLifecycle import projection
        return projection(record.intent,status,expected[4])

    def _terminal(self,record,expected):
        proof=self._lifecycle(record,expected)
        if proof['state'] not in ('expired','abandoned'):raise RecoveryError('not_terminal')
        self._fence(expected)
        if record.state=='retired':return record
        return self.journal.transition(record,'retired','observed',mapping=proof)

    @_locked
    def reconcile_terminal(self,batch_id,*,expected=None,record=None):
        expected=expected or self._identity()
        self._fence(expected)
        current=self.journal.get(batch_id,expected[2],expected[3])
        if record is not None and current!=record:raise JournalError('concurrent_change')
        return self._terminal(current,expected)

    def _abandonable(self,record,expected,*,review_sealed=False):
        token=None
        if self.journal.is_sealed(record):
            if not review_sealed:raise RecoveryError('sealed_commit_requires_recovery')
            from sealedRecovery import eligibility
            try:token=eligibility(self.journal,record)
            except JournalError:raise RecoveryError('sealed_commit_requires_recovery') from None
        if record.state in ('retired','completed_observed'):raise RecoveryError('batch_not_reserved')
        if record.intent.generation!=expected[4]:raise RecoveryError('generation_changed')
        proof=self._lifecycle(record,expected)
        if proof['state']!='reserved':raise RecoveryError('batch_not_reserved')
        return proof,token

    @_locked
    def abandonment_eligibility(self,batch_id):
        record=self._load(batch_id);expected=self._bound(record)
        if record.state=='reserve_uncertain' and not self.journal.is_sealed(record):
            if record.intent.generation!=expected[4]:raise RecoveryError('generation_changed')
            self._fence(expected)
            mapping=self.client.get_batch_status(batch_id)
            if mapping['state']!='reserved':raise RecoveryError('batch_not_reserved')
            # Validate the original intent and ownership and persist the mapping
            # before binding the review to the new revision. No workflow resume.
            try:record=self._accept(record,mapping,expected)
            except IntentError:raise RecoveryError('mapping_mismatch') from None
            if record.state!='reserved':raise RecoveryError('batch_not_reserved')
        if 'abandon_pending' not in TRANSITIONS[record.state]:raise RecoveryError('batch_not_reserved')
        proof,token=self._abandonable(record,expected,review_sealed=True)
        if self._load(batch_id)!=record:raise JournalError('concurrent_change')
        self._fence(expected)
        return AbandonmentPlan(batch_id,record.revision,expected,proof['intent_hash'],token)

    def _dispatch(self, record, expected, *, abandon=False):
        no_prior_uncertain_dispatch = False
        if not abandon:
            from renderPreflight import preflight_intent
            preflight_intent(record.intent,self.client,fence=lambda:self._fence(expected))
            no_prior_uncertain_dispatch = record.state == 'prepared' or self.journal.definitive_rejection(record)
        state = 'abandon_pending' if abandon else 'reserve_dispatching'
        dispatched = self.journal.transition(record, state, 'abandon' if abandon else 'dispatch')
        try:
            self._fence(expected)
        except (RegistryError, RecoveryError):
            self.journal.transition(dispatched, 'blocked', 'stale')
            raise RecoveryError('session_changed', ambiguous=True) from None
        try:
            mapping = (self.client.abandon_batch(record.intent.batch_id) if abandon else
                self.client.reserve_batch(record.intent.batch_id, record.intent.request))
        except RegistryError as error:
            if error.ambiguous:
                next_state, reason = ('abandon_uncertain' if abandon else 'reserve_uncertain'), 'uncertain'
            elif error.side_effect_possible:
                next_state, reason = 'blocked', 'observed'
            elif not no_prior_uncertain_dispatch:
                # This rejection describes only the latest POST. An earlier
                # request can still be in flight even after a missing read.
                next_state, reason = 'blocked', 'rejected'
            else:
                next_state, reason = 'reserve_rejected', 'issuer_busy' if error.code == 'ISSUER_BUSY' else 'rejected'
            self.journal.transition(dispatched, next_state, reason)
            raise
        try:
            return self._accept(dispatched, mapping, expected)
        except JournalError:
            # Do not expose a mapping that failed to commit locally. Durable
            # dispatch state remains discoverable, even if commit acknowledgment
            # was lost and the transition actually committed.
            raise
        except RegistryError:
            # A failed metadata/status read after mutation cannot prove rejection.
            self.journal.transition(dispatched, 'abandon_uncertain' if abandon else 'reserve_uncertain', 'uncertain')
            raise RecoveryError('reconciliation_required', ambiguous=True) from None
        except (IntentError, RecoveryError):
            if abandon and mapping.get('state') in ('expired','abandoned'):
                return self._terminal(dispatched,expected)
            self.journal.transition(dispatched, 'blocked', 'mismatch')
            raise RecoveryError('mapping_or_context_mismatch', ambiguous=True) from None

    @_locked
    def reserve(self, batch_id):
        """Explicit initial dispatch of a durably prepared intent, at most once."""
        record = self._load(batch_id)
        expected = self._bound(record, mutation=True, initial=record.state == 'prepared')
        if record.state == 'reserved':
            self._fence(expected)
            return record
        if record.state != 'prepared':
            raise RecoveryError()
        verify_assets(record.intent.assets)
        return self._dispatch(record, expected)

    @_locked
    def reconcile(self, batch_id):
        """Read authoritative status; never automatically replay or abandon."""
        record = self._load(batch_id)
        expected = self._bound(record)
        if record.state=='retired':return record
        try:
            mapping = self.client.get_batch_status(batch_id)
        except RegistryError as error:
            if error.category=='malformed_response':
                return self._terminal(record,expected)
            if record.state in ('abandon_pending','abandon_uncertain'):
                self._fence(expected)
                raise  # Neither a failed read nor missing status clears ambiguity.
            if error.code == 'BATCH_NOT_FOUND' and error.status == 404:
                self._fence(expected)
                if record.state == 'prepared':
                    return record
                # Preserve a proven rejection across generations. Restoring a
                # blocked record still requires the original generation.
                if ((record.state == 'reserve_rejected' or record.intent.generation == expected[4])
                        and self.journal.definitive_rejection(record)):
                    self._fence(expected)
                    if record.state == 'reserve_rejected':
                        return record
                    return self.journal.transition(record, 'reserve_rejected', 'missing')
                if record.state == 'blocked' and record.reason == 'missing':
                    return record
                return self.journal.transition(record, 'blocked', 'missing')
            if self.journal.definitive_rejection(record):
                raise  # Only validated missing status can resolve a previously blocked rejection.
            self.journal.transition(record, 'blocked', 'blocked')
            raise
        if record.state in ('abandon_pending','abandon_uncertain') and mapping['state']=='reserved':
            # A read can race an earlier timed-out abandonment. It cannot clear
            # that uncertainty or make rendering/commit safe on a later resume.
            self._fence(expected)
            raise RecoveryError('abandonment_unresolved',ambiguous=True)
        try:
            return self._accept(record, mapping, expected)
        except JournalError:
            raise
        except (IntentError, RecoveryError, RegistryError):
            if mapping.get('state') in ('expired','abandoned'):
                return self._terminal(record,expected)
            self.journal.transition(record, 'blocked', 'mismatch')
            raise RecoveryError('reconciliation_blocked') from None

    @staticmethod
    def replay_candidate(record,generation):
        return (record.intent.generation==generation and record.mapping is None and
                record.state in ('reserve_dispatching','reserve_uncertain','reserve_rejected','blocked'))

    @_locked
    def replay_missing(self, batch_id):
        """Explicit same-UUID replay only after fresh, same-generation missing status.

        Previously acknowledged mappings are never recreated after missing history.
        That condition needs administrator investigation, not local repair.
        """
        record = self._load(batch_id)
        expected = self._bound(record, mutation=True)
        if not self.replay_candidate(record,expected[4]):
            raise RecoveryError()
        try:
            self.client.get_batch_status(batch_id)
        except RegistryError as error:
            if error.code != 'BATCH_NOT_FOUND' or error.status != 404:
                raise
        else:
            self._fence(expected)
            raise RecoveryError('remote_batch_exists')
        self._fence(expected)
        verify_assets(record.intent.assets)
        return self._dispatch(record, expected)

    @_locked
    def abandon(self, batch_id,*,plan=None):
        """Explicitly abandon only an authoritatively reserved same-generation batch."""
        try:
            record = self._load(batch_id)
            if record.state == 'retired':
                return record
            if record.state == 'completed_observed':
                raise RecoveryError('batch_completed')
            expected=self._bound(record)
            proof,token=self._abandonable(record,expected,review_sealed=bool(plan and plan.sealed))
            if plan is not None and (plan.batch_id!=batch_id or plan.revision!=record.revision or
                plan._identity!=expected or plan._intent_hash!=proof['intent_hash'] or plan._sealed!=token):raise RecoveryError('stale_abandonment_review')
            # Keep a usable original mapping or append lifecycle-only evidence.
            from reservationLifecycle import TAG
            pending_mapping=record.mapping if record.mapping and TAG not in record.mapping and record.mapping['state']=='reserved' else proof
            prior_uncertainty=record.state in ('abandon_pending','abandon_uncertain')
            dispatched=self.journal.transition(record,'abandon_pending','abandon',mapping=pending_mapping,sealed_review=plan if token else None)
            try:
                self._fence(expected)
            except (RegistryError,RecoveryError):
                self._record_abandonment_failure(dispatched,uncertain=prior_uncertainty)
                raise
        except Exception as error:
            # This attempt never entered the client dispatch path. Preserve the
            # original exception and any uncertainty from earlier attempts.
            error.abandonment_not_dispatched=True
            raise
        try:
            mapping=self.client.abandon_batch(batch_id)
        except RegistryError as error:
            uncertain=prior_uncertainty or error.side_effect_possible
            self._record_abandonment_failure(dispatched,uncertain=uncertain)
            if error.status is None and not error.side_effect_possible:
                # The client can lose its lease after the coordinator fence
                # but before it reaches the transport.
                error.abandonment_not_dispatched=True
            else:
                error.abandonment_rejected=not uncertain
            raise
        except RecoveryError:
            self.journal.transition(dispatched,'abandon_uncertain','stale');raise
        try:
            if mapping['state'] not in ('expired','abandoned'):raise RecoveryError('abandonment_unresolved',ambiguous=True)
            return self._accept(dispatched,mapping,expected)
        except JournalError:raise
        except (IntentError,RecoveryError,RegistryError):
            # Confirm actual retirement through fresh ownership/status metadata;
            # do not infer it from a malformed or mismatched POST response.
            return self._terminal(dispatched,expected)

    def _record_abandonment_failure(self,dispatched,*,uncertain):
        self.journal.transition(dispatched,'abandon_uncertain' if uncertain else 'blocked',
            'uncertain' if uncertain else 'rejected')
