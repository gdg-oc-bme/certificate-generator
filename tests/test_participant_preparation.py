from dataclasses import FrozenInstanceError

import pandas as pd
import pytest

from participantData import Participant, ParticipantError, read_official_participants, single_participant
from issuancePreparation import IssuancePreparer, PreparationError
from registryTransport import RegistryError
from test_registry_client import ready, context, ok, ID, OTHER


@pytest.mark.parametrize('email,canonical', [(' User.Name+tag@Example.TEST ', 'user.name+tag@example.test'),
    ("O'Brien@example.test", "o'brien@example.test"), ('a/b@example.test', 'a/b@example.test')])
def test_registry_email_identity(email, canonical):
    p = single_participant('أحمد محمد', email)
    assert p.full_name == 'أحمد محمد' and p.original_email == email
    assert p.email_identity == canonical and p.email == email.strip(' ')
    with pytest.raises(FrozenInstanceError):
        p.email = 'other@example.test'


@pytest.mark.parametrize('email', ['', 'a', '@example.test', '=a@example.test', '.a@example.test',
    'a..b@example.test', 'a.@example.test', 'a@-example.test', 'a@example-.test',
    'a@example..test', 'é@example.test', '\ta@example.test', 'a@example.test\n',
    'x' * 65 + '@example.test'])
def test_invalid_emails(email):
    with pytest.raises(ParticipantError):
        single_participant('Synthetic Name', email)


@pytest.mark.parametrize('name', ['', ' ', 'bad\nname', 'x' * 1025, '\ud800'])
def test_invalid_names(name):
    with pytest.raises(ParticipantError):
        single_participant(name, 'a@example.test')


def write_csv(tmp_path, rows):
    path = tmp_path / 'synthetic.csv'
    pd.DataFrame(rows, columns=['First Name', 'Last Name', 'Email', 'Checkin Date (UTC)']).to_csv(
        path, index=False, encoding='utf-8-sig')
    return path


def test_csv_associations_and_ineligible_rows(tmp_path):
    path = write_csv(tmp_path, [('أحمد', 'محمد', 'A@example.test', 'anything'),
        ('Missing', '', '', ''), ('أحمد', 'محمد', 'B@example.test', '2026-11-28')])
    data = read_official_participants(path)
    assert data.ineligible_rows == (3,) and not data.problems
    assert [(p.full_name, p.email_identity, p.source_row) for p in data.require_valid()] == [
        ('أحمد محمد', 'a@example.test', 2), ('أحمد محمد', 'b@example.test', 4)]


def test_invalid_eligible_and_duplicate_rows_block_whole_batch(tmp_path):
    path = write_csv(tmp_path, [('One', 'Name', 'A@example.test', 'yes'),
        ('Two', 'Name', 'a@example.test', 'yes'), ('Three', 'Name', '', 'yes'),
        ('', 'Name', 'c@example.test', 'yes')])
    data = read_official_participants(path)
    assert [p.source_row for p in data.problems] == [3, 4, 5]
    assert data.problems[0].related_row == 2
    with pytest.raises(ParticipantError) as caught:
        data.require_valid()
    assert 'row 3' in str(caught.value) and 'a@example' not in str(caught.value)


def test_all_registrants_requires_no_checkin_column(tmp_path):
    path = tmp_path / 'synthetic.csv'
    pd.DataFrame([{'First Name': 'Synthetic', 'Last Name': 'Name', 'Email': 'a@example.test'}]).to_csv(path, index=False)
    assert len(read_official_participants(path, checked_in_only=False).require_valid()) == 1
    with pytest.raises(ParticipantError):
        read_official_participants(path)


def test_empty_and_missing_columns(tmp_path):
    path = write_csv(tmp_path, [])
    with pytest.raises(ParticipantError):
        read_official_participants(path).require_valid()
    pd.DataFrame([{'First Name': 'Synthetic'}]).to_csv(path, index=False)
    with pytest.raises(ParticipantError):
        read_official_participants(path)


def preparer():
    client, auth, fake = ready()
    p = IssuancePreparer(auth, client)
    p.select_event(ID)
    return p, auth, client, fake


def test_single_preparation_and_defaults():
    p, _, _, fake = preparer()
    data = p.prepare_single('Synthetic Name', 'a@example.test', output_format='Both')
    assert data.event_id == ID and data.formats == ('jpg', 'pdf')
    assert data.certificate_type == 'participation' and data.display_date is None
    assert data.participants[0].email_identity == 'a@example.test'
    assert p.require_current(data) is data
    assert len(fake.calls) == 1  # context only; never reserve/commit/abandon


