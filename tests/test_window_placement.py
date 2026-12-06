from ctypes import Structure, c_uint, sizeof
from ctypes.wintypes import RECT
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import applicationShell
from applicationShell import WindowsPlacement, window_placement


def test_placement_centers_on_negative_coordinate_monitor():
    assert window_placement((-1920, 0, 0, 1040), (16, 40), (-1500, 20), (1000, 720), True) == (1000, 720, -1468, 140)


def test_placement_fits_small_work_area_and_clamps_disconnected_position():
    assert window_placement((0, 0, 800, 600), (16, 40), (-2000, 900), (1000, 720), False) == (784, 560, 0, 0)


@pytest.mark.parametrize('work, monitor_success, expected', [
    ((-1920, -100, 0, 940), True, (5, (-1920, -100, 0, 940), 144)),
    ((0, 0, 800, 600), False, None),
    ((900, 0, 800, 600), True, None),
    ((0, 50, 800, 50), True, None),
])
def test_native_monitor_snapshot_checks_result_and_work_area(work, monitor_success, expected):
    class Info(Structure):
        _fields_ = [('size', c_uint), ('work', RECT)]

    def monitor_info(handle, pointer):
        assert handle == 7 and pointer._obj.size == sizeof(Info)
        pointer._obj.work = RECT(*work)
        return monitor_success

    native = object.__new__(WindowsPlacement)
    native.info, native.sizeof = Info, sizeof
    native.ancestor, native.monitor = Mock(return_value=5), Mock(return_value=7)
    native.monitor_info, native.window_dpi = monitor_info, Mock(return_value=144)
    assert native.snapshot(SimpleNamespace(winfo_id=lambda: 3)) == expected


@pytest.mark.parametrize('native_failure', ['snapshot', 'bounds', 'move'])
def test_failed_native_placement_uses_safe_tk_fallback(monkeypatch, native_failure):
    class Window:
        def __init__(self):
            self.geometry = Mock()
            self.minsize = Mock()

        def __getattr__(self, name):
            return lambda *args: {'winfo_screenwidth': 800, 'winfo_screenheight': 600,
                                  'winfo_x': -400, 'winfo_y': 50,
                                  'winfo_width': 380, 'winfo_height': 360,
                                  'winfo_fpixels': 96}.get(name)

    window = Window()
    native = Mock()
    native.snapshot.return_value = None if native_failure == 'snapshot' else (5, (-1200, 0, 0, 900), 144)
    native.bounds.return_value = None if native_failure == 'bounds' else (-600, 50, -204, 450)
    native.move.return_value = False
    monkeypatch.setattr(applicationShell.tk, 'Misc', Window)
    monkeypatch.setattr(applicationShell.sys, 'platform', 'win32')
    monkeypatch.setattr(applicationShell, 'WindowsPlacement', lambda: native)
    applicationShell.resize_on_monitor(window, 500, 400, (380, 360), center=False, scale_to_dpi=True)
    assert window.geometry.call_args.args == ('500x400+0+50',)
    assert window.minsize.call_args.args == (380, 360)
