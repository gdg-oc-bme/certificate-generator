"""Preparation-only compatibility window and shared registry UI controller.

Workers never call Tk APIs. Main-thread polling consumes safe results. Logical
logout/window closure detaches services immediately; stale jobs clear their own
isolated sessions and cannot publish newer UI state.
"""
import os
from queue import Queue, Empty
import threading
from weakref import ref
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from registryConfig import RegistryConfig
from registryTransport import RequestsTransport, RegistryError
from registryAuth import AuthService
from registryClient import RegistryClient
from issuancePreparation import IssuancePreparer, PreparationError
from participantData import ParticipantError, read_official_participants


def _services():
    config = RegistryConfig.from_environment(os.environ)
    transport = RequestsTransport()
    auth = AuthService(config, transport)
    return auth, RegistryClient(config, auth, transport)


def _launch(job):
    threading.Thread(target=job, daemon=True, name='registry-auth').start()


_MESSAGES = {
    'configuration': 'Registry configuration is missing or invalid. Offline drafts remain available.',
    'authentication': 'Authentication failed. Sign in again.',
    'expired_session': 'Session expired. Refresh explicitly or sign in again.',
    'forbidden': 'Signed in, but not authorized as a registry issuer.',
    'maintenance': 'Registry maintenance: official preparation is unavailable.',
    'recovery_required': 'Registry recovery is required. Contact the registry administrator.',
    'generation_changed': 'Registry generation changed. Revalidate context explicitly.',
    'timeout': 'Registry request timed out. Retry the authentication action explicitly.',
    'connectivity': 'Registry connection failed. Check connectivity and retry explicitly.',
    'session_changed': 'Session changed; the old authentication result was discarded.',
    'malformed_response': 'The registry returned an unexpected response.',
}


