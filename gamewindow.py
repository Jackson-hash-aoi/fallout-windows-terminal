"""Runs a game in an invisible window, reads its picture and sends it input.

The window never takes focus, so the terminal keeps it. The game therefore never
sees a focus loss, which is what would make it pause.
"""

import ctypes
import os
import subprocess
import time
from ctypes import wintypes

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MOUSEWHEEL = 0x204, 0x205, 0x20A
MK_LBUTTON, MK_RBUTTON = 1, 2
VK_SHIFT = 0x10
SHIFT_KEYS = {42: 0xA0, 54: 0xA1}  # scan code -> virtual key, left and right
GWL_EXSTYLE, LWA_ALPHA = -20, 2
WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x20, 0x80, 0x40000
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80000, 0x8000000
SWP_FLAGS = 0x0001 | 0x0010 | 0x0020  # no size, no activation, apply new style
HWND_BOTTOM = 1
SRCCOPY = 0xCC0020

LPARAM = ctypes.c_ssize_t
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, LPARAM)
user32.EnumWindows.argtypes = [ENUM_PROC, LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, LPARAM]
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.BitBlt.argtypes = [wintypes.HDC] + [ctypes.c_int] * 4 + [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel32.K32EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class GameError(Exception):
    pass


def _kill_with_parent(process):
    """Make Windows end the game when this process ends, however that happens."""
    job = kernel32.CreateJobObjectW(None, None)
    info = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, 9, info, ctypes.sizeof(info)) or \
            not kernel32.AssignProcessToJobObject(job, int(process._handle)):
        process.kill()
        raise ctypes.WinError(ctypes.get_last_error())
    return job  # closed by Windows when we exit


