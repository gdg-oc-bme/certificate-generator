"""Production mode selection; application actions are supplied by the caller."""
import tkinter as tk
from tkinter import ttk
from pathlib import Path
import sys


class WheelDelta:
    """Accumulate the sub-notch deltas reported by Windows precision input."""
    def __init__(self):
        self.pending = 0

    def units(self, delta):
        self.pending += delta
        notches, remainder = divmod(abs(self.pending), 120)
        direction = -1 if self.pending < 0 else 1
        self.pending = direction * remainder
        return -direction * notches


def viewport_target(widget, canvas, content):
    # Tcl-created popdown children can surface as names rather than Tk widgets.
    return (isinstance(widget, tk.Misc)
            and not isinstance(widget, (tk.Text, ttk.Combobox, ttk.Treeview, tk.Scrollbar, ttk.Scrollbar))
            and (widget is canvas or widget is content or str(widget).startswith(str(content) + '.')))


def window_placement(work, frame, position, size, center):
    """Fit the requested client size and place the whole window in the work area."""
    left, top, right, bottom = work
    frame_width, frame_height = frame
    width = min(size[0], max(1, right - left - frame_width))
    height = min(size[1], max(1, bottom - top - frame_height))
    max_x = max(left, right - width - frame_width)
    max_y = max(top, bottom - height - frame_height)
    if center:
        return width, height, (left + max_x) // 2, (top + max_y) // 2
    return width, height, min(max(position[0], left), max_x), min(max(position[1], top), max_y)


class WindowsPlacement:
    def __init__(self):
        from ctypes import WinDLL, Structure, sizeof
        from ctypes.wintypes import BOOL, DWORD, HMONITOR, HWND, RECT, UINT

        class MonitorInfo(Structure):
            _fields_ = [("size", DWORD), ("monitor", RECT), ("work", RECT), ("flags", DWORD)]

        self.info = MonitorInfo
        self.rect = RECT
        self.sizeof = sizeof
        user32 = WinDLL("user32")

        def api(name, result, *args):
            function = getattr(user32, name)
            function.restype = result
            function.argtypes = args
            return function

        from ctypes import POINTER, c_int
        self.ancestor = api("GetAncestor", HWND, HWND, UINT)
        self.monitor = api("MonitorFromWindow", HMONITOR, HWND, DWORD)
        self.monitor_info = api("GetMonitorInfoW", BOOL, HMONITOR, POINTER(MonitorInfo))
        self.window_rect = api("GetWindowRect", BOOL, HWND, POINTER(RECT))
        self.set_position = api("SetWindowPos", BOOL, HWND, HWND, c_int, c_int, c_int, c_int, UINT)
        self.window_dpi = getattr(user32, "GetDpiForWindow", None)
        if self.window_dpi is not None:
            self.window_dpi.argtypes = (HWND,)
            self.window_dpi.restype = UINT

    def snapshot(self, window):
        from ctypes import byref
        # Tk's winfo_id is the client HWND; window placement uses the outer HWND.
        handle = self.ancestor(window.winfo_id(), 2)  # GA_ROOT
        if not handle:
            return None
        info = self.info()
        info.size = self.sizeof(info)
        nearest = self.monitor(handle, 2)  # MONITOR_DEFAULTTONEAREST
        if not nearest or not self.monitor_info(nearest, byref(info)):
            return None
        work = info.work
        if work.right <= work.left or work.bottom <= work.top:
            return None
        dpi = self.window_dpi(handle) if self.window_dpi is not None else 0
        return handle, (work.left, work.top, work.right, work.bottom), dpi

    def bounds(self, handle):
        from ctypes import byref
        rect = self.rect()
        if (not self.window_rect(handle, byref(rect))
                or rect.right <= rect.left or rect.bottom <= rect.top):
            return None
        return rect.left, rect.top, rect.right, rect.bottom

    def move(self, handle, x, y):
        # Native coordinates avoid Tk's negative-offset geometry syntax.
        flags = 0x0001 | 0x0004 | 0x0010  # NOSIZE | NOZORDER | NOACTIVATE
        return bool(self.set_position(handle, None, x, y, 0, 0, flags))



