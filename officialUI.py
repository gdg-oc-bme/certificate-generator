"""Connected official UI. All I/O is delegated to OfficialController workers."""
import tkinter as tk
from tkinter import ttk,messagebox,simpledialog
from pathlib import Path
from contextlib import contextmanager
from registryUI import OfficialPreparationWindow
from officialController import OfficialController
from officialPresentation import COLORS, configure_styles, message_editor
from applicationShell import WheelDelta, viewport_target


class OfficialIssuanceWindow(OfficialPreparationWindow):
    def _create_form(self):
        configure_styles(self.window, ttk)
        style = ttk.Style(self.window)
        style.layout('Official.TNotebook.Tab', [])
        style.layout('Official.TNotebook', [('Notebook.client', {'sticky': 'nswe'})])
        style.configure('Official.TNotebook', background=COLORS['canvas'], borderwidth=0)
        style.configure('OfficialWarning.TLabel', background=COLORS['yellow_light'], foreground='#8A5A00', padding=10)
        style.configure('Danger.TButton', foreground=COLORS['red'], background=COLORS['surface'])
        self.sign_in_view = ttk.Frame(self.window, padding=(12, 4))
        layout = self._viewport(self.sign_in_view, center=True)
        cluster = ttk.Frame(layout, padding=8)
        cluster.pack(expand=True)
        ttk.Button(cluster, text='Back to mode selection', style='Secondary.TButton',
                   command=self.close).pack(anchor='w', pady=(0, 10))
        self.sign_in_form = ttk.Frame(cluster, style='Surface.TFrame', padding=(24, 16))
        self.sign_in_form.pack(fill='x')
        ttk.Label(cluster, text='GDGoC BME Tech Team', style='Muted.TLabel').pack(pady=(10, 0))
        self.sign_in_status = tk.StringVar(master=self.window)
        try:
            self.sign_in_logo = tk.PhotoImage(master=self.window, file=str(Path(__file__).with_name('logo.png'))).subsample(3, 3)
        except tk.TclError:
            ttk.Label(self.sign_in_form, text='GDGoC BME', style='OfficialTitle.TLabel').pack(pady=(0, 10))
        else:
            ttk.Label(self.sign_in_form, image=self.sign_in_logo, style='Field.TLabel').pack(pady=(0, 10))
        ttk.Label(self.sign_in_form, text='Welcome back', background=COLORS['surface'], style='OfficialTitle.TLabel').pack()
        ttk.Label(self.sign_in_form, text='Official mode is for authorized issuers. Sign in with your GDGoC account.',
                  wraplength='2.65i', justify='center',
                  style='Field.TLabel').pack(pady=(4, 16))
        self.form = ttk.Frame(self.window, style='TFrame', padding=(8, 4))
        self.form.pack(fill='x')
        self.form.columnconfigure(1, weight=1)
        self._shared_form = self.form
        self._regions = {'shared': self.form}
        self._region_rows = {}
        self._region = 'shared'
        self._view = 'home'
        self._view_ready = False
        self._authorized_view = False
        self._display_state = None
        self.workspace_shell = tk.Frame(self.window, bg='#F6F8FC')
        rail = ttk.Frame(self.workspace_shell, width=238)
        rail.pack(side='left', fill='y')
        rail.pack_propagate(False)
        self.sidebar = self._viewport(rail, center=True)
        self.sidebar.configure(padding=(15, 20))
        self.workspace_content = ttk.Frame(self.workspace_shell)
        self.workspace_content.pack(side='left', fill='both', expand=True)
        self.account_text = tk.StringVar(master=self.window)
        self.account_details = tk.StringVar(master=self.window)
        self.account_header = ttk.Frame(self.workspace_content, style='Surface.TFrame', padding=(30, 14))
        self.header_title = ttk.Label(self.account_header, style='CardTitle.TLabel')
        self.header_title.pack(side='left')
        ttk.Label(self.account_header, textvariable=self.account_text, style='CardTitle.TLabel').pack(side='right')
        tk.Label(self.account_header, text='●', fg=COLORS['green'], bg='white').pack(side='right', padx=6)
        tk.Label(self.account_header, text='OFFICIAL', fg=COLORS['green'], bg=COLORS['green_light'],
                 padx=9, pady=4, font=('Segoe UI Semibold', 8)).pack(side='right', padx=6)

    def _viewport(self, parent, *, center=False, minimum_width=0):
        viewport = ttk.Frame(parent)
        viewport.pack(fill='both', expand=True)
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        canvas = tk.Canvas(viewport, highlightthickness=0, bg=COLORS['canvas'], takefocus=True,
                           xscrollincrement=20, yscrollincrement=20)
        canvas.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(viewport, orient='vertical', command=canvas.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        if minimum_width or center:
            vertical.grid_remove()

        def show_vertical(first, last):
            vertical.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                vertical.grid_remove()
            elif not vertical.winfo_manager():
                vertical.grid()

        canvas.configure(yscrollcommand=show_vertical)
        if minimum_width:
            # Reserving the gutter keeps canvas width independent of vertical overflow.
            viewport.columnconfigure(1, minsize=vertical.winfo_reqwidth())
            horizontal = ttk.Scrollbar(viewport, orient='horizontal', command=canvas.xview)
            horizontal.grid(row=1, column=0, sticky='ew')
            horizontal.grid_remove()
            canvas.configure(xscrollcommand=horizontal.set)

            def fit_horizontal(event):
                if event.width - vertical.winfo_reqwidth() < minimum_width:
                    horizontal.grid()
                else:
                    horizontal.grid_remove()

            viewport.bind('<Configure>', fit_horizontal)
        page = ttk.Frame(canvas)
        item = canvas.create_window((0, 0), window=page, anchor='nw')

        def fit(event):
            options = {'width': max(minimum_width, canvas.winfo_width())}
            if center:
                options['height'] = max(canvas.winfo_height(), page.winfo_reqheight())
            if any(int(canvas.itemcget(item, key)) != value for key, value in options.items()):
                canvas.itemconfigure(item, **options)
            canvas.configure(scrollregion=canvas.bbox(item))

        wheel_x, wheel_y = WheelDelta(), WheelDelta()

        def route(event, amount=None, horizontal=False):
            if not viewport_target(event.widget, canvas, page):
                return
            if amount is None:
                amount = (wheel_x if horizontal else wheel_y).units(event.delta)
                units = 'units'
            else:
                units = 'pages'
            scroll = canvas.xview_scroll if horizontal else canvas.yview_scroll
            if amount:
                scroll(amount, units)
            return 'break'

        def reveal(event):
            target = event.widget
            if not isinstance(target, tk.Misc) or not str(target).startswith(str(page) + '.'):
                return
            top = target.winfo_rooty() - canvas.winfo_rooty()
            bottom = top + target.winfo_height() - canvas.winfo_height()
            left = target.winfo_rootx() - canvas.winfo_rootx()
            right = left + target.winfo_width() - canvas.winfo_width()
            for scroll, offset in ((canvas.yview_scroll, min(0, top) or max(0, bottom)),
                                   (canvas.xview_scroll, min(0, left) or max(0, right))):
                if offset:
                    scroll((abs(offset) + 19) // 20 * (1 if offset > 0 else -1), 'units')

        canvas.bind('<Configure>', fit)
        page.bind('<Configure>', fit)
        top = parent.winfo_toplevel()
        top.bind('<MouseWheel>', route, add='+')
        top.bind('<Prior>', lambda event: route(event, -1), add='+')
        top.bind('<Next>', lambda event: route(event, 1), add='+')
        if minimum_width:
            top.bind('<Shift-MouseWheel>', lambda event: route(event, horizontal=True), add='+')
            canvas.bind('<Left>', lambda event: canvas.xview_scroll(-1, 'units'))
            canvas.bind('<Right>', lambda event: canvas.xview_scroll(1, 'units'))
        top.bind('<FocusIn>', reveal, add='+')
        return page

    def _page(self, parent, title, subtitle):
        area = ttk.Frame(parent, padding=(34, 28, 34, 30))
        area.pack(fill='both', expand=True)
        page = self._viewport(area, minimum_width=390)
        ttk.Label(page, text=title, style='OfficialTitle.TLabel').pack(anchor='w')
        description = ttk.Label(page, text=subtitle, style='Subtitle.TLabel')
        description.pack(anchor='w', pady=(7, 22))
        page.bind('<Configure>', lambda e: description.configure(wraplength=max(1, e.width)), add='+')
        return page

    def _card(self, page, title=None):
        card = ttk.Frame(page, style='Surface.TFrame', padding=24)
        card.pack(fill='x', pady=(0, 16))
        card.columnconfigure(0, weight=1)
        if title:
            ttk.Label(card, text=title, style='CardTitle.TLabel').grid(row=0, column=0, sticky='w', pady=(0, 14))
        return card

    def _layout_region(self, name):
        self._region_rows[self._region] = self._row
        if not hasattr(self, 'notebook'):
            self.notebook = ttk.Notebook(self.workspace_content, style='Official.TNotebook', takefocus=False)
            # Keep page selection and review invalidation in the workspace navigation handler.
            self.notebook.bindtags(tuple(tag for tag in self.notebook.bindtags() if tag != 'TNotebook'))
            self.pages = {}
            for key, tab, title, sub in (
                    ('issue', 'Issue certificates', 'Generate certificates', 'Prepare a reviewed set of certificates for a registered event.'),
                    ('regenerate', 'Regenerate', 'Regenerate certificates', 'Create a new local copy using a public certificate code.'),
                    ('history', 'Issuance history', 'Issuance history', 'Find completed batches and export authoritative issuance records.'),
                    ('distribution', 'Distribution', 'Distribution', 'Review delivery settings for a confirmed batch.'),
                    ('recovery', 'Advanced recovery', 'Advanced recovery', 'Review interrupted work and reconcile the original operation.')):
                frame = ttk.Frame(self.notebook)
                self.notebook.add(frame, text=tab)
                page = self.pages[key] = self._page(frame, title, sub)
                self._regions[key] = self._card(page)
        self._region = name
        self.form = self._regions[name]
        self._row = self._region_rows.get(name, 0)

    def __init__(self,parent,*,controller=None):
        self._inputs = []
        self._combos = []
        self._controls = {}
        self._extra_ready = False
        self._shown_plan = None
        self._rendered_state = None
        super().__init__(parent,controller=controller or OfficialController())
        self.window.title('GDGoC BME — Official mode')
        self._layout_region('regenerate')
        self.codes=tk.StringVar(master=self.window, value='')
        self._entry('Existing public codes (comma separated; explicit regeneration)',self.codes)
        self._trace_input(self.codes, self._input_changed)
        self.match_info = tk.StringVar(master=self.window, value='Enter an existing certificate code to validate its registry record.')
        self._displayed_match = None
        match = self._label(variable=self.match_info)
        match.configure(background=COLORS['green_light'], foreground=COLORS['green'], padding=10)
        match.grid_configure(sticky='ew', pady=(0, 18))
        self.regen_format = self._combo('Output format', self.output_format, [])
        self._destination()
        self.regenerate_prepare_button=self._button('Validate regeneration',self._prepare_regeneration)
        self.regenerate_issue_button=self._button('Review and regenerate certificates',
                                                  lambda: self._issue(regeneration=True))
        self.batch = tk.StringVar(master=self.window, value='')
        self.batch_menus = []
        self._action_buttons = []
        self._layout_region('recovery')
        warning = self._label('Recovery actions can affect official issuance state.')
        warning.configure(background=COLORS['yellow_light'], foreground='#8A5A00', padding=11)
        warning.grid_configure(sticky='ew', pady=(0, 17))
        self.recovery_table = self._table(('Operation', 'State', 'Source'))
        self.recovery_notice = self._label('Discover operations to load the current inventory.')
        self._batch_field()
        self._destination()
        for label,command in [
            ('Discover local operations and remote reservations',lambda:self._act(self.controller.discover)),
            ('Resume / reconcile original batch',lambda:self._recover('resume')),
            ('Continue prepared reservation (explicit dispatch)',lambda:self._recover('continue')),
            ('Replay commit — original immutable manifest',lambda:self._recover('replay_commit')),
            ('Check safe abandonment eligibility',lambda:self._act(lambda:self.controller.check_abandonment(self._batch())) if self._batch() else None)]:
            self._action_buttons.append(self._button(label,command))
        self.replay_reservation_button=self._button('Replay missing reservation',lambda:self._recover('replay_reservation'))
        self.abandon_button=self._button('Abandon reviewed eligible reservation',self._abandon)
        self.abandon_button.grid_remove()
        self._label('Remote reservations without local intent cannot be reconstructed. No automatic replay or abandonment is performed.')
        self._layout_region('history')
        history = self.pages['history']
        bar = ttk.Frame(history)
        bar.pack(fill='x', before=self.form, pady=(0, 15))
        self.search = tk.StringVar(master=self.window)
        ttk.Label(bar, text='Search events or batches').pack(side='left', padx=(0, 8))
        query = ttk.Entry(bar, textvariable=self.search, width=12)
        query.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self._trace_input(self.search, lambda *_: self._render())
        export = ttk.Button(bar, text='Export CSV', style='Primary.TButton', command=self._export)
        export.pack(side='right')
        self.export_button = export
        self._action_buttons.append(export)
        self.history_table = self._table(('Event', 'Created', 'Status'))
        self.history_notice = self._label('Load the first page to view authorized completed batches.')
        self.batch_menu = self._batch_field()
        self._destination()
        for label,command in [
            ('Open distribution',lambda:self._open_workspace(3)),
            ('Retry confirmed publication only',self._retry_publication),
            ('List authorized completed batches (first page)',lambda:self._act(lambda:self.controller.list_completed(offset=0))),
            ('Next completed-batch page',self._next_page)]:
            self._action_buttons.append(self._button(label,command))
        self._layout_region('distribution')
        self.subject=tk.StringVar(master=self.window, value='Your certificate')
        self.folder=tk.StringVar(master=self.window, value='')
        self.attachment=tk.StringVar(master=self.window, value='preferred')
        self.reviewed=tk.BooleanVar(master=self.window, value=False)
        self._batch_field()
        self.form = self._card(self.pages['distribution'], 'Gmail delivery')
        self._row = 1
        self._entry('Subject', self.subject)
        self._label('Message')
        editor, self.mail_editor = message_editor(self.form, 'Please find your certificate attached.')
        editor.grid(row=self._row, column=0, sticky='ew', pady=(0, 12))
        self._row += 1
        self._inputs.append(self.mail_editor)
        self._combo('Gmail attachment preference',self.attachment,['preferred','pdf','jpg'])
        self._action_buttons.append(self._button('Connect Gmail account',lambda:self._act(lambda:self.controller.connect_google('gmail'))))
        self._action_buttons.append(self._button('Preview official Gmail delivery',lambda:self._preview('gmail')))
        self.form = self._card(self.pages['distribution'], 'Google Drive upload')
        self._row = 1
        self._entry('Private My Drive destination folder ID',self.folder)
        self._label('Official Drive permits verified owner-only My Drive destinations. Sharing permissions are never changed.')
        self._action_buttons.append(self._button('Connect Drive account',lambda:self._act(lambda:self.controller.connect_google('drive'))))
        self._action_buttons.append(self._button('Preview private official Drive upload',lambda:self._preview('drive')))
        self.form = self._card(self.pages['distribution'], 'Delivery review')
        self._row = 1
        checkbox=ttk.Checkbutton(self.form,text='Explicitly reviewed retry/resend — uncertain delivery may already have succeeded',variable=self.reviewed)
        checkbox.grid(row=self._row,column=0,columnspan=2,sticky='w',padx=12);self._row+=1
        review, self.review_text = message_editor(self.form, '', readonly=True)
        review.grid(row=self._row,column=0,columnspan=2,sticky='ew',padx=12);self._row+=1
        self.delivery_confirm_button = self._button('Confirm reviewed delivery plan',self._deliver)
        self._action_buttons.append(self.delivery_confirm_button)
        self._delivery_batch = self._batch()
        self._trace_input(self.batch, self._delivery_batch_changed)
        for variable, channel in ((self.subject, 'gmail'), (self.attachment, 'gmail'), (self.folder, 'drive')):
            self._trace_input(variable, lambda *_, channel=channel: self._delivery_input_changed(channel))
        self.mail_editor.edit_modified(False)
        self.mail_editor.bind('<<Modified>>', self._delivery_message_changed)
        self.home = ttk.Frame(self.workspace_content)
        overview = self._page(self.home, 'Overview', 'Your certificate workspace at a glance.')
        metrics = ttk.Frame(overview)
        metrics.pack(fill='x', pady=(0, 22))
        self.metrics = []
        for i, (title, color, note) in enumerate((
                ('Active events', 'blue', 'In the loaded catalog'), ('Batch limit', 'green', 'Certificates per batch'),
                ('Available capacity', 'yellow', 'In the current registry year'))):
            tile = ttk.Frame(metrics, style='Surface.TFrame', padding=20)
            tile.grid(row=0, column=i, sticky='nsew', padx=(0, 12 if i < 2 else 0))
            metrics.columnconfigure(i, weight=1, uniform='metric')
            ttk.Label(tile, text=title.upper(), style='Field.TLabel', foreground=COLORS['muted'], font=('Segoe UI Semibold', 8)).pack(anchor='w')
            value = tk.Label(tile, bg='white', fg=COLORS[color], font=('Segoe UI Semibold', 26))
            value.pack(anchor='w', pady=(8, 1))
            self.metrics.append(value)
            ttk.Label(tile, text=note, style='Muted.TLabel', background='white', wraplength=140).pack(anchor='w')
        panel = self._card(overview, 'Start something')
        actions = ttk.Frame(panel, style='Surface.TFrame')
        actions.grid(row=1, column=0, sticky='ew')
        for i, (title, description, color) in enumerate((
                ('Generate certificates', 'Prepare certificates for an event', 'blue'),
                ('Regenerate', 'Create a fresh copy from a certificate code', 'green'),
                ('View issuance history', 'Find batches and export issuance records', 'yellow'))):
            tile = tk.Frame(actions, bg='white', highlightbackground=COLORS['line'], highlightthickness=1, padx=16, pady=14)
            tile.grid(row=0, column=i, sticky='nsew', padx=(0, 10 if i < 2 else 0))
            actions.columnconfigure(i, weight=1, uniform='action')
            tk.Label(tile, text='●', fg=COLORS[color], bg='white', font=('Segoe UI', 16)).pack(anchor='w')
            ttk.Label(tile, text=title, style='Field.TLabel', wraplength=160).pack(anchor='w', pady=(6, 3))
            ttk.Label(tile, text=description, style='Muted.TLabel', background='white', wraplength=175).pack(anchor='w')
            ttk.Button(tile, text='Open', style='Secondary.TButton', command=lambda n=i:self._open_workspace(n)).pack(anchor='w', pady=(12, 0))
        def arrange_tiles(event):
            panel = event.widget
            compact = event.width < 560
            if getattr(panel, '_compact', None) == compact:
                return
            panel._compact = compact
            for index, tile in enumerate(panel.winfo_children()):
                tile.grid_configure(row=index if compact else 0, column=0 if compact else index,
                                    pady=(0, 8 if compact else 0), padx=(0, 0 if compact or index == 2 else 10))
                panel.columnconfigure(index, weight=int(index == 0 or not compact), uniform='' if compact else 'tiles')
        for row in (metrics, actions):
            row.bind('<Configure>', arrange_tiles)
        self.settings = ttk.Frame(self.workspace_content)
        settings_page = self._page(self.settings, 'Settings', 'Manage your account and registry connection.')
        self.settings_card = self._card(settings_page)
        ttk.Label(self.settings_card, text='Account', style='CardTitle.TLabel').pack(anchor='w', pady=(0, 14))
        for var in (self.account_text, self.account_details):
            ttk.Label(self.settings_card, textvariable=var, background='white').pack(anchor='w', pady=4)
        self.settings_session_buttons = []
        for label, command in [('Refresh session', lambda: self._action(self.controller.refresh)),
                               ('Revalidate context', lambda: self._action(self.controller.revalidate)),
                               ('Connection details', self._troubleshooting),
                               ('Rendering profile diagnostics', self._profile_details),
                               ('Sign out locally', self._sign_out)]:
            button = ttk.Button(self.settings_card, text=label, command=command, style="Secondary.TButton")
            button.pack(anchor='w', pady=4)
            if label in ('Refresh session', 'Revalidate context'):
                self.settings_session_buttons.append(button)
        brand = ttk.Frame(self.sidebar)
        brand.pack(fill='x', pady=(0, 24))
        if hasattr(self, 'sign_in_logo'):
            self.brand_logo = tk.PhotoImage(master=self.window, file=str(Path(__file__).with_name('logo.png')))
            factor = max(1, int(self.brand_logo.width()) // 72)
            self.brand_logo = self.brand_logo.subsample(factor)
            ttk.Label(brand, image=self.brand_logo).pack(side='left', padx=(2, 10))
        words = ttk.Frame(brand)
        words.pack(side='left')
        ttk.Label(words, text='GDGoC BME', font=('Segoe UI Semibold', 11)).pack(anchor='w')
        ttk.Label(words, text='Certificate Generator', style='Muted.TLabel', font=('Segoe UI', 8)).pack(anchor='w')
        ttk.Label(self.sidebar, text='WORKSPACE', style='Muted.TLabel', font=('Segoe UI Semibold', 8)).pack(anchor='w', padx=13, pady=(0, 8))
        self.navigation_buttons = {}
        for label, command in [('Overview', self._back_home),
                               ('Generate', lambda: self._open_workspace(0)),
                               ('Regenerate', lambda: self._open_workspace(1)),
                               ('Issuance history', lambda: self._open_workspace(2)),
                               ('Distribution', lambda: self._open_workspace(3)),
                               ('Advanced recovery', lambda: self._open_workspace(4)),
                               ('Settings', self._open_settings)]:
            icon = ('⌂', '+', '↻', '▤', '➤', '◇', '⚙')[len(self.navigation_buttons)]
            button = ttk.Button(self.sidebar, text=f'{icon}    {label}', command=command, style='Nav.TButton')
            button.pack(fill='x', pady=2)
            self.navigation_buttons[label] = button
        ttk.Button(self.sidebar, text='Switch mode', style='Nav.TButton', command=self.close).pack(side='bottom', fill='x')
        context_box = tk.Frame(self.sidebar, bg=COLORS['yellow_light'], padx=12, pady=11)
        context_box.pack(side='bottom', fill='x', pady=(14, 8))
        tk.Label(context_box, text='OFFICIAL WORKSPACE', bg=COLORS['yellow_light'], fg='#8A5A00',
                 font=('Segoe UI Semibold', 8)).pack(anchor='w')
        tk.Label(context_box, textvariable=self.account_text, bg=COLORS['yellow_light'], fg=COLORS['muted'],
                 font=('Segoe UI', 9)).pack(anchor='w', pady=(4, 0))
        note = tk.Frame(overview, bg=COLORS['blue_light'], padx=15, pady=12)
        note.pack(fill='x')
        tk.Label(note, text='REGISTRY STATUS', bg=COLORS['blue_light'], fg=COLORS['blue'],
                 font=('Segoe UI Semibold', 8)).pack(anchor='w')
        tk.Label(note, textvariable=self.status, bg=COLORS['blue_light'], fg='#3C4043',
                 justify='left', wraplength=480).pack(anchor='w', pady=(4, 0))
        for page in [settings_page, *self.pages.values()]:
            status = ttk.Label(page, textvariable=self.status, style='Muted.TLabel', wraplength=460)
            status.pack(anchor='w', pady=(12, 0))
            ttk.Label(page, textvariable=self.preparation_status, style='Muted.TLabel', wraplength=460).pack(anchor='w')
        self._view_ready = True
        self._extra_ready=True;self._render()

    def _batch_field(self):
        menu = self._combo('Selected batch or operation', self.batch, [])
        self.batch_menus.append(menu)
        menu.bind('<<ComboboxSelected>>', lambda event: self._render())
        return menu

    def _table(self, columns):
        tree = ttk.Treeview(self.form, columns=columns, show='headings', height=4)
        for column in columns:
            tree.heading(column, text=column.upper())
            tree.column(column, width=120, minwidth=40)
        tree.grid(row=self._row, column=0, sticky='ew', pady=(4, 14))
        self._row += 1
        def select(event):
            selection = tree.selection()
            if selection:
                self.batch.set(selection[0])
                self._render()
        tree.bind('<<TreeviewSelect>>', select)
        return tree

    def _destination(self):
        self._entry('Output directory', self.output_directory)
        self._button('Choose output directory', self._choose_output)

    @contextmanager
    def _issue_group(self):
        parent, row = self.form, self._row
        group = ttk.Frame(parent, style='Surface.TFrame')
        group.grid(row=row, column=0, columnspan=2, sticky='ew')
        group.columnconfigure(0, weight=1)
        self.form, self._row = group, 0
        try:
            yield group
        finally:
            self.form, self._row = parent, row + 1

    def _build_preparation_fields(self):
        self._layout_region('issue')
        self.event_menu = self._combo('Registered event', self.event, [])
        self.event_menu.bind('<<ComboboxSelected>>', self._select_event)
        self._catalog_notice = self._label(variable=self.catalog_status)
        self.source_menu = self._combo('Participant source', self.source, ['Single participant', 'CSV batch'])
        with self._issue_group() as self._single_fields:
            self._entry('Participant name', self.name)
            self._entry('Participant email', self.participant_email)
        with self._issue_group() as self._csv_fields:
            self._entry('Selected CSV file', self.csv_path)
            self._button('Choose official CSV', self._choose_csv)
        self.format_menu = self._combo('Output format', self.output_format, ['PDF', 'JPG', 'Both'])
        self._destination()
        self._options_open = tk.BooleanVar(master=self.window, value=False)
        self.options_button = ttk.Button(self.form, text='▸  Additional options', style='Secondary.TButton',
                                         command=self._toggle_options)
        self.options_button.grid(row=self._row, column=0, sticky='w', pady=(1, 15))
        self._row += 1
        with self._issue_group() as self._additional_fields:
            with self._issue_group() as self._eligibility_fields:
                self._combo('Eligibility for CSV', self.eligibility, ['Checked-in only', 'All registrants'])
            self.type_menu = self._combo('Certificate type', self.certificate_type, ['participation'])
            self._entry('Display title (optional)', self.display_title)
            self._entry('Display date (optional, DD/MM/YYYY)', self.display_date)
        self._show_issue_fields()
        self._label('Review certificates first checks your inputs.\nSelect it again after validation to review and confirm issuance.')
        self.issue_button = self._button('Review certificates', self._review_certificates)
        self.prepare_button = self.issue_button

    def _toggle_options(self):
        self._options_open.set(not self._options_open.get())
        self._show_issue_fields()

    def _show_issue_fields(self):
        self.options_button.configure(text=('▾' if self._options_open.get() else '▸') + '  Additional options')
        csv = self.source.get() == 'CSV batch'
        for frame, visible in ((self._single_fields, not csv), (self._csv_fields, csv),
                               (self._additional_fields, self._options_open.get()), (self._eligibility_fields, csv)):
            (frame.grid if visible else frame.grid_remove)()

    def _entry(self,title,variable,**kwargs):
        if title in ('Issuer email', 'Issuer password'):
            field = ttk.Frame(self.sign_in_form, style='Surface.TFrame')
            field.pack(fill='x', pady=(0, 10))
            field.columnconfigure(0, weight=1)
            ttk.Label(field, text='Email address' if title == 'Issuer email' else 'Password', style='Field.TLabel').grid(row=0, column=0, sticky='w', pady=(0, 3))
            widget = ttk.Entry(field, textvariable=variable, width=32, **kwargs)
            widget.grid(row=1, column=0, sticky='ew')
        else:
            widget = ttk.Entry(self.form, textvariable=variable, **kwargs)
            self._field(title, widget)
        self._inputs.append(widget)
        self._controls[title] = widget
        return widget

    def _create_login_button(self, parent):
        self._account_actions = parent
        button = ttk.Button(self.sign_in_form, text='Sign in', command=self._sign_in, style='Primary.TButton')
        button.pack(fill='x', pady=(4, 10))
        status_width = round(340 * self._display_scale())
        status = ttk.Label(self.sign_in_form, textvariable=self.sign_in_status, justify='center',
                           wraplength=status_width, style='Field.TLabel')
        status.pack(fill='x')
        self.sign_in_view.bind('<Configure>', lambda event: status.configure(
            wraplength=max(1, min(event.width - 32, status_width))))
        ttk.Button(self.sign_in_form, text='Trouble signing in?', command=self._troubleshooting,
                   style='Secondary.TButton').pack(pady=(6, 0))
        return button

    def _display_scale(self):
        return max(1, float(self.window.winfo_fpixels('1i')) / 96)
    def _combo(self,title,variable,values):
        widget = ttk.Combobox(self.form, textvariable=variable, values=values, state='readonly')
        self._field(title, widget)
        self._inputs.append(widget)
        self._combos.append(widget)
        self._controls[title] = widget
        return widget

    def _field(self, title, widget):
        ttk.Label(self.form, text=title, style='Field.TLabel').grid(row=self._row, column=0, sticky='w', pady=(0, 7))
        widget.grid(row=self._row+1, column=0, sticky='ew', pady=(0, 16))
        self._row += 2

    def _label(self,text='',variable=None):
        if text.startswith('Configuration:'):
            self._row += 1
            return
        if text.startswith('Official mode validates preparation only.'):
            text='GDGoC BME Certificate Generator — Official mode'
        label_style = 'Muted.TLabel'
        if text.startswith('GDGoC BME Certificate Generator'):
            label_style = 'OfficialTitle.TLabel'
        elif text.startswith(('Remote reservations', 'Official Drive permits')):
            label_style = 'OfficialWarning.TLabel'
        label = ttk.Label(self.form, text=text, textvariable=variable, wraplength=790, style=label_style)
        if self._region != 'shared' and label_style != 'OfficialWarning.TLabel':
            label.configure(background='white')
        label.grid(row=self._row, column=0, columnspan=2, sticky='w', pady=2)
        if variable is self.status or self._region != 'shared':
            self.form.bind('<Configure>', lambda event: label.configure(wraplength=max(1, event.width - 40)), add='+')
        self._row += 1
        return label
    def _button(self,title,command):
        widget = super()._button(title,command)
        primary = title in ('Review certificates', 'Validate regeneration', 'Export / retry authoritative CSV only',
                            'Preview official Gmail delivery', 'Confirm reviewed delivery plan')
        style = 'Danger.TButton' if title.startswith('Abandon reviewed') else 'Primary.TButton' if primary else 'Secondary.TButton'
        widget.configure(style=style)
        widget.grid_configure(sticky='w', padx=0, pady=(0, 10))
        return widget

    def _profile_details(self):
        import json
        from officialProfile import diagnostics, OfficialRenderError
        from applicationShell import resize_on_monitor
        try:
            details = json.dumps(diagnostics(), indent=2)
        except OfficialRenderError as error:
            details = f'Official rendering unavailable ({error.code}).'
        dialog = tk.Toplevel(self.window)
        dialog.transient(self.window)
        dialog.title('Rendering profile diagnostics')
        frame, _ = message_editor(dialog, details, readonly=True)
        frame.pack(fill='both', expand=True, padx=16, pady=16)
        ttk.Button(dialog, text='Close', command=dialog.destroy, style='Secondary.TButton').pack(pady=(0, 12))
        resize_on_monitor(dialog, 680, 480, (320, 240), source=self.window)

    def _troubleshooting(self):
        messagebox.showinfo('Troubleshooting and connection details',
            'Official mode requires REGISTRY_PROJECT_URL and REGISTRY_PUBLISHABLE_KEY. '
            'Use Refresh session or Revalidate context after signing in. '
            'If maintenance or recovery mode is reported, contact your registry administrator. '
            'New issuance uses the verified gdg-official-v3 rendering profile. Historical regeneration requires the original supported profile. '
            'Uncertain operations must be reconciled using their original batch.', parent=self.window)

    def _open_workspace(self, index):
        if not self.controller.authorized:
            return
        self._view = 'workspace'
        self.notebook.select(index)
        self._show_view()

    def _back_home(self):
        self._view = 'home'
        self._show_view()

    def _open_settings(self):
        if not self.controller.authorized:
            return
        self._view = 'settings'
        self._show_view()

    def _show_view(self):
        c = self.controller
        authenticated = c.authenticated
        authorized = c.authorized
        if not c.busy:
            self._authorized_view = authorized
        permitted = authenticated and (authorized or (c.busy and self._authorized_view))
        if not permitted:
            self._view = 'home'
            if self._display_state and self._display_state[1]:
                self.batch.set('')
        state = (authenticated, permitted, self._view, self.notebook.index("current") if permitted else None)
        if state == self._display_state:
            return
        previous = self._display_state
        self._display_state = state
        if (previous and previous[2] == 'workspace' and previous[3] in (0, 1)
                and previous[2:] != state[2:]):
            c.inputs_changed()
            if c.stage == 'prepared':
                c.stage = 'idle'
                c.status = 'Validate again before reviewing certificates.'
            self._render_current()
        if previous is None or authenticated != previous[0]:
            if authenticated:
                self.sign_in_view.pack_forget()
                self._shared_form.pack(fill='x')
            else:
                self._shared_form.pack_forget()
                self.sign_in_view.pack(fill='both', expand=True)
                self._controls['Issuer email'].focus_set()
        if previous is None or permitted != previous[1] or (previous[0] and not authenticated):
            from applicationShell import resize_on_monitor
            if permitted:
                resize_on_monitor(self.window, 1360, 900, (900, 600))
            else:
                resize_on_monitor(self.window, 500, 620, (380, 360), scale_to_dpi=True)
        if not permitted:
            self.workspace_shell.pack_forget()
            for view in (self.home, self.settings, self.notebook):
                view.pack_forget()
            if authenticated:
                self._shared_form.pack(fill='x')
            else:
                self._shared_form.pack_forget()
            self._account_actions.grid()
            return

        self._shared_form.pack_forget()
        self._account_actions.grid_remove()
        if previous is None or not previous[1]:
            self.workspace_shell.pack(fill='both', expand=True)
            self.account_header.pack(fill='x')
        if self._view == 'workspace':
            label = list(self.navigation_buttons)[self.notebook.index('current') + 1]
            current = self.notebook
        elif self._view == 'settings':
            label, current = 'Settings', self.settings
        else:
            label, current = 'Overview', self.home
        self.header_title.configure(text=label)
        for name, button in self.navigation_buttons.items():
            button.configure(style='NavActive.TButton' if label == name else 'Nav.TButton')
        for view in (self.home, self.settings, self.notebook):
            if view is not current:
                view.pack_forget()
        if not current.winfo_manager():
            current.pack(fill='both', expand=True)

    def _render(self):
        super()._render()
        if self._view_ready:
            message = self.controller.status
            if message in ('Signed out. Official issuance is unavailable; preparation only.',
                           'Signed out locally. No registry authorization.'):
                message = 'You’re signed out.'
            elif message == 'Checking authentication and registry authorization…':
                message = 'Signing in…'
            self.sign_in_status.set(message)
            self._show_view()
            self._rendered_state = self._presentation_state()

    def _presentation_state(self):
        controller = self.controller
        auth, client = controller.auth, controller.client
        return (
            controller.busy, controller.authenticated, controller.authorized,
            auth.revision if auth else None, client.context_version if client else None,
            controller.status, controller.stage, controller.batch_id, controller.selected_event_id,
            id(controller.prepared), id(controller.operations), id(controller.page),
            id(controller.delivery_plan), id(controller.abandon_plan),
        )

    def _poll(self):
        if self._closed:
            return
        self.controller.poll()
        if self._presentation_state() != self._rendered_state:
            self._render()
        self._after = self.window.after(100, self._poll)

    def _input_changed(self,*args):
        self.controller.inputs_changed()
        self.preparation_status.set('Inputs changed. Validate again before official issuance.')
        if self._extra_ready:
            self._show_issue_fields()
            self._render()

    def _prepare(self):
        c=self.controller
        options=dict(output_format=self.output_format.get(),output_directory=self.output_directory.get().strip() or None)
        source = self.source.get()
        recipients = (dict(csv_path=self.csv_path.get(), checked_in_only=self.eligibility.get() == 'Checked-in only')
                      if source == 'CSV batch' else dict(name=self.name.get(), email=self.participant_email.get()))
        c.prepare_inputs(source, **recipients, certificate_type=self.certificate_type.get(),
                         display_title=self.display_title.get(), display_date=self.display_date.get(), **options)
        self._render()

    def _prepare_regeneration(self):
        self.controller.prepare_regeneration([code.strip() for code in self.codes.get().split(',') if code.strip()],
            output_format=self.output_format.get(), output_directory=self.output_directory.get().strip() or None)
        self._render()

    def _review_certificates(self):
        c = self.controller
        if not c.authorized:
            return
        if c.can_issue and not hasattr(c.prepared, 'lookups'):
            self._issue()
        else:
            self._prepare()

    def _disable_additional_controls(self):
        if not self._extra_ready:
            return
        self.regenerate_prepare_button.configure(state='disabled')
        self.regenerate_issue_button.configure(state='disabled')
        for button in self._action_buttons:
            button.configure(state='disabled')
        self.replay_reservation_button.configure(state='disabled')
        self.abandon_button.grid_remove()

    def _issue(self, *, regeneration=False):
        c=self.controller
        if not c.can_issue:return
        p=c.prepared
        if regeneration != hasattr(p,'lookups'):
            return
        event = c.prepared_event()
        if event is None:
            return
        titles = dict.fromkeys(item['snapshot']['display_title'] for item in p.lookups) if regeneration else (p.display_title,)
        details = 'Display title: ' + ('\nDisplay title: '.join(title or 'Not set' for title in titles)) + '\n'
        if not regeneration:
            details += (f'Participant source: {self.source.get()}\n'
                + (f'CSV eligibility: {self.eligibility.get()}\n' if self.source.get() == 'CSV batch' else '')
                + f'Certificate type: {p.certificate_type}\n'
                + f'Display date: {p.display_date or "Not set"}\n')
        prompt=(f"{'Regenerate existing' if regeneration else 'Issue official'} certificates for {len(p.participants)} recipient(s)?\n"
            f"Registered event: {event['internal_label']}\nRegistered event UUID: {p.event_id}\n"
            f"{details}Formats: {', '.join(p.formats)}\nOutput: {p.output_directory}\n\n"
            'This dispatches a durable registry operation. Closing the window cannot cancel a dispatched mutation. '
            'Uncertain outcomes must be reconciled using the original batch.')
        if messagebox.askyesno('Confirm official issuance',prompt,parent=self.window) and c.prepared is p:
            c.generate(confirmed=True)
        self._render()

    def _act(self,action):action();self._render()
    def _batch(self):return self.batch.get().split(' | ',1)[0].strip() or self.controller.batch_id
    def _can_replay_reservation(self,batch):
        c=self.controller
        return bool(c.authorized and c.stage=='reservation_replay_available' and c.batch_id==batch)

    def _recover(self,action):
        batch=self._batch()
        if not batch:return
        if action=='replay_reservation' and not self._can_replay_reservation(batch):return
        text=f'{action}: original batch {batch}.\nNo replacement batch or manifest will be created. '
        if action=='resume':text+=('Uncertain mutations are reconciled first. An earlier abandonment attempt blocks further issuance; '
                                  'check safe abandonment eligibility if the original batch is still reserved. '
                                  'Other valid reservations may continue rendering and registry confirmation. ')
        if action=='replay_reservation':
            text+='Check current registry status and authorization. If the reservation already exists, reconcile it. If the registry reports it missing, replay the exact original reservation, including its original item IDs.'
        elif action=='replay_commit':text+='A prior request may already have succeeded. Only exact, authorized replay is permitted.'
        if messagebox.askyesno('Review recovery action',text,parent=self.window):
            self.controller.recover(batch,action=action,confirmed=True,output_directory=self.output_directory.get().strip() or None)
        self._render()
    def _retry_publication(self):
        if self._batch() and self.output_directory.get():self.controller.retry_publication(self._batch(),self.output_directory.get())
        self._render()
    def _abandon(self):
        batch=self._batch();plan=self.controller.abandon_plan
        if not plan or plan.batch_id!=batch:return
        sealed=bool(getattr(plan,'sealed',False))
        if messagebox.askyesno('Permanently retire reserved code claims',
            (f'Abandon sealed reservation {batch} after its definitive EVENT_UNAVAILABLE commit rejection?\nThe immutable commit manifest and dispatch history will be preserved.\n\n' if sealed else
             f'Abandon unsealed reservation {batch}?\n\n')+
            'Applicable reserved code claims will be permanently retired and cannot be reused. Existing issued regeneration claims remain issued. '
            'This is irreversible. The server decides the final lifecycle if another computer commits concurrently. '
            'A timeout does not prove cancellation; reconcile the original batch. Uncertain or in-flight commits are ineligible.',parent=self.window):
            self.controller.abandon_checked(batch,confirmed=True)
        self._render()
    def _export(self):
        if self._batch() and self.output_directory.get():self.controller.retry_export(self._batch(),self.output_directory.get())
        self._render()
    def _next_page(self):
        offset=self.controller.page.get('next_offset')
        if offset is not None:self.controller.list_completed(offset=offset)
        self._render()
    def _preview(self,channel):
        if channel == 'gmail':
            self._delivery_message_changed()
        if self._batch():self.controller.preview_delivery(channel,self._batch(),subject=self.subject.get(),body=self.mail_editor.get('1.0', 'end-1c'),
            folder=self.folder.get().strip(),selection=self.attachment.get() if channel=='gmail' else 'all')
        self._render()
    def _delivery_input_changed(self,channel):
        if not self._closed and self.controller.invalidate_delivery(channel):
            self._render()

    def _sync_delivery_batch(self):
        batch = self._batch()
        if batch != self._delivery_batch:
            self._delivery_batch = batch
            return self.controller.invalidate_delivery()
        return False

    def _delivery_batch_changed(self,*args):
        if not self._closed and self._sync_delivery_batch():
            self._render()

    def _delivery_message_changed(self,event=None):
        if self.mail_editor.edit_modified():
            self.mail_editor.edit_modified(False)
            self._delivery_input_changed('gmail')

    def _delivery_inputs_match(self,plan):
        return (plan.batch_id == self._batch()
                and (plan.channel != 'gmail' or (plan._subject == self.subject.get()
                     and plan._body == self.mail_editor.get('1.0', 'end-1c')
                     and plan.selection == self.attachment.get()))
                and (plan.channel != 'drive' or plan.destination == self.folder.get().strip()))

    def _deliver(self):
        plan=self.controller.delivery_plan
        if not plan:return
        if not self._delivery_inputs_match(plan):
            self.controller.invalidate_delivery(plan.channel)
            messagebox.showinfo('Preview again','Delivery inputs changed. Obtain a fresh verified preview before sending.',parent=self.window)
            self._render();return
        prompt=f'Connected Google account: {plan.sender}\nChannel: {plan.channel}\nDestination: {plan.destination}\nRecipients: {len(plan.recipients)}\nAttachments: {len(plan.filenames)}\n\nReview the complete inventory shown below. Previous successes are excluded by default.'
        if self.reviewed.get():prompt+='\nExplicit retry/resend selected: duplicates are possible, especially after uncertain outcomes.'
        if not messagebox.askyesno('Confirm official delivery',prompt,parent=self.window):return
        typed=None
        if plan.channel=='gmail' and len(plan.recipients)>10:
            typed=simpledialog.askstring('Large send confirmation',f'Type {len(plan.recipients)} to confirm the recipient count.',parent=self.window)
            if typed is None:
                return
            if typed != str(len(plan.recipients)):
                messagebox.showwarning('Recipient count does not match',
                                       f'The prepared delivery has {len(plan.recipients)} recipients. '
                                       'The entered count did not match. No email was sent.',
                                       parent=self.window)
                return
        if self.controller.delivery_plan is not plan:
            return
        if not self._delivery_inputs_match(plan):
            self._delivery_input_changed(plan.channel)
            return
        self.controller.deliver(confirmed=True,typed=typed,reviewed=bool(self.reviewed.get()))
        self.reviewed.set(False);self._render()

    def _render_current(self):
        if self._closed:
            return
        if self._extra_ready:
            self._sync_delivery_batch()
            plan = self.controller.delivery_plan
            if plan and not self._delivery_inputs_match(plan):
                self.controller.invalidate_delivery(plan.channel)
        super()._render_current()
        if not self._extra_ready:return
        c=self.controller
        for button in self.settings_session_buttons:
            button.configure(state='normal' if c.auth and not c.busy else 'disabled')
        authentication = 'signed in' if c.authenticated else 'signed out or expired'
        authorization = 'authorized' if c.authorized else 'not authorized'
        self.status.set(f'Authentication: {authentication}. Registry: {authorization}.\n{c.status}')
        stage = 'ready' if c.authorized and c.stage == 'signed_out' else c.stage
        self.preparation_status.set('Stage: '+stage+(f' | Original batch: {c.batch_id}' if c.batch_id else ''))
        for widget in self._inputs:
            widget.configure(state='disabled' if c.busy else ('readonly' if widget in self._combos else 'normal'))
        self.event_menu.configure(state='readonly' if c.authorized else 'disabled')
        self.issue_button.configure(state='normal' if c.authorized else 'disabled')
        if hasattr(self, '_catalog_notice'):
            catalog = self.catalog_status.get()
            if not self._choices or catalog.startswith('Catalog is truncated'):
                self._catalog_notice.grid()
            else:
                self._catalog_notice.grid_remove()
        if hasattr(self, 'regenerate_prepare_button'):
            self.regenerate_prepare_button.configure(state='normal' if c.authorized else 'disabled')
            self.regenerate_issue_button.configure(state='normal' if c.can_issue and hasattr(c.prepared, 'lookups') else 'disabled')
        for button in self._action_buttons:button.configure(state='normal' if c.authorized else 'disabled')
        self.delivery_confirm_button.configure(state='normal' if c.authorized and c.delivery_plan else 'disabled')
        self.replay_reservation_button.configure(state='normal' if self._can_replay_reservation(self._batch()) else 'disabled')
        plan=c.abandon_plan
        if c.authorized and plan and plan.batch_id==self._batch():
            self.abandon_button.grid();self.abandon_button.configure(state='normal')
        else:self.abandon_button.grid_remove()
        values = [r['batch_id']+' | '+r['stage'] for r in c.operations]+[r['id'] for r in c.page['batches']]
        for menu in getattr(self, 'batch_menus', [self.batch_menu]):
            menu.configure(values=values)
        if hasattr(self, 'metrics'):
            self._render_inventory(c)
        if not self.batch.get() and c.batch_id:self.batch.set(c.batch_id)
        if c.authorized:
            choice=next((label for id,label in self._choices if id==c.selected_event_id),None)
            self.event.set(choice or '')
        plan=c.delivery_plan
        if plan is not self._shown_plan:
            preview = getattr(self, '_email_preview', None)
            if preview is not None and preview.winfo_exists():
                preview.destroy()
            self._shown_plan=plan;self.review_text.configure(state='normal');self.review_text.delete('1.0','end')
            if plan:
                lines=[f'Google account: {plan.sender}',f'Destination: {plan.destination}']
                if plan.channel=='gmail':lines += [f'Subject: {plan._subject}',f'Body: {plan._body}']
                lines += [f'{email} <- {filename}' for email,filename in zip(plan.recipients,plan.filenames)] if plan.recipients else list(plan.filenames)
                self.review_text.insert('1.0','\n'.join(lines))
                if plan.channel == 'gmail' and c.authorized:
                    self._show_email_preview(plan)
            self.review_text.configure(state='disabled')

    def _show_email_preview(self, plan):
        from applicationShell import resize_on_monitor
        preview = self._email_preview = tk.Toplevel(self.window)
        preview.title('Email preview')
        preview.transient(self.window)
        preview.columnconfigure(0, weight=1)
        preview.rowconfigure(0, weight=1)
        card = ttk.Frame(preview, style='Surface.TFrame', padding=22)
        card.grid(row=0, column=0, sticky='nsew')
        card.columnconfigure(0, weight=1)
        card.rowconfigure(3, weight=1)
        ttk.Label(card, text='Email preview', style='OfficialTitle.TLabel',
                  background=COLORS['surface']).grid(row=0, column=0, sticky='w', pady=(0, 12))
        single = len(plan.recipients) == 1
        to = plan.recipients[0] if single else f'{len(plan.recipients)} recipients'
        ttk.Label(card, text=f'To: {to}', style='Field.TLabel').grid(row=1, column=0, sticky='w')
        subject = ttk.Label(card, text=f'Subject: {plan._subject}', style='Field.TLabel')
        subject.grid(row=2, column=0, sticky='w', pady=(6, 12))
        body, self.preview_message = message_editor(card, plan._body, readonly=True)
        body.grid(row=3, column=0, sticky='nsew')
        if single:
            attachment = ttk.Label(card, text=f'Attachment: {plan.filenames[0]}', style='Field.TLabel')
            attachment.grid(row=4, column=0, sticky='w', pady=(12, 4))
        else:
            recipients = '\n'.join(f'To: {recipient}   ·   Attachment: {filename}'
                                    for recipient, filename in zip(plan.recipients, plan.filenames))
            inventory, list_view = message_editor(card, recipients, readonly=True)
            list_view.configure(height=min(5, len(plan.recipients)))
            inventory.grid(row=4, column=0, sticky='ew', pady=(12, 4))
        ttk.Label(card, text=f'Connected Gmail account: {plan.sender}', style='Muted.TLabel',
                  background=COLORS['surface']).grid(row=5, column=0, sticky='w')
        close = ttk.Button(card, text='Close preview', command=preview.destroy, style='Secondary.TButton')
        close.grid(row=6, column=0, sticky='e', pady=(12, 0))
        close.focus_set()
        preview.bind('<Escape>', lambda event: preview.destroy())
        card.bind('<Configure>', lambda event: subject.configure(wraplength=max(1, event.width - 44)))
        resize_on_monitor(preview, 680, 480, (420, 320), source=self.window)

    def _render_inventory(self, c):
        context = c.client.context if c.authorized else None
        if context:
            role = context['role'].replace('_', ' ').title()
            user = context['user_id']
            self.account_text.set(f'{role} · {user[:8]}')
            self.account_details.set(f'User ID: {user}\nRegistry: {c.auth.config.project_url}')
            events = context['events']
            counts = (sum(e['state'] == 'active' for e in events), context['max_batch_items'], context['capacity']['available'])
            for metric, value in zip(self.metrics, counts):
                metric.configure(text=str(value))
        self.export_button.configure(state='normal' if c.authorized and self._batch() and self.output_directory.get() else 'disabled')
        self.regen_format.configure(values=self.format_menu.cget('values'))
        prepared = c.prepared if c.authorized else None
        if prepared is not self._displayed_match:
            self._displayed_match = prepared
            matches = getattr(prepared, 'lookups', ())
            self.match_info.set('\n'.join(
                f"{r['code']} · {r['snapshot']['name']} · {r['snapshot']['display_title']} · {r['issued_at']}"
                for r in matches) or 'Enter an existing certificate code to validate its registry record.')
        names = {e['id']: e['internal_label'] for e in context['events']} if context else {}
        rows = [(r['id'], (names.get(r['event_id'], r['event_id']), r['created_at'], r['state'])) for r in c.page['batches']]
        query = self.search.get().strip().casefold()
        rows = [r for r in rows if query in (r[0] + ' ' + str(r[1][0])).casefold()]
        self.recovery_notice.configure(text='' if c.operations else 'No unresolved operations found.' if c.stage == 'inventory' else 'Discover operations to load the current inventory.')
        operations = [(r['batch_id'], (r['batch_id'], r['stage'], 'Local' if r['local'] else 'Registry only')) for r in c.operations]
        for table, records in ((self.history_table, rows), (self.recovery_table, operations)):
            if getattr(table, '_records', None) != records:
                table.delete(*table.get_children())
                for identity, cells in records:
                    table.insert('', 'end', iid=identity, values=cells)
                table._records = records
        self.history_notice.configure(text='' if rows else 'No matching batches on this page.' if query else 'No completed batches on this page.' if c.stage == 'listed' else 'Load the first page to view authorized completed batches.')

    def _clear_sensitive_inputs(self):
        super()._clear_sensitive_inputs()
        for name in ('codes', 'batch', 'search', 'subject', 'folder', 'match_info',
                     'account_text', 'account_details'):
            variable = getattr(self, name, None)
            if variable is not None:
                variable.set('')
        self._shown_plan = self._displayed_match = None

    def close(self,*,destroy=True):
        if not self._closed and destroy and self.controller.busy:
            if not messagebox.askyesno('Remote work may be in flight',
                'Closing signs out locally but does not cancel a dispatched request. Reopen, sign in and reconcile the original batch. Close now?',parent=self.window):return
        if not self._closed:
            callback = getattr(self, 'on_closing', None)
            self.on_closing = None
            if destroy and callback is not None:
                callback()
        super().close(destroy=destroy)