class GameWindow:
    def __init__(self, exe, cursor=None, timeout=15):
        """`cursor` has the places of the cursor's position in the game's memory."""
        environment = dict(
            os.environ,
            SDL_WINDOW_NO_ACTIVATION_WHEN_SHOWN="1",
            # Draw through GDI, which can be read back while off-screen.
            SDL_RENDER_DRIVER="software",
            SDL_FRAMEBUFFER_ACCELERATION="0",
            # Take relative motion from window messages, not from the device.
            SDL_MOUSE_RELATIVE_MODE_WARP="1",
            SDL_MOUSE_AUTO_CAPTURE="0",
            __COMPAT_LAYER="HighDpiAware",
        )
        folder = os.path.dirname(exe)
        try:
            self.process = subprocess.Popen([exe], cwd=folder, env=environment, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            if error.winerror == 4551:
                raise GameError(f"Smart App Control blocked {os.path.basename(exe)}") from error
            raise
        self._job = _kill_with_parent(self.process)
        self.hwnd = self._find_window(timeout)
        self._hide()

        rect = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        self.width, self.height = rect.right, rect.bottom
        self.buttons = 0
        self._shift = set()
        self._cursor = cursor
        self._create_bitmap()

    def _find_window(self, timeout):
        found = []

        @ENUM_PROC
        def check(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == self.process.pid:
                name = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, name, 64)
                if name.value == "SDL_app" and user32.IsWindowVisible(hwnd):
                    found.append(hwnd)
            return True

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            user32.EnumWindows(check, 0)
            if found:
                return found[0]
            if self.process.poll() is not None:
                raise GameError("the game closed right after starting (is another Fallout already running?)")
            time.sleep(0.005)
        self.close()
        raise GameError("the game did not open its window in time")

    def _hide(self):
        """Make the window invisible, and let the mouse pass through it.

        It has to stay on the screen, because Windows does not draw the parts of
        a window that are outside of it, and then there is nothing to capture.
        """
        style = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE) & ~WS_EX_APPWINDOW
        style |= WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style)
        if not user32.SetLayeredWindowAttributes(self.hwnd, 0, 0, LWA_ALPHA):
            raise ctypes.WinError(ctypes.get_last_error())
        # The frame may stick out of the screen, but not the picture.
        origin, rect = wintypes.POINT(), wintypes.RECT()
        user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        user32.GetWindowRect(self.hwnd, ctypes.byref(rect))
        user32.SetWindowPos(self.hwnd, HWND_BOTTOM, rect.left - origin.x, rect.top - origin.y, 0, 0, SWP_FLAGS)

    def _create_bitmap(self):
        header = BITMAPINFOHEADER(biSize=40, biWidth=self.width, biHeight=-self.height, biPlanes=1, biBitCount=32)
        bits = ctypes.c_void_p()
        self._memory_dc = gdi32.CreateCompatibleDC(None)
        bitmap = gdi32.CreateDIBSection(self._memory_dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        gdi32.SelectObject(self._memory_dc, bitmap)
        size = self.width * self.height
        self._pixels = np.ctypeslib.as_array(ctypes.cast(bits, ctypes.POINTER(ctypes.c_uint32)), (size,))
        self._pixels = self._pixels.reshape(self.height, self.width)

    @property
    def running(self):
        return self.process.poll() is None

    def capture(self):
        """Return the current picture as 0xRRGGBB pixels."""
        dc = user32.GetDC(self.hwnd)
        if not dc:
            return None
        ok = gdi32.BitBlt(self._memory_dc, 0, 0, self.width, self.height, dc, 0, 0, SRCCOPY)
        user32.ReleaseDC(self.hwnd, dc)
        gdi32.GdiFlush()
        return self._pixels & 0xFFFFFF if ok else None

    def cursor(self):
        """Return where the game's cursor points right now, or None if unknown."""
        if self._cursor is None:
            return None
        process = int(self.process._handle)
        module, needed = ctypes.c_void_p(), wintypes.DWORD()
        if not kernel32.K32EnumProcessModules(process, ctypes.byref(module), ctypes.sizeof(module), ctypes.byref(needed)):
            return None
        first = min(self._cursor)
        values = (ctypes.c_int32 * ((max(self._cursor) - first) // 4 + 1))()
        if not kernel32.ReadProcessMemory(process, module.value + first, values, ctypes.sizeof(values), None):
            return None
        x, y, spot_x, spot_y = (values[(offset - first) // 4] for offset in self._cursor)
        x, y = x + spot_x, y + spot_y
        return (x, y) if 0 <= x < self.width and 0 <= y < self.height else None

    def _post(self, message, wparam, lparam):
        user32.PostMessageW(self.hwnd, message, wparam, lparam)

    def move(self, dx, dy):
        """Move the game's cursor by exactly this many pixels.

        In SDL's warp mode, a message at the window centre only resets the
        reference point, so centre + delta always counts as delta.
        """
        center_x, center_y = self.width // 2, self.height // 2
        while dx or dy:
            step_x = max(-center_x, min(center_x - 1, dx))
            step_y = max(-center_y, min(center_y - 1, dy))
            self._post(WM_MOUSEMOVE, self.buttons, center_y << 16 | center_x)
            self._post(WM_MOUSEMOVE, self.buttons, (center_y + step_y) << 16 | (center_x + step_x))
            dx -= step_x
            dy -= step_y

    def set_buttons(self, left, right):
        for flag, down, press, release in ((MK_LBUTTON, left, WM_LBUTTONDOWN, WM_LBUTTONUP),
                                           (MK_RBUTTON, right, WM_RBUTTONDOWN, WM_RBUTTONUP)):
            if bool(self.buttons & flag) != bool(down):
                self.buttons ^= flag
                self._post(press if down else release, self.buttons, self.height // 2 << 16 | self.width // 2)

    def wheel(self, amount):
        self._post(WM_MOUSEWHEEL, (amount & 0xFFFF) << 16, 0)

    def key(self, virtual_key, scan_code, extended, down, alt=False):
        if scan_code in SHIFT_KEYS and not extended:
            self._hold_shift(SHIFT_KEYS[scan_code], down)
        lparam = 1 | (scan_code & 0xFF) << 16 | bool(extended) << 24 | bool(alt) << 29
        if not down:
            lparam |= 3 << 30
        if lparam >= 1 << 31:
            lparam -= 1 << 32
        if alt:
            message = WM_SYSKEYDOWN if down else WM_SYSKEYUP
        else:
            message = WM_KEYDOWN if down else WM_KEYUP
        self._post(message, virtual_key, lparam)

    def _hold_shift(self, virtual_key, down):
        """Let Windows report Shift as held to the game.

        SDL releases Shift by itself when Windows says it is up, and messages
        alone do not change that. Setting it only has an effect on the game
        while the calling thread shares its keyboard state.
        """
        threads = kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(self.hwnd, None)
        if down and not self._shift:
            user32.AttachThreadInput(*threads, True)
        (self._shift.add if down else self._shift.discard)(virtual_key)
        state = (ctypes.c_ubyte * 256)()
        user32.GetKeyboardState(state)
        state[virtual_key] = 0x80 if down else 0
        state[VK_SHIFT] = 0x80 if self._shift else 0
        user32.SetKeyboardState(state)
        if not self._shift:
            user32.AttachThreadInput(*threads, False)

    def close(self):
        if self.running:
            self.process.kill()
        self.process.wait()