class RegistryController:
    def __init__(self, *, factory=_services, launch=_launch):
        self._factory, self._launch = factory, launch
        self._owner = threading.get_ident()
        self._lock, self._results = threading.RLock(), Queue()
        self._ticket, self._pending_pair = 0, None
        self.auth = self.client = self.preparer = self.prepared = None
        self.selected_event_id = None
        self.busy = self.closed = False
        self.status = 'Signed out. Official issuance is unavailable; preparation only.'
        self._binding = None

    def _main(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError('Controller state must be accessed on the main thread')

    @property
    def authenticated(self):
        if not self.auth:
            return False
        try:
            self.auth.lease()
            return True
        except RegistryError:
            return False

    @property
    def authorized(self):
        return bool(not self.closed and not self.busy and self.authenticated and self.client.context)

    @staticmethod
    def _dispose(pair):
        if pair:
            pair[0].clear_session()
            pair[1].invalidate_context()

    def _clear_preparation(self):
        if self.preparer:
            self.preparer.invalidate(selection=True)
        self.prepared = self.selected_event_id = None
        self._binding = None

    def sign_out(self):
        """Immediate local sign-out; no remote logout is required for UI isolation."""
        self._main()
        with self._lock:
            self._ticket += 1
            self._clear_preparation()
            self._dispose(self._pending_pair)
            self._dispose((self.auth, self.client) if self.auth else None)
            self._pending_pair = None
            self.auth = self.client = self.preparer = None
            self.busy = False
            self.status = 'Signed out locally. No registry authorization.'
            self._drain_discarded()

    def _drain_discarded(self):
        while True:
            try:
                _, pair, _ = self._results.get_nowait()
                self._dispose(pair)
            except Empty:
                return

    def _begin(self, pair, action):
        self._ticket += 1
        ticket = self._ticket
        self._clear_preparation()
        pair[1].invalidate_context()
        self._pending_pair, self.busy = pair, True
        self.status = 'Checking authentication and registry authorization…'
        owner = ref(self)
        lock = self._lock
        dispose = self._dispose

        def work():
            with lock:
                controller = owner()
                if controller is None or controller.closed or ticket != controller._ticket:
                    dispose(pair)
                    return
            del controller
            category = None
            try:
                action()
                pair[1].get_context()
            except RegistryError as error:
                category = error.category
            except Exception:
                category = 'unexpected'
            with lock:
                controller = owner()
                if controller is None or controller.closed or ticket != controller._ticket:
                    dispose(pair)
                else:
                    controller._results.put((ticket, pair, category))
        self._launch(work)
        return True

    def sign_in(self, email, password):
        self._main()
        if self.closed or self.busy:
            return False
        self.sign_out()
        try:
            pair = self._factory()
        except Exception as error:
            self.status = _MESSAGES['configuration'] if isinstance(error, RegistryError) else 'Unable to initialize registry services.'
            return False
        return self._begin(pair, lambda: pair[0].sign_in(email, password))

    def refresh(self):
        self._main()
        if self.closed or self.busy or not self.auth:
            return False
        pair = self.auth, self.client
        return self._begin(pair, pair[0].refresh)

    def revalidate(self):
        self._main()
        if self.closed or self.busy or not self.auth:
            return False
        return self._begin((self.auth, self.client), lambda: self.auth.lease())

    def poll(self):
        """Only the main thread calls this (the view uses Tk after polling)."""
        self._main()
        if self.closed:
            return
        while True:
            try:
                ticket, pair, category = self._results.get_nowait()
            except Empty:
                break
            if ticket != self._ticket:
                self._dispose(pair)
                continue
            self.auth, self.client = pair
            self.preparer = IssuancePreparer(*pair)
            self._pending_pair, self.busy = None, False
            self.status = (_MESSAGES.get(category, 'Registry request failed safely; sign in or revalidate explicitly.')
                           if category else 'Signed in and authorized as a registry issuer. Preparation only; issuance unavailable.')
        if self.auth and not self.busy:
            try:
                lease = self.auth.lease()
                ctx = self.client.context
                binding = (lease.revision, self.client.context_version) if ctx else None
                if self._binding is not None and binding != self._binding:
                    self._clear_preparation()
                    self.status = 'Registry context changed. Revalidate and select an event again.'
                self._binding = binding
            except RegistryError as error:
                self._clear_preparation()
                self.client.invalidate_context()
                self.status = _MESSAGES.get(error.category, 'Signed out. Sign in again.')

    def select_event(self, event_id):
        self._main()
        if not self.authorized:
            raise PreparationError('A current authorized registry session is required.')
        self.inputs_changed()
        self.selected_event_id = None
        self.preparer.select_event(event_id)
        self.selected_event_id = event_id

    def inputs_changed(self):
        self._main()
        if self.preparer:
            self.preparer.invalidate()
        self.prepared = None

    def prepare_single(self, name, email, **kwargs):
        self._main()
        self.inputs_changed()
        if not self.authorized or not self.preparer:
            raise PreparationError('A current authorized registry session is required.')
        self.prepared = self.preparer.prepare_single(name, email, **kwargs)
        return self.prepared

    def prepare_csv(self, path, *, checked_in_only=True, **kwargs):
        self._main()
        self.inputs_changed()
        if not self.authorized or not self.preparer:
            raise PreparationError('A current authorized registry session is required.')
        dataset = read_official_participants(path, checked_in_only=checked_in_only)
        self.prepared = self.preparer.prepare(dataset.require_valid(), **kwargs)
        return self.prepared, dataset

    def close(self):
        self._main()
        self.sign_out()
        self.closed = True


class OfficialPreparationWindow:
    """Dedicated official mode, separate from offline renderer and Google actions."""
    def __init__(self, parent, *, controller=None):
        self.controller = controller or RegistryController()
        self.window = tk.Toplevel(parent)
        self.window.title('Official registry mode — preparation only')
        self.window.geometry('850x850')
        self._create_form()
        self._closed, self._after = False, None
        self._traces = []
        self.email = tk.StringVar(master=self.window, value='')
        self.password = tk.StringVar(master=self.window, value='')
        self.status = tk.StringVar(master=self.window, value=self.controller.status)
        self.event = tk.StringVar(master=self.window, value='')
        self.catalog_status = tk.StringVar(master=self.window, value='Sign in to load registered events.')
        self.source = tk.StringVar(master=self.window, value='Single participant')
        self.name = tk.StringVar(master=self.window, value='')
        self.participant_email = tk.StringVar(master=self.window, value='')
        self.csv_path = tk.StringVar(master=self.window, value='')
        self.eligibility = tk.StringVar(master=self.window, value='Checked-in only')
        self.certificate_type = tk.StringVar(master=self.window, value='participation')
        self.output_format = tk.StringVar(master=self.window, value='PDF')
        self.display_title = tk.StringVar(master=self.window, value='')
        self.display_date = tk.StringVar(master=self.window, value='')
        self.output_directory = tk.StringVar(master=self.window, value='')
        self.preparation_status = tk.StringVar(master=self.window, value='Not prepared. No official generation is available.')
        self._choices = []
        self._view_binding = None
        self._row = 0
        self._label('Official mode validates preparation only. It cannot issue, reserve, render or export.')
        self._entry('Issuer email', self.email)
        self._entry('Issuer password', self.password, show='*')
        actions = tk.Frame(self.form)
        actions.grid(row=self._row, column=0, columnspan=2, sticky='ew', padx=12, pady=4)
        self._row += 1
        self.login_button = self._create_login_button(actions)
        self.refresh_button = ttk.Button(actions, text='Refresh session', command=lambda: self._action(self.controller.refresh))
        self.context_button = ttk.Button(actions, text='Revalidate context', command=lambda: self._action(self.controller.revalidate))
        self.logout_button = ttk.Button(actions, text='Sign out locally', command=self._sign_out)
        for button in (self.refresh_button, self.context_button, self.logout_button):
            button.pack(side='left', padx=4)
        self._label(variable=self.status)
        self._label('Configuration: REGISTRY_PROJECT_URL and REGISTRY_PUBLISHABLE_KEY; no configuration is needed for offline drafts.')
        self._build_preparation_fields()
        for variable in (self.source, self.name, self.participant_email, self.csv_path, self.eligibility,
                         self.certificate_type, self.output_format, self.display_title, self.display_date, self.output_directory):
            self._trace_input(variable, self._input_changed)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self._destroyed, add='+')
        self._render()
        self._after = self.window.after(100, self._poll)

    def _trace_input(self, variable, callback):
        command = variable.trace_add('write', callback)
        if command:
            self._traces.append((variable, command))

    def _build_preparation_fields(self):
        self._layout_region('issue')
        self.event_menu = self._combo('Registered event (UUID identity)', self.event, [])
        self.event_menu.bind('<<ComboboxSelected>>', self._select_event)
        self._label(variable=self.catalog_status)
        self._combo('Recipient source', self.source, ['Single participant', 'CSV batch'])
        self._entry('Participant name (single)', self.name)
        self._entry('Participant email (single)', self.participant_email)
        self._entry('Official CSV path', self.csv_path)
        self._button('Choose official CSV', self._choose_csv)
        self._combo('Eligibility for CSV', self.eligibility, ['Checked-in only', 'All registrants'])
        self.type_menu = self._combo('Certificate type', self.certificate_type, ['participation'])
        self._layout_region('shared')
        self.format_menu = self._combo('Output format', self.output_format, ['PDF', 'JPG', 'Both'])
        self._layout_region('issue')
        self._entry('Display title override (blank = event default)', self.display_title)
        self._entry('Display date override DD/MM/YYYY (blank = event default)', self.display_date)
        self._label('Template: template_certificate_no_line.jpg (fingerprint/profile deferred)')
        self._layout_region('shared')
        self._entry('Output directory (optional until generation)', self.output_directory)
        self._button('Choose output directory', self._choose_output)
        self._layout_region('issue')
        self.prepare_button = self._button('Validate official preparation', self._prepare)
        self.issue_button = self._button('Official generation — unavailable', lambda: None)
        self.issue_button.configure(state='disabled')
        self._layout_region('shared')
        self._label(variable=self.preparation_status)

    def _create_form(self):
        canvas = tk.Canvas(self.window, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.window, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        self.form = ttk.Frame(canvas)
        form_id = canvas.create_window((0, 0), window=self.form, anchor='nw')
        self.form.bind('<Configure>', lambda event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(form_id, width=event.width))
        self.form.columnconfigure(1, weight=1)

    def _layout_region(self, name):
        pass

    def _create_login_button(self, parent):
        button = ttk.Button(parent, text='Sign in', command=self._sign_in)
        button.pack(side='left', padx=4)
        return button

    def _label(self, text='', variable=None):
        label = ttk.Label(self.form, text=text, textvariable=variable, wraplength=790)
        label.grid(row=self._row, column=0, columnspan=2, sticky='w', padx=12, pady=3)
        self._row += 1

    def _entry(self, title, variable, **kwargs):
        ttk.Label(self.form, text=title).grid(row=self._row, column=0, sticky='w', padx=12)
        widget = ttk.Entry(self.form, textvariable=variable, **kwargs)
        widget.grid(row=self._row, column=1, sticky='ew', padx=12, pady=3)
        self._row += 1
        return widget

    def _combo(self, title, variable, values):
        ttk.Label(self.form, text=title).grid(row=self._row, column=0, sticky='w', padx=12)
        widget = ttk.Combobox(self.form, textvariable=variable, values=values, state='readonly')
        widget.grid(row=self._row, column=1, sticky='ew', padx=12, pady=3)
        self._row += 1
        return widget

    def _button(self, title, command):
        widget = ttk.Button(self.form, text=title, command=command)
        widget.grid(row=self._row, column=0, columnspan=2, sticky='ew', padx=12, pady=3)
        self._row += 1
        return widget

    def _sign_in(self):
        password = self.password.get()
        self.password.set('')  # Clear even when duplicate action/configuration fails.
        self.controller.sign_in(self.email.get(), password)
        self._render()

    def _sign_out(self):
        self.password.set('')
        self.controller.sign_out()
        self._render()

    def _action(self, action):
        action()
        self._render()

    def _input_changed(self, *args):
        self.controller.inputs_changed()
        self.preparation_status.set('Inputs changed. Validate again; official generation remains unavailable.')

    def _choose_csv(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=[('CSV files', '*.csv')])
        if path:
            self.csv_path.set(path)

    def _choose_output(self):
        path = filedialog.askdirectory(parent=self.window)
        if path:
            self.output_directory.set(path)

    def _select_event(self, event=None):
        index = self.event_menu.current()
        if not isinstance(index, int) or not 0 <= index < len(self._choices):
            return
        try:
            self.controller.select_event(self._choices[index][0])
            self.preparation_status.set('Event selected. Validate recipients; no issuance is available.')
        except (PreparationError, RegistryError):
            self.event.set('')
            self.preparation_status.set('Select an active event under a current authorized context.')

    def _prepare(self):
        kwargs = dict(certificate_type=self.certificate_type.get(), output_format=self.output_format.get(),
            display_title=self.display_title.get(), display_date=self.display_date.get(),
            output_directory=self.output_directory.get().strip() or None)
        try:
            if self.source.get() == 'CSV batch':
                prepared, dataset = self.controller.prepare_csv(self.csv_path.get(),
                    checked_in_only=self.eligibility.get() == 'Checked-in only', **kwargs)
                suffix = f' {len(dataset.ineligible_rows)} intentionally ineligible row(s).'
            else:
                prepared = self.controller.prepare_single(self.name.get(), self.participant_email.get(), **kwargs)
                suffix = ''
            self.preparation_status.set(f'Validated {len(prepared.participants)} recipient(s).{suffix} No official issuance occurred.')
        except (ParticipantError, PreparationError) as error:
            self.preparation_status.set(str(error))  # Structured validation messages never include participant values.
        except RegistryError as error:
            self.preparation_status.set(_MESSAGES.get(error.category, 'Registry authorization is unavailable.'))
        self._render()

    def _render(self):
        try:
            self._render_current()
        except (RegistryError, PreparationError):
            # Expiry may cross the lease margin between polling and rendering.
            # Fail closed, without propagating a Tk callback error or raw details.
            self.controller.poll()
            self.status.set('Registry session/context is unavailable. Refresh or sign in explicitly.')
            self.event.set('')
            self._choices, self._view_binding = [], None
            self.event_menu.configure(values=[], state='disabled')
            self.prepare_button.configure(state='disabled')
            self.issue_button.configure(state='disabled')
            self._disable_additional_controls()

    def _disable_additional_controls(self):
        pass

    def _render_current(self):
        if self._closed:
            return
        c = self.controller
        authentication = 'signed in' if c.authenticated else 'signed out or expired'
        authorization = 'authorized' if c.authorized else 'not authorized'
        self.status.set(f'Authentication: {authentication}. Registry: {authorization}.\n{c.status}')
        self.login_button.configure(state='disabled' if c.busy else 'normal')
        for button in (self.refresh_button, self.context_button):
            button.configure(state='normal' if c.auth and not c.busy else 'disabled')
        self.prepare_button.configure(state='normal' if c.authorized else 'disabled')
        self.issue_button.configure(state='disabled')
        binding = (c.auth.revision, c.client.context_version) if c.authenticated and c.client.context else None
        if binding != self._view_binding:
            self._view_binding = binding
            self.event.set('')
            self.preparation_status.set('Authorization/context changed. Select an event and validate again.')
            self._choices = list(c.preparer.event_choices()) if binding is not None and c.preparer else []
            self.event_menu.configure(values=[label for _, label in self._choices])
        self.event_menu.configure(state='readonly' if c.authorized else 'disabled')
        if c.authorized:
            ctx = c.client.context
            self.type_menu.configure(values=ctx['certificate_types'])
            allowed = [name for name, formats in [('PDF', {'pdf'}), ('JPG', {'jpg'}), ('Both', {'jpg', 'pdf'})]
                       if formats <= set(ctx['formats'])]
            self.format_menu.configure(values=allowed)
            warning = ('Catalog is truncated (first 200 events only). Only listed events may be selected; '
                       'contact an administrator for missing events. ' if ctx['events_truncated'] else '')
            self.catalog_status.set(warning + (f"{len(ctx['events'])} registered events. Batch limit {ctx['max_batch_items']}; "
                f"annual capacity {ctx['capacity']['available']}. Daily allowance {ctx['daily_new_code_limit']} (remaining usage not exposed)."
                if ctx['events'] else 'No registered events are available.'))
        else:
            self.catalog_status.set('No current registry event authorization. Offline mode remains available.')

    def _poll(self):
        if not self._closed:
            self.controller.poll()
            self._render()
            self._after = self.window.after(100, self._poll)

    def _destroyed(self, event):
        if event.widget is self.window:
            self.close(destroy=False)

    def close(self, *, destroy=True):
        if self._closed:
            return
        self._closed = True
        for variable, command in self._traces:
            variable.trace_remove('write', command)
        self._traces.clear()
        self._clear_sensitive_inputs()
        self.controller.close()
        if self._after is not None:
            self.window.after_cancel(self._after)
            self._after = None
        if destroy:
            self.window.destroy()


    def _clear_sensitive_inputs(self):
        for variable in (self.email, self.password, self.name, self.participant_email,
                         self.csv_path, self.display_title, self.display_date, self.output_directory):
            variable.set('')
