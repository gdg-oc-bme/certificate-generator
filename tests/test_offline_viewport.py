import tkinter as tk

from applicationShell import OfflineViewport


def test_offline_viewport_resizes_without_replacing_field_values():
    root = tk.Tk()
    try:
        root.geometry('760x500')
        viewport = OfflineViewport(root)
        entry = tk.Entry(viewport.form)
        entry.pack(fill='x')
        entry.insert(0, 'retained value')
        tk.Frame(viewport.form, height=900).pack(fill='x')
        root.update()
        initial_width = entry.winfo_width()
        root.geometry('620x400')
        root.update()
        assert entry.get() == 'retained value'
        assert entry.winfo_width() < initial_width
        assert viewport.canvas.yview()[1] < 1
        viewport.canvas.yview_moveto(1)
        assert viewport.canvas.yview()[0] > 0
    finally:
        root.destroy()


def test_native_combobox_does_not_scroll_viewport_and_small_deltas_accumulate(isolated_operational_storage):
    # Keep this native popdown probe in its own Tcl interpreter and process.
    from test_mode_chooser import run_tk_script

    run_tk_script("""
        import tkinter as tk
        from tkinter import ttk
        from types import SimpleNamespace
        from applicationShell import OfflineViewport

        root = tk.Tk()
        try:
            root.geometry('620x400')
            viewport = OfflineViewport(root)
            choices = ttk.Combobox(viewport.form, values=tuple(map(str, range(40))), state='readonly')
            choices.pack()
            tk.Frame(viewport.form, height=900).pack(fill='x')
            root.update()
            root.tk.call('ttk::combobox::Post', str(choices))
            popup = root.tk.call('ttk::combobox::PopdownWindow', str(choices))
            listbox = f'{popup}.f.l'
            assert root.tk.call('winfo', 'exists', listbox)
            initial = viewport.canvas.yview()
            assert initial[1] < 1
            viewport._wheel(SimpleNamespace(widget=listbox, delta=-120))
            root.tk.call('event', 'generate', listbox, '<MouseWheel>', '-delta', -120)
            viewport._wheel(SimpleNamespace(widget=choices, delta=-120))
            assert viewport.canvas.yview() == initial
            root.tk.call('ttk::combobox::Unpost', str(choices))

            other = tk.Toplevel(root)
            editor = tk.Text(other, height=3)
            editor.pack()
            root.update()
            viewport._wheel(SimpleNamespace(widget=editor, delta=-120))
            assert viewport.canvas.yview() == initial
            for _ in range(8):
                viewport._wheel(SimpleNamespace(widget=viewport.form, delta=-15))
            assert viewport.canvas.yview()[0] > initial[0]
            viewport.canvas.yview_moveto(0)
            assert viewport._page(SimpleNamespace(widget=viewport.canvas), 1) == 'break'
            assert viewport.canvas.yview()[0] > initial[0]
        finally:
            root.destroy()
    """, isolated_operational_storage)
