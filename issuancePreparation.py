"""Ephemeral official preparation only; no IDs, persistence, rendering or mutations."""
from dataclasses import dataclass, field
from datetime import datetime
import json
import re

from participantData import single_participant, validate_participants


class PreparationError(ValueError):
    pass


@dataclass(frozen=True)
class PreparedIssuance:
    user_id: str
    registry_generation: str
    session_revision: int
    context_version: int
    input_revision: int
    event_id: str
    participants: tuple = field(repr=False)
    certificate_type: str
    formats: tuple[str, ...]
    display_title: str = field(repr=False)
    display_date: str | None
    template_key: str
    output_directory: str | None = field(repr=False)


class IssuancePreparer:
    """Call invalidate on input edits; require_current before future consumption.

    Prepared data is not a durable intent or permission to issue. Subtask 16.4
    must establish item IDs/fingerprints and reconcile through its own journal.
    """
    def __init__(self, auth, client):
        self.auth, self.client = auth, client
        self._event_id = self._selection_binding = self._prepared = None
        self._input_revision = 0

    def invalidate(self, *, selection=False):
        self._input_revision += 1
        self._prepared = None
        if selection:
            self._event_id = self._selection_binding = None

    def _context(self):
        lease = self.auth.lease()
        context = self.client.context
        if (not context or context['user_id'] != lease.user_id or context['mode'] != 'normal'
                or context['role'] not in ('issuer', 'registry_admin')):
            self.invalidate(selection=True)
            raise PreparationError('A current authorized registry context is required.')
        binding = (lease.revision, self.client.context_version)
        if self._selection_binding is not None and self._selection_binding != binding:
            self.invalidate(selection=True)
        return lease, context, binding

    @property
    def catalog_truncated(self):
        return self._context()[1]['events_truncated']

    def event_choices(self):
        context = self._context()[1]
        return tuple((e['id'], f"{e['display_title'] or e['internal_label']} | {e['display_date'] or 'undated'} | {e['state']} | {e['id']}")
                     for e in context['events'])

    def select_event(self, event_id):
        _, context, binding = self._context()
        self.invalidate(selection=True)
        event = next((e for e in context['events'] if e['id'] == event_id), None)
        if not event or event['state'] != 'active':
            raise PreparationError('Select an available registered event. Closed events are reserved for later regeneration.')
        self._event_id, self._selection_binding = event_id, binding

    def prepare_single(self, name, email, **kwargs):
        self.invalidate()
        return self.prepare([single_participant(name, email)], **kwargs)

    def prepare(self, participants, *, certificate_type='participation', output_format='PDF',
                display_title='', display_date='', template_key='template_certificate_no_line.jpg', output_directory=None):
        self.invalidate()
        lease, context, binding = self._context()
        event = next((e for e in context['events'] if e['id'] == self._event_id), None)
        if not event or event['state'] != 'active' or self._selection_binding != binding:
            raise PreparationError('Select an available registered event.')
        records = validate_participants(participants)
        if len(records) > min(context['max_batch_items'], 500):
            raise PreparationError('Participant count exceeds the registry batch limit; no split or truncation was performed.')
        if len(records) > context['daily_new_code_limit']:
            raise PreparationError('Participant count exceeds the configured daily new-code allowance. Remaining usage must still be checked by the registry later.')
        if len(records) > context['capacity']['available']:
            raise PreparationError('Insufficient currently reported capacity for new issuance. Regeneration is not available yet.')
        if certificate_type not in context['certificate_types'] or certificate_type != 'participation':
            raise PreparationError('Unsupported certificate type.')
        formats = {'PDF': ('pdf',), 'JPG': ('jpg',), 'Both': ('jpg', 'pdf')}.get(output_format)
        if not formats or not set(formats) <= set(context['formats']):
            raise PreparationError('Unsupported output format.')
        if not isinstance(display_title, str) or re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', display_title) or len(display_title.encode('utf-16-le')) // 2 > 1024:
            raise PreparationError('Invalid display title.')
        if not isinstance(display_date, str):
            raise PreparationError('Use DD/MM/YYYY for a display date override.')
        title = display_title.strip() or event['display_title']
        iso_date = event['display_date']
        if display_date.strip():
            try:
                if not re.fullmatch(r'\d{2}/\d{2}/\d{4}', display_date.strip()):
                    raise ValueError()
                iso_date = datetime.strptime(display_date.strip(), '%d/%m/%Y').date().isoformat()
            except ValueError:
                raise PreparationError('Use a valid DD/MM/YYYY display date override.') from None
        if not isinstance(template_key, str) or not template_key.strip():
            raise PreparationError('A template selection is required.')
        if output_directory is not None and (not isinstance(output_directory, str) or not output_directory.strip()):
            raise PreparationError('Invalid output directory selection.')
        # Bound known UTF-8 string content plus a conservative allowance for later
        # UUID/hash/profile/keys. This is an estimate, not a constructed request or
        # durable intent; 16.4 must check its final serialized bytes again.
        def wire_size(value):
            return len(json.dumps(value, ensure_ascii=False).encode('utf-8'))
        estimated_size = 1024 + sum(1024 + sum(wire_size(v) for v in
            (p.full_name, p.email, title, iso_date, template_key)) for p in records)
        if estimated_size > 2 * 1024 * 1024:
            raise PreparationError('Preparation exceeds the safe request size allowance; no truncation was performed.')
        prepared = PreparedIssuance(lease.user_id, context['registry_generation'], lease.revision,
            binding[1], self._input_revision, event['id'], records, certificate_type, formats,
            title, iso_date, template_key, output_directory)
        # Recheck after validation; a caller may share the auth/client across threads.
        self.auth.lease()
        if self.auth.revision != lease.revision or self.client.context_version != binding[1] or self.client.context != context:
            raise PreparationError('Registry context changed during preparation.')
        self._prepared = prepared
        return prepared

    def require_current(self, prepared):
        lease, context, binding = self._context()
        if (prepared is not self._prepared or prepared is None or prepared.input_revision != self._input_revision
                or prepared.session_revision != lease.revision or prepared.context_version != binding[1]
                or prepared.registry_generation != context['registry_generation']):
            raise PreparationError('Preparation is stale; validate again.')
        return prepared
