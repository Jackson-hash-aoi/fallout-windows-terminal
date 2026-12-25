"""Console side: raw input, output, and finding the exact mouse position."""

import ctypes
import sys
import threading
import time
from ctypes import wintypes

from sixel import CELL_H, CELL_W

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

KEY_EVENT, MOUSE_EVENT, SIZE_EVENT, FOCUS_EVENT = 1, 2, 4, 16
MOUSE_WHEELED = 4
ENHANCED_KEY, ANY_ALT = 0x100, 0x3
INPUT_MODE = 0x0080 | 0x0010 | 0x0008  # no quick edit, mouse events, resize events
OUTPUT_MODE = 0x0001 | 0x0004 | 0x0008  # processed, escape sequences, no auto return
GA_ROOTOWNER = 3


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class KEY_RECORD(ctypes.Structure):
    _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("virtual_key", wintypes.WORD),
                ("scan_code", wintypes.WORD), ("char", wintypes.WCHAR), ("state", wintypes.DWORD)]


class MOUSE_RECORD(ctypes.Structure):
    _fields_ = [("position", COORD), ("buttons", wintypes.DWORD), ("state", wintypes.DWORD), ("flags", wintypes.DWORD)]


class FOCUS_RECORD(ctypes.Structure):
    _fields_ = [("focused", wintypes.BOOL)]


class EVENT(ctypes.Union):
    _fields_ = [("key", KEY_RECORD), ("mouse", MOUSE_RECORD), ("focus", FOCUS_RECORD)]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [("type", wintypes.WORD), ("event", EVENT)]


class SCREEN_INFO(ctypes.Structure):
    _fields_ = [("size", COORD), ("cursor", COORD), ("attributes", wintypes.WORD),
                ("window", wintypes.SMALL_RECT), ("maximum", COORD)]


kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.ReadConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(INPUT_RECORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetNumberOfConsoleInputEvents.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(SCREEN_INFO)]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.GetConsoleWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]


class Console:
    def __init__(self):
        self.stdin = kernel32.GetStdHandle(-10)
        self.stdout = kernel32.GetStdHandle(-11)
        self._input_mode, self._output_mode = wintypes.DWORD(), wintypes.DWORD()
        if not kernel32.GetConsoleMode(self.stdin, ctypes.byref(self._input_mode)) or \
                not kernel32.GetConsoleMode(self.stdout, ctypes.byref(self._output_mode)):
            raise RuntimeError("this has to run in a terminal, without redirecting its input or output")
        self._records = (INPUT_RECORD * 128)()

    def __enter__(self):
        kernel32.SetConsoleMode(self.stdin, INPUT_MODE)
        kernel32.SetConsoleMode(self.stdout, OUTPUT_MODE)
        return self

    def __exit__(self, *_):
        self.write(b"\x1b[?2026l\x1b[?1049l\x1b[?25h")
        kernel32.SetConsoleMode(self.stdout, self._output_mode.value)
        kernel32.FlushConsoleInputBuffer(wintypes.HANDLE(self.stdin))
        kernel32.SetConsoleMode(self.stdin, self._input_mode.value)

    def write(self, data):
        written = wintypes.DWORD()
        while data:
            if not kernel32.WriteFile(self.stdout, data, len(data), ctypes.byref(written), None):
                raise ctypes.WinError(ctypes.get_last_error())
            data = data[written.value:]

    def size(self):
        info = SCREEN_INFO()
        kernel32.GetConsoleScreenBufferInfo(self.stdout, ctypes.byref(info))
        window = info.window
        return window.Right - window.Left + 1, window.Bottom - window.Top + 1

    def read(self, timeout_ms):
        """Return the pending input events, waiting for one if there are none."""
        if kernel32.WaitForSingleObject(self.stdin, timeout_ms) != 0:
            return []
        count = wintypes.DWORD()
        if not kernel32.ReadConsoleInputW(self.stdin, self._records, len(self._records), ctypes.byref(count)):
            return []
        return [INPUT_RECORD.from_buffer_copy(self._records[i]) for i in range(count.value)]

    def supports_sixel(self, timeout=1.0):
        """Ask the terminal for its features; number 4 is sixel graphics."""
        self.write(b"\x1b[c")
        answer, deadline = "", time.monotonic() + timeout
        while time.monotonic() < deadline and not answer.endswith("c"):
            for record in self.read(50):
                if record.type == KEY_EVENT and record.event.key.down and record.event.key.char != "\0":
                    answer += record.event.key.char
        return "4" in answer[answer.find("?") + 1:].rstrip("c").split(";")[1:]