def resize_on_monitor(window, width, height, minimum, *, source=None, center=True, scale_to_dpi=False):
    """Fit a window to the work area containing its source window."""
    if not isinstance(window, tk.Misc):
        return
    source = source or window
    source.update_idletasks()
    window.update_idletasks()
    try:
        native = WindowsPlacement() if sys.platform == 'win32' else None
    except OSError:
        native = None
    snapshot = native.snapshot(source) if native else None
    if window.state() == 'zoomed':
        window.state('normal')
        window.update_idletasks()
    if snapshot:
        handle, work, dpi = snapshot
        rect = native.bounds(handle)
        target = native.snapshot(window)
        target_rect = native.bounds(target[0]) if target else None
        if rect and target_rect:
            frame = (max(0, target_rect[2] - target_rect[0] - window.winfo_width()),
                     max(0, target_rect[3] - target_rect[1] - window.winfo_height()))
            native_size = (width, height)
            if scale_to_dpi:
                scale = (dpi or source.winfo_fpixels('1i')) / 96
                native_size = round(width * scale), round(height * scale)
            w, h, x, y = window_placement(work, frame, rect[:2], native_size, center)
            window.minsize(min(minimum[0], w), min(minimum[1], h))
            window.geometry(f'{w}x{h}')
            window.update_idletasks()
            if native.move(target[0], x, y):
                return
    work = (0, 0, window.winfo_screenwidth(), window.winfo_screenheight())
    width, height, x, y = window_placement(work, (24, 72), (source.winfo_x(), source.winfo_y()), (width, height), center)
    window.minsize(min(minimum[0], width), min(minimum[1], height))
    window.geometry(f'{width}x{height}+{x}+{y}')


