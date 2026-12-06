from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident
from unittest.mock import MagicMock

import pytest

from registryUI import RegistryController, OfficialPreparationWindow
from registryAuth import AuthService
from registryClient import RegistryClient
from registryTransport import RegistryError, Response
from test_registry_auth import CONFIG, USER, tokens, Fake
from test_registry_client import context, ok, ID, OTHER


def factory(*responses, clock=lambda: 100):
    def create():
        fake = Fake(*responses)
        auth = AuthService(CONFIG, fake, clock=clock)
        return auth, RegistryClient(CONFIG, auth, fake)
    return create


class Jobs:
    def __init__(self):
        self.jobs = []
    def __call__(self, job):
        self.jobs.append(job)
    def run(self, index=0):
        self.jobs.pop(index)()


def controller(*responses, clock=lambda: 100):
    jobs = Jobs()
    c = RegistryController(factory=factory(*responses, clock=clock), launch=jobs)
    return c, jobs


def login(c, jobs):
    assert c.sign_in('issuer@example.test', 'synthetic')
    jobs.run()
    c.poll()


def test_missing_configuration_offline_available():
    def missing():
        raise RegistryError('configuration')
    c = RegistryController(factory=missing, launch=Jobs())
    c.sign_in('issuer@example.test', 'synthetic')
    assert not c.busy and not c.authorized
    assert 'configuration' in c.status.lower()


def test_login_requires_context_and_no_duplicate_actions():
    c, jobs = controller(Response(200, tokens()), ok(context()))
    assert c.sign_in('issuer@example.test', 'synthetic')
    assert not c.sign_in('issuer@example.test', 'synthetic') and not c.authorized
    jobs.run()
    assert not c.authorized  # worker never updates UI/controller presentation state
    c.poll()
    assert c.authorized and c.authenticated
    c.select_event(ID)
    assert c.selected_event_id == ID


@pytest.mark.parametrize('error,expected', [('FORBIDDEN', 'not authorized'),
    ('REGISTRY_MAINTENANCE', 'maintenance'), ('RECOVERY_REQUIRED', 'recovery'),
    ('GENERATION_CHANGED', 'generation')])
def test_authenticated_but_unavailable_context(error, expected):
    status = {'FORBIDDEN':403, 'REGISTRY_MAINTENANCE':503, 'RECOVERY_REQUIRED':503, 'GENERATION_CHANGED':409}[error]
    c, jobs = controller(Response(200, tokens()), Response(status, {'error': {'code': error}, 'request_id': ID}))
    login(c, jobs)
    assert c.authenticated and not c.authorized and expected in c.status.lower()
    assert c.selected_event_id is None


@pytest.mark.parametrize('response', [Response(400, {'message': 'SECRET'}), RegistryError('timeout'), RegistryError('connectivity')])
def test_failed_authentication_safe_status(response):
    c, jobs = controller(response)
    login(c, jobs)
    assert not c.authorized and not c.authenticated
    assert 'SECRET' not in c.status


def test_expiration_explicit_refresh_and_selection_clear():
    now = [100]
    c, jobs = controller(Response(200, tokens()), ok(context()), Response(200, tokens()), ok(context()), clock=lambda: now[0])
    login(c, jobs)
    c.select_event(ID)
    c.prepare_single('Synthetic', 'a@example.test')
    now[0] = 5000
    c.poll()
    assert not c.authorized and c.prepared is None and c.selected_event_id is None
    assert c.refresh()
    jobs.run(); c.poll()
    assert c.authorized and c.selected_event_id is None


def test_logout_discards_queued_success_and_allows_new_account():
    c, jobs = controller(Response(200, tokens()), ok(context()))
    c.sign_in('first@example.test', 'synthetic')
    jobs.run()  # success queued before logout
    c.sign_out()
    c.poll()
    assert not c.authenticated and not c.authorized
    login(c, jobs)
    assert c.authorized


def test_closed_window_discards_queued_worker_and_credentials():
    c, jobs = controller(Response(200, tokens()), ok(context()))
    c.sign_in('first@example.test', 'synthetic')
    c.close()
    jobs.run(); c.poll()
    assert not c.authorized and c.closed


def test_old_inflight_login_cannot_restore_replaced_ui():
    entered, release = Event(), Event()
    def delayed():
        entered.set()
        assert release.wait(5)
        return Response(200, tokens())
    c, jobs = controller(delayed, ok(context()))
    c.sign_in('first@example.test', 'synthetic')
    with ThreadPoolExecutor() as pool:
        old = pool.submit(jobs.run)
        assert entered.wait(5)
        c.sign_out()
        c._factory = factory(Response(200, tokens()), ok(context()))
        login(c, jobs)
        new_auth = c.auth
        release.set(); old.result(); c.poll()
    assert c.auth is new_auth and c.authorized


def test_controller_main_thread_boundary():
    c, _ = controller()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(c.poll)
        with pytest.raises(RuntimeError):
            future.result()


def test_context_revalidation_clears_events_and_preparation():
    c, jobs = controller(Response(200, tokens()), ok(context()), ok({**context(), 'registry_generation': OTHER}))
    login(c, jobs)
    c.select_event(ID)
    c.prepare_single('Synthetic', 'a@example.test')
    assert c.revalidate()
    assert c.selected_event_id is None and c.prepared is None and not c.authorized
    jobs.run(); c.poll()
    assert c.authorized and c.selected_event_id is None


def test_input_change_invalidates_prepared_data():
    c, jobs = controller(Response(200, tokens()), ok(context()))
    login(c, jobs); c.select_event(ID)
    prepared = c.prepare_single('Synthetic', 'a@example.test')
    c.inputs_changed()
    assert c.prepared is None
    with pytest.raises(ValueError):
        c.preparer.require_current(prepared)