@pytest.mark.parametrize('kwargs', [dict(output_format='PNG'), dict(certificate_type='speaker'),
    dict(display_date='2026-11-28'), dict(display_date='31/02/2026')])
def test_unsupported_formats_types_and_bad_dates(kwargs):
    p, _, _, _ = preparer()
    with pytest.raises(PreparationError):
        p.prepare_single('Synthetic Name', 'a@example.test', **kwargs)


def test_explicit_date_override_and_identity_separation():
    p, _, _, _ = preparer()
    data = p.prepare_single('Synthetic', 'a@example.test', display_title='Different display', display_date='28/11/2026')
    assert data.event_id == ID and data.display_title == 'Different display' and data.display_date == '2026-11-28'


@pytest.mark.parametrize('change', ['logout', 'context', 'input', 'expiry'])
def test_stale_preparation_cannot_authorize(change):
    p, auth, client, fake = preparer()
    data = p.prepare_single('Synthetic', 'a@example.test')
    if change == 'logout':
        auth.clear_session()
    elif change == 'context':
        fake.responses.append(ok(context()))
        client.get_context()
    elif change == 'expiry':
        auth._clock = lambda: 99999
    else:
        p.invalidate()
    with pytest.raises((PreparationError, RegistryError)):
        p.require_current(data)


@pytest.mark.parametrize('alter', [lambda c: c.update(events=[]),
    lambda c: c['events'][0].update(state='closed'), lambda c: c.update(mode='recovery'),
    lambda c: c.update(formats=['jpg']), lambda c: c.update(max_batch_items=1),
    lambda c: c['capacity'].update(available=0)])
def test_context_limits_and_unavailable_events(alter):
    p, _, client, _ = preparer()
    c = context()
    alter(c)
    # Simulate a context snapshot exposed by a test client; preparation must fail closed.
    client._context = c
    with pytest.raises(PreparationError):
        p.prepare([single_participant('One', 'a@example.test'), single_participant('Two', 'b@example.test')])


def test_duplicate_identity_and_empty_preparation():
    p, _, _, _ = preparer()
    for participants in ([], [single_participant('One', 'A@example.test'), single_participant('Two', 'a@example.test')]):
        with pytest.raises((PreparationError, ParticipantError)):
            p.prepare(participants)


def test_event_uuid_disambiguation_and_truncation():
    p, _, client, _ = preparer()
    client._context['events'].append({**context()['events'][0], 'id': OTHER})
    client._context['events_truncated'] = True
    choices = p.event_choices()
    assert len(choices) == 2 and choices[0][0] != choices[1][0]
    assert ID in choices[0][1] and OTHER in choices[1][1]
    p.select_event(OTHER)
    assert p.prepare_single('Synthetic', 'a@example.test').event_id == OTHER
    assert p.catalog_truncated


def test_daily_ceiling_and_wire_size_bound():
    p, _, client, _ = preparer()
    client._context['daily_new_code_limit'] = 1
    with pytest.raises(PreparationError):
        p.prepare([single_participant('One', 'a@example.test'), single_participant('Two', 'b@example.test')])
    client._context['daily_new_code_limit'] = 500
    records = [single_participant('أ' * 1000, f'p{i}@example.test') for i in range(500)]
    with pytest.raises(PreparationError, match='request size'):
        p.prepare(records, display_title='أ' * 1000)


def test_existing_offline_functions_never_call_registry(monkeypatch, tmp_path):
    import GUI
    from test_gui_actions import configure_batch, run_batch_ui, DummyEntry, DummyVar, DummyProgressbar, DummyRoot
    from registryClient import RegistryClient
    def forbidden(*args, **kwargs):
        pytest.fail('offline action called registry')
    monkeypatch.setattr(RegistryClient, '_call', forbidden)
    configure_batch(monkeypatch, tmp_path, ['Synthetic Name'])
    monkeypatch.setattr(GUI.ce, 'edit_certificate', lambda *a, **k: [str(tmp_path / 'draft.jpg')])
    monkeypatch.setattr(GUI.ce, 'preview_certificate', lambda *a, **k: str(tmp_path / 'preview.jpg'))
    monkeypatch.setattr(GUI, 'open_file', lambda *a: None)
    monkeypatch.setattr(GUI.tempfile, 'gettempdir', lambda: str(tmp_path))
    run_batch_ui()
    for action in (GUI.generate_single_certificate, GUI.preview_single_certificate):
        action(DummyEntry('Synthetic'), DummyEntry(''), DummyEntry(''), DummyVar(), DummyProgressbar(), DummyRoot())