class TextArea:
    """Where the terminal's text area is on the screen, to the pixel.

    The terminal reports the mouse by whole cells only, which is too coarse for
    these games. Its accessibility interface does give the exact place of the
    text, which allows reading the pointer position directly.
    """

    def __init__(self, console):
        self._console = console
        self.hwnd = user32.GetAncestor(kernel32.GetConsoleWindow(), GA_ROOTOWNER)
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(self.hwnd, name, 64)
        self.is_terminal = name.value == "CASCADIA_HOSTING_WINDOW_CLASS"
        self.place = None  # left, top, cell width, cell height; relative to the window
        self.pane_focused = True  # false while another tab or a dialog is in use
        self._wanted = threading.Event()
        self._wanted.set()
        if self.is_terminal:
            threading.Thread(target=self._run, daemon=True).start()

    @property
    def focused(self):
        return self.pane_focused and user32.GetForegroundWindow() == self.hwnd

    def refresh(self):
        self._wanted.set()

    def pointer(self):
        """Return the pointer position in sixel pixels, or None if unknown."""
        place = self.place
        point, origin = wintypes.POINT(), wintypes.POINT()
        if place is None or not user32.GetCursorPos(ctypes.byref(point)):
            return None
        user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        left, top, width, height = place
        return ((point.x - origin.x - left + 0.5) * CELL_W / width,
                (point.y - origin.y - top + 0.5) * CELL_H / height)

    def on_screen(self):
        """Return left, top, width and height on the screen, or None if unknown."""
        place, origin = self.place, wintypes.POINT()
        if place is None:
            return None
        user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        cols, rows = self._console.size()
        left, top, width, height = place
        return round(origin.x + left), round(origin.y + top), round(cols * width), round(rows * height)

    def _window_size(self):
        rect = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        return rect.right, rect.bottom

    def _run(self):
        sys.coinit_flags = 0  # comtypes initializes COM for this thread on import
        import comtypes
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as uia
        automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)

        last = None
        while True:
            self._wanted.wait(0.5)
            state = self._window_size(), self._console.size()
            if state == last and not self._wanted.is_set():
                continue
            self._wanted.clear()
            try:
                place = self._query(automation, uia)
            except comtypes.COMError:
                place = None
            if place is None:
                time.sleep(0.2)  # the window may still be opening
                self._wanted.set()
                continue
            self.place = place
            last = state

    def _query(self, automation, uia):
        root = automation.ElementFromHandle(self.hwnd)
        condition = automation.CreatePropertyCondition(uia.UIA_ClassNamePropertyId, "TermControl")
        controls = root.FindAll(uia.TreeScope_Descendants, condition)
        controls = [controls.GetElement(i) for i in range(controls.Length)]
        controls = [c for c in controls if not c.CurrentIsOffscreen]
        controls.sort(key=lambda c: not c.CurrentHasKeyboardFocus)
        cols, rows = self._console.size()
        for control in controls:
            pattern = control.GetCurrentPattern(uia.UIA_TextPatternId)
            if not pattern:
                continue
            ranges = pattern.QueryInterface(uia.IUIAutomationTextPattern).GetVisibleRanges()
            lines = [ranges.GetElement(i).GetBoundingRectangles() for i in range(ranges.Length)]
            lines = [line[i:i + 4] for line in lines for i in range(0, len(line), 4)]
            if len(lines) < rows:
                continue
            left, top = lines[0][0], lines[0][1]
            width = max(line[2] for line in lines) / cols
            height = (lines[-1][1] + lines[-1][3] - top) / len(lines)
            origin = wintypes.POINT()
            user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
            return left - origin.x, top - origin.y, width, height
        return None