def test_widget_password_mask_clear_disabled_generation_and_close(monkeypatch):
    import registryUI as ui
    widgets = MagicMock()
    owner = get_ident()
    class Var:
        def __init__(self, value=''):
            self.value = value
        def get(self): return self.value
        def set(self, value):
            assert get_ident() == owner
            self.value = value
        def trace_add(self, *args): pass
    widgets.StringVar.side_effect = lambda **kw: Var(kw.get('value', ''))
    monkeypatch.setattr(ui, 'tk', widgets)
    monkeypatch.setattr(ui, 'ttk', widgets)
    c, jobs = controller(Response(200, tokens()), ok(context()))
    window = OfficialPreparationWindow(widgets.Tk(), controller=c)
    assert any(call.kwargs.get('show') == '*' for call in widgets.Entry.call_args_list)
    window.password.set('synthetic-password')
    window.email.set('issuer@example.test')
    window._sign_in()
    assert window.password.get() == '' and c.busy
    with ThreadPoolExecutor() as pool:
        pool.submit(jobs.run).result()
    window._poll()  # Main thread consumes results and updates widgets.
    assert c.authorized
    assert window.issue_button.configure.call_args.kwargs['state'] == 'disabled'
    window.close()
    assert c.closed


def test_queued_login_closed_before_start_never_authenticates():
    c, jobs = controller()  # No synthetic responses: any dispatch would fail.
    c.sign_in('issuer@example.test', 'synthetic')
    pair = c._pending_pair
    c.close()
    jobs.run()
    assert not pair[0]._transport.calls


def test_external_context_invalidation_clears_selection():
    c, jobs = controller(Response(200, tokens()), ok(context()))
    login(c, jobs); c.select_event(ID)
    c.prepare_single('Synthetic', 'a@example.test')
    c.client.invalidate_context(); c.poll()
    assert c.selected_event_id is None and c.prepared is None and not c.authorized


def test_empty_and_truncated_catalog_status_is_explicit():
    c, jobs = controller(Response(200, tokens()), ok({**context(), 'events': [], 'events_truncated': True}))
    login(c, jobs)
    assert c.authorized and c.preparer.catalog_truncated and c.preparer.event_choices() == ()
    with pytest.raises(ValueError):
        c.select_event(ID)


@pytest.fixture
def gui_navigation(monkeypatch):
    import GUI
    widgets = MagicMock()
    monkeypatch.setattr(GUI, 'tk', widgets)
    monkeypatch.setattr(GUI, 'ttk', MagicMock())
    monkeypatch.setattr(GUI, 'CanvasProgressBar', MagicMock())

    def setup():
        GUI.setup_gui()
        widgets.Menu.return_value.add_command.assert_not_called()
        buttons = {call.kwargs['text']: call.kwargs['command'] for widget in (widgets.Button, GUI.ttk.Button)
                   for call in widget.call_args_list}
        return widgets.Tk.return_value, buttons

    return setup


def test_offline_gui_startup_does_not_construct_registry(monkeypatch, gui_navigation):
    import officialUI
    import registryUI

    def forbidden(*args, **kwargs):
        pytest.fail('offline startup or navigation attempted registry construction')

    monkeypatch.setattr(registryUI, '_services', forbidden)
    monkeypatch.setattr(registryUI, 'OfficialPreparationWindow', forbidden)
    monkeypatch.setattr(officialUI, 'OfficialIssuanceWindow', forbidden)

    root, buttons = gui_navigation()
    root.title.assert_called_once_with('GDGoC BME Certificate Generator')
    assert {'Open offline mode', 'Open official mode', 'Back to mode selection'} <= buttons.keys()
    assert {'Select CSV File', 'Generate Certificates', 'Preview Single Certificate',
            'Generate Single Certificate', 'Upload to Drive', 'Preview Email Distribution'} <= buttons.keys()
    buttons['Open offline mode']()
    root.lift.assert_called_once_with()


def test_official_navigation_opens_complete_workflow(monkeypatch, gui_navigation):
    import GUI
    import officialUI
    import registryUI

    open_official = MagicMock()
    open_preparation = MagicMock()
    monkeypatch.setattr(GUI.sys, 'platform', 'win32')
    monkeypatch.delattr(GUI.sys, 'frozen', raising=False)
    monkeypatch.setattr(officialUI, 'OfficialIssuanceWindow', open_official)
    monkeypatch.setattr(registryUI, 'OfficialPreparationWindow', open_preparation)

    root, buttons = gui_navigation()
    open_official.assert_not_called()
    buttons['Open official mode']()
    open_official.assert_called_once_with(root)
    open_preparation.assert_not_called()


def test_frozen_official_navigation_keeps_offline_accessible(monkeypatch, gui_navigation):
    import GUI
    import officialUI

    open_official = MagicMock()
    show_error = MagicMock()
    monkeypatch.setattr(GUI.sys, 'platform', 'win32')
    monkeypatch.setattr(GUI.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(officialUI, 'OfficialIssuanceWindow', open_official)
    monkeypatch.setattr(GUI.messagebox, 'showerror', show_error)

    root, buttons = gui_navigation()
    buttons['Open official mode']()
    open_official.assert_not_called()
    show_error.assert_called_once()
    assert show_error.call_args.kwargs['parent'] is GUI.tk.Toplevel.return_value
    assert 'No registry request was made' in show_error.call_args.args[1]
    root.lift.assert_not_called()  # A blocked official action does not invoke offline mode.
    buttons['Open offline mode']()
    root.lift.assert_called_once_with()
