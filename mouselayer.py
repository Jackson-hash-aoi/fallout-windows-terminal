"""An invisible window over the picture, which hides the Windows arrow.

The games draw their own cursor, and Windows Terminal has no way to hide the
arrow. Windows asks the window under the pointer which arrow to show, so this one
answers "none". It also gets the clicks then, and hands them on. It never takes
the keyboard focus, and is only there while the terminal is in front.
"""

import ctypes
import threading
from collections import deque
from ctypes import wintypes

LRESULT = LPARAM = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
WINDOW_PROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

WM_DESTROY, WM_CLOSE, WM_SETCURSOR, WM_MOUSEACTIVATE, WM_TIMER = 0x02, 0x10, 0x20, 0x21, 0x113
WM_MOUSEWHEEL = 0x20A
BUTTONS = {0x201: (0, True), 0x202: (0, False), 0x204: (1, True), 0x205: (1, False)}
MA_NOACTIVATE = 3
WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x8, 0x80, 0x80000, 0x8000000
LWA_ALPHA = 2
SW_HIDE = 0
SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x10, 0x40
HWND_TOPMOST = -1
BLACK_BRUSH = 4
CHECK_MS = 30

# Loaded separately, so that these declarations do not affect other modules.
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")
kernel32 = ctypes.WinDLL("kernel32")


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WINDOW_PROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
gdi32.GetStockObject.restype = wintypes.HANDLE
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + \
    [ctypes.c_int] * 4 + [wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetTimer.argtypes = [wintypes.HWND, WPARAM, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = WPARAM
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetCapture.argtypes = [wintypes.HWND]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.DestroyWindow.argtypes = [wintypes.HWND]


class MouseLayer:
    def __init__(self, area):
        self.events = deque()  # ("button", index, down) or ("wheel", amount)
        self.hwnd = None
        self._area = area
        self._shown_at = None
        self._pressed = set()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(2)

    def close(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        self._thread.join(1)

    def _run(self):
        instance = kernel32.GetModuleHandleW(None)
        self._procedure = WINDOW_PROC(self._handle)  # has to stay referenced
        window_class = WNDCLASS(lpfnWndProc=self._procedure, hInstance=instance, lpszClassName="FalloutMouseLayer",
                                hbrBackground=gdi32.GetStockObject(BLACK_BRUSH))
        user32.RegisterClassW(ctypes.byref(window_class))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
                                           "FalloutMouseLayer", None, WS_POPUP, 0, 0, 0, 0, None, None, instance, None)
        if self.hwnd:
            # At 0 the mouse would go through it. At 1 of 255 nobody can see it.
            user32.SetLayeredWindowAttributes(self.hwnd, 0, 1, LWA_ALPHA)
            user32.SetTimer(self.hwnd, 1, CHECK_MS, None)
        self._ready.set()
        message = wintypes.MSG()
        while self.hwnd and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(message))

    def _handle(self, hwnd, message, wparam, lparam):
        if message == WM_SETCURSOR:
            user32.SetCursor(None)
            return 1
        if message == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if message in BUTTONS:
            index, down = BUTTONS[message]
            self.events.append(("button", index, down))
            if down:
                self._pressed.add(index)
                user32.SetCapture(hwnd)  # to also see a release elsewhere
            else:
                self._pressed.discard(index)
                if not self._pressed:
                    user32.ReleaseCapture()
            return 0
        if message == WM_MOUSEWHEEL:
            self.events.append(("wheel", ctypes.c_short(wparam >> 16 & 0xFFFF).value))
            return 0
        if message == WM_TIMER:
            self._place()
            return 0
        if message == WM_DESTROY:
            self.hwnd = None
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _place(self):
        """Cover the terminal's text area, but only while it is in use."""
        wanted = self._area.on_screen() if self._area.focused else None
        if wanted == self._shown_at:
            return
        self._shown_at = wanted
        if wanted is None:
            user32.ShowWindow(self.hwnd, SW_HIDE)
        else:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, *wanted, SWP_NOACTIVATE | SWP_SHOWWINDOW)
