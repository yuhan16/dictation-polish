"""Windows prototype: can a Tk button be clicked without taking focus from the text box?

Standard library only. Run:  python scripts\\proto_focus_free_windows.py [--subclass]

1. Open Notepad (or a ChatGPT / Codex text box) and click into it.
2. Click the floating "Click me" button.
3. The button shows which window was in front after the click. If it names
   Notepad (not "python" / "tk"), and you can keep typing into Notepad
   without clicking it again, the focus-free button works.

Variant A (default): WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW on the Tk window.
Variant B (--subclass): additionally answer WM_MOUSEACTIVATE with
MA_NOACTIVATE, in case Tk activates the window itself. Report which variant works.
"""

import ctypes
import sys
import tkinter as tk
from ctypes import wintypes

if sys.platform != "win32":
    sys.exit("Windows only")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.CallWindowProcW.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.CallWindowProcW.restype = ctypes.c_ssize_t
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]

GWL_EXSTYLE, GWLP_WNDPROC = -20, -4
WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x08000000, 0x80, 0x8, 0x40000
WM_MOUSEACTIVATE, MA_NOACTIVATE = 0x0021, 3
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


def title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value or f"(untitled {hwnd})"


root = tk.Tk()
root.withdraw()
btn = tk.Toplevel(root)
btn.overrideredirect(True)
btn.attributes("-topmost", True)
label = tk.Label(btn, text="Click me", bg="#2b2d31", fg="white", padx=12, pady=6, font=("Segoe UI", 11, "bold"))
label.pack()
btn.geometry(f"+{btn.winfo_screenwidth() - 260}+{btn.winfo_screenheight() - 160}")
btn.update_idletasks()

hwnd = user32.GetParent(btn.winfo_id()) or btn.winfo_id()
style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
style = (style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) & ~WS_EX_APPWINDOW
user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x1 | 0x2 | 0x4 | 0x10 | 0x20)

keep_alive = []
if "--subclass" in sys.argv:
    for target in {hwnd, btn.winfo_id()}:
        old = user32.GetWindowLongPtrW(target, GWLP_WNDPROC)

        def proc(h, msg, wp, lp, old=old):
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            return user32.CallWindowProcW(old, h, msg, wp, lp)

        cb = WNDPROC(proc)
        keep_alive.append(cb)
        user32.SetWindowLongPtrW(target, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p).value)
    print("variant B: WM_MOUSEACTIVATE -> MA_NOACTIVATE")
else:
    print("variant A: extended styles only")


def on_click(event):
    fg = user32.GetForegroundWindow()
    ours = fg in (hwnd, btn.winfo_id())
    label.configure(text=("FAIL: button took focus" if ours else f"OK: {title(fg)[:40]}"),
                    bg="#b3412f" if ours else "#2f8f4e")
    print("foreground after click:", title(fg), "(ours!)" if ours else "")


label.bind("<ButtonRelease-1>", on_click)
label.bind("<Button-3>", lambda e: root.destroy())
print("Right-click the button to quit.")
root.mainloop()
