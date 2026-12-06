import subprocess
import sys
import textwrap
from pathlib import Path


def run_tk_script(script, isolated_operational_storage):
    bootstrap = textwrap.dedent("""
        import os
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path.cwd() / 'tests'))
        import legacyFilesystem

        synthetic = Path(sys.argv[1])
        os.environ['LOCALAPPDATA'] = str(synthetic)
        os.environ.pop('REGISTRY_PROJECT_URL', None)
        os.environ.pop('REGISTRY_PUBLISHABLE_KEY', None)
        legacyFilesystem._known_folder = lambda identifier: synthetic
        legacyFilesystem.native_home = lambda: synthetic.parent / 'synthetic-home'
    """)
    result = subprocess.run([sys.executable, '-B', '-c', bootstrap + textwrap.dedent(script),
                             str(isolated_operational_storage)],
                            cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_mode_buttons_invoke_the_supplied_production_actions(isolated_operational_storage):
    run_tk_script("""
        import tkinter as tk
        from applicationShell import ModeChooser
        root = tk.Tk()
        root.withdraw()
        chosen = []
        chooser = ModeChooser(root, lambda: chosen.append('offline'),
                              lambda: chosen.append('official'), root.destroy)
        try:
            root.update_idletasks()
            chooser.offline_button.invoke()
            chooser.official_button.invoke()
            assert chosen == ['offline', 'official']
            chooser.window.minsize(1, 1)
            chooser.window.geometry('360x260')
            root.update()
            canvas = next(w for w in chooser.window.winfo_children() if isinstance(w, tk.Canvas))
            assert canvas.xview()[1] < 1 and canvas.yview()[1] < 1
            canvas.xview_moveto(1); canvas.yview_moveto(1)
            assert canvas.xview()[0] > 0 and canvas.yview()[0] > 0
        finally:
            root.destroy()
    """, isolated_operational_storage)


def test_production_startup_switches_to_offline_and_back(isolated_operational_storage):
    run_tk_script('''
        import tkinter as tk
        from tkinter import ttk
        import GUI
        real_tk = tk.Tk
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        class TestRoot(real_tk):
            def mainloop(self, *args, **kwargs):
                try:
                    self.update()
                    chooser = next(w for w in self.winfo_children() if isinstance(w, tk.Toplevel))
                    buttons = {w.cget('text'): w for w in descendants(chooser) if isinstance(w, ttk.Button)}
                    assert self.state() == 'withdrawn'
                    buttons['Open offline mode'].invoke()
                    self.update()
                    assert self.state() == 'normal'
                    assert self.winfo_width() >= 620 and self.winfo_height() >= 480
                    back = next(w for w in descendants(self) if isinstance(w, tk.Button)
                                and w.cget('text') == 'Back to mode selection')
                    back.invoke()
                    self.update()
                    assert chooser.state() == 'normal'
                finally:
                    self.destroy()
        class TkProxy:
            Tk = TestRoot
            def __getattr__(self, name):
                return getattr(tk, name)
        GUI.tk = TkProxy()
        GUI.setup_gui()
    ''', isolated_operational_storage)


def test_closed_official_windows_release_tk_callbacks_and_late_auth_worker(isolated_operational_storage):
    run_tk_script("""
        import gc
        import tkinter as tk
        from threading import Event, Thread
        from weakref import ref
        from tkinter import ttk

        import GUI
        import officialUI
        from officialController import OfficialController
        from registryAuth import AuthService
        from registryClient import RegistryClient
        from registryTransport import Response
        from test_registry_auth import CONFIG, tokens

        opened = []
        launched = []
        entered, release = Event(), Event()
        constructor = officialUI.OfficialIssuanceWindow

        class Gate:
            def request(self, method, url, **kwargs):
                assert '/auth/v1/token' in url
                entered.set()
                assert release.wait(5)
                return Response(200, tokens())

        def services():
            transport = Gate()
            auth = AuthService(CONFIG, transport)
            return auth, RegistryClient(CONFIG, auth, transport)

        def launch(job):
            worker = Thread(target=job, daemon=True)
            launched.append(worker)
            worker.start()

        def open_official(parent):
            controller = OfficialController(factory=services, launch=launch)
            window = constructor(parent, controller=controller)
            opened.append((ref(window), ref(controller)))
            window.name.set('Synthetic participant')
            window.participant_email.set('participant@example.test')
            window.codes.set('GDG-2026-1234')
            window.search.set('Synthetic batch')
            return window

        officialUI.OfficialIssuanceWindow = open_official
        officialUI.messagebox.askyesno = lambda *args, **kwargs: True

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        class TestRoot(tk.Tk):
            def mainloop(self, *args, **kwargs):
                try:
                    self.update_idletasks()
                    chooser = next(w for w in self.winfo_children() if isinstance(w, tk.Toplevel))
                    start = next(w for w in descendants(chooser) if isinstance(w, ttk.Button)
                                 and w.cget('text') == 'Open official mode')
                    for active_worker in (False, False, False, True, False):
                        start.invoke()
                        window_ref, controller_ref = opened[-1]
                        window = window_ref()
                        assert window is not None
                        controller = controller_ref()
                        assert not controller.closed and not controller.authenticated
                        if active_worker:
                            window.email.set('issuer@example.test')
                            window.password.set('synthetic')
                            window.login_button.invoke()
                            assert entered.wait(4)
                            assert not window.password.get()
                        window.close()
                        assert controller.closed and not controller.authenticated
                        input_cleared = not any(value.get() for value in (window.name, window.participant_email, window.codes))
                        assert chooser.state() == 'normal'
                        del window
                        gc.collect()
                        assert window_ref() is None, 'Closed Official window retained while chooser is open'
                        assert input_cleared
                        if active_worker:
                            release.set()
                            launched[-1].join(6)
                            assert not launched[-1].is_alive()
                            controller.poll()
                            assert not controller.authenticated and controller._results.empty()
                        del controller
                        gc.collect()
                        assert controller_ref() is None
                finally:
                    release.set()
                    self.destroy()

        tk.Tk = TestRoot
        GUI.setup_gui()
    """, isolated_operational_storage)
