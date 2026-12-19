"""Windows platform (ctypes). Not testable on the Linux dev machine: see docs/manual-test.md."""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes
from typing import Any, Callable, Hashable

from .base import BasePlatform, Clipboard, HotkeyListener, autostart_command

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_APPWINDOW = 0x00040000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20

VK_LBUTTON, VK_RBUTTON, VK_MBUTTON = 0x01, 0x02, 0x04
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "dictation-polish"


def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    return user32


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


MONITOR_DEFAULTTONULL = 0


def _gdi32():
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    return gdi32


class PynputKeys:
    """Ctrl+<key> through pynput."""

    def __init__(self, key_delay: float):
        from pynput.keyboard import Controller, Key

        self._kb = Controller()
        self._ctrl = Key.ctrl
        self._delay = key_delay
        self._lock = threading.Lock()

    def combo(self, char: str) -> None:
        with self._lock:
            with self._kb.pressed(self._ctrl):
                time.sleep(self._delay)
                self._kb.press(char)
                self._kb.release(char)
                time.sleep(self._delay)
            time.sleep(self._delay)


class WindowsPlatform(BasePlatform):
    def __init__(self, clipboard: Clipboard, key_delay: float):
        super().__init__(clipboard, PynputKeys(key_delay))
        self._u = _user32()

    def foreground_window(self) -> Hashable:
        return self._u.GetForegroundWindow()

    def _held(self) -> set[str]:
        return {name for name, vk in (("shift", VK_SHIFT), ("ctrl", VK_CONTROL), ("alt", VK_MENU),
                                      ("cmd", VK_LWIN), ("cmd", VK_RWIN))
                if self._u.GetAsyncKeyState(vk) & 0x8000}

    def modifiers_down(self) -> bool:
        return bool(self._held())

    def make_hotkey(self, spec: str, callback: Callable[[], None]) -> HotkeyListener:
        return HotkeyListener(spec, callback, self._held)

    def mouse_down(self) -> bool:  # type: ignore[override]
        # 0x8000: down now; 0x0001: pressed since the last call, so a quick click isn't missed.
        # A list, not a generator: every button must be read to reset its 0x0001 bit.
        return any([self._u.GetAsyncKeyState(vk) & 0x8001
                    for vk in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON)])

    def is_foreground(self, tk_window: Any) -> bool:
        hwnd = self._u.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
        return self.foreground_window() == hwnd

    def make_focus_free(self, window: Any) -> None:
        """Clicking the button must not activate it (the text box keeps focus)."""
        window.update_idletasks()
        hwnd = self._u.GetParent(window.winfo_id()) or window.winfo_id()
        style = self._u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW
        self._u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
        self._u.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                             SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)

    def monitor_area(self, x: int, y: int) -> tuple[int, int, int, int] | None:
        """The work area (without the taskbar) of the monitor under a point."""
        hmon = self._u.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONULL)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not hmon or not self._u.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        r = info.rcWork
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def round_corners(self, window: Any, radius: int) -> None:
        """Clip the window to a rounded rectangle (the system then owns the region)."""
        window.update_idletasks()
        hwnd = self._u.GetParent(window.winfo_id()) or window.winfo_id()
        w, h = window.winfo_width(), window.winfo_height()
        rgn = _gdi32().CreateRoundRectRgn(0, 0, w + 1, h + 1, 2 * radius, 2 * radius)
        if rgn:
            self._u.SetWindowRgn(hwnd, rgn, True)


# Autostart uses the per-user Run key: the same effect as a Startup-folder
# shortcut, without COM to write a .lnk.
def autostart(enable: bool) -> str:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enable:
            cmd = subprocess.list2cmdline(autostart_command())
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, cmd)
            return f"HKCU\\{RUN_KEY}\\{RUN_VALUE} = {cmd}"
        try:
            winreg.DeleteValue(key, RUN_VALUE)
        except FileNotFoundError:
            pass
        return f"removed HKCU\\{RUN_KEY}\\{RUN_VALUE}"


def autostart_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except FileNotFoundError:
        return False


def open_path(path: str) -> None:
    os.startfile(path)  # type: ignore[attr-defined]