class OfflineViewport:
    def __init__(self, root, *, tk_module=tk, ttk_module=ttk, background='#F8F9FA'):
        self.root = root
        self._deltas = WheelDelta()
        self.canvas = tk_module.Canvas(root, bg=background, highlightthickness=0, takefocus=True)
        scrollbar = ttk_module.Scrollbar(root, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        scrollbar.grid(row=0, column=1, sticky='ns')
        root.rowconfigure(0, weight=1)
        root.columnconfigure(0, weight=1)
        self.form = tk_module.Frame(self.canvas, bg=background)
        item = self.canvas.create_window((0, 0), window=self.form, anchor='nw')
        self.canvas.bind('<Configure>', lambda event: self.canvas.itemconfigure(item, width=event.width))
        self.form.bind('<Configure>', lambda event: self.canvas.configure(scrollregion=self.canvas.bbox(item)))
        root.bind('<MouseWheel>', self._wheel, add='+')
        root.bind('<Prior>', lambda event: self._page(event, -1), add='+')
        root.bind('<Next>', lambda event: self._page(event, 1), add='+')

    def _wheel(self, event):
        if viewport_target(event.widget, self.canvas, self.form):
            units = self._deltas.units(event.delta)
            if units:
                self.canvas.yview_scroll(units, 'units')
            return 'break'

    def _page(self, event, direction):
        if viewport_target(event.widget, self.canvas, self.form):
            self.canvas.yview_scroll(direction, 'pages')
            return 'break'


class ModeChooser:
    def __init__(self, parent, open_offline, open_official, close, *, tk_module=tk, ttk_module=ttk):
        tk = tk_module
        self.window = tk.Toplevel(parent)
        from officialPresentation import configure_styles
        configure_styles(self.window, ttk_module)
        self.window.title('GDGoC BME Certificate Generator')
        self.window.geometry('1000x720')
        self.window.minsize(700, 500)
        self.window.configure(bg='#F6F8FC')
        self.window.protocol('WM_DELETE_WINDOW', close)
        canvas = tk.Canvas(self.window, bg='#F6F8FC', highlightthickness=0, takefocus=True)
        vertical = tk.Scrollbar(self.window, orient='vertical', command=canvas.yview)
        horizontal = tk.Scrollbar(self.window, orient='horizontal', command=canvas.xview)
        def update_bar(bar, first, last):
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                bar.grid_remove()
            else:
                bar.grid()
        canvas.configure(yscrollcommand=lambda a, b: update_bar(vertical, a, b),
                         xscrollcommand=lambda a, b: update_bar(horizontal, a, b))
        canvas.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self.window.rowconfigure(0, weight=1)
        self.window.columnconfigure(0, weight=1)
        center = tk.Frame(canvas, bg='#F6F8FC')
        item = canvas.create_window((0, 0), window=center, anchor='center')
        def layout(event=None):
            width = max(canvas.winfo_width(), center.winfo_reqwidth())
            height = max(canvas.winfo_height(), center.winfo_reqheight())
            canvas.coords(item, width // 2, height // 2)
            canvas.configure(scrollregion=(0, 0, width, height))
        canvas.bind('<Configure>', layout)
        center.bind('<Configure>', layout)
        deltas = WheelDelta()
        def wheel(event):
            if viewport_target(event.widget, canvas, center):
                units = deltas.units(event.delta)
                if units:
                    canvas.yview_scroll(units, 'units')
                return 'break'
        self.window.bind('<MouseWheel>', wheel)
        self.window.bind('<Prior>', lambda event: canvas.yview_scroll(-1, 'pages'))
        self.window.bind('<Next>', lambda event: canvas.yview_scroll(1, 'pages'))
        try:
            self.logo = tk.PhotoImage(master=self.window, file=str(Path(__file__).with_name('logo.png'))).subsample(2, 2)
        except tk.TclError:
            self.logo = None
        if self.logo:
            tk.Label(center, image=self.logo, bg='#F6F8FC').pack(pady=(0, 10))
        tk.Label(center, text='GDGoC BME', bg='#F6F8FC', fg='#5F6368', font=('Segoe UI', 10)).pack(pady=(0, 6))
        ttk_module.Label(center, text='Certificate Generator', style='OfficialTitle.TLabel').pack()
        tk.Label(center, text='Choose how you want to work.', bg='#F6F8FC', fg='#5F6368', font=('Segoe UI', 11)).pack(pady=(8, 24))
        cards = tk.Frame(center, bg='#F6F8FC')
        cards.pack()
        def card(column, title, description, color, command):
            frame = tk.Frame(cards, bg='white', padx=28, pady=28, highlightthickness=0, highlightbackground='#DADCE0')
            frame.grid(row=0, column=column, sticky='nsew', padx=8)
            cards.columnconfigure(column, weight=1, uniform='mode')
            tk.Frame(frame, bg=color, height=4).pack(fill='x', pady=(0, 16))
            ttk_module.Label(frame, text=title, style='CardTitle.TLabel').pack(anchor='w')
            tk.Label(frame, text=description, bg='white', fg='#5F6368', font=('Segoe UI', 11),
                     wraplength=310, justify='left').pack(anchor='w', fill='both', expand=True, pady=(8, 19))
            button = ttk_module.Button(frame, text='Open ' + title.lower(), command=command,
                                       style='Primary.TButton' if column else 'Secondary.TButton')
            button.pack(anchor='w')
            return button
        self.offline_button = card(0, 'Offline mode', 'Create local drafts and previews without signing in.\n\nSingle certificates  |  CSV batches\nLegacy email and Drive tools', '#188038', open_offline)
        self.official_button = card(1, 'Official mode', 'Sign in to prepare registry-confirmed certificates.\n\nIssuance and regeneration\nHistory  |  Distribution  |  Recovery', '#1A73E8', open_official)
        tk.Label(center, text='GDGoC BME Tech Team', bg='#F6F8FC', fg='#5F6368', font=('Segoe UI', 10)).pack(pady=(22, 0))
