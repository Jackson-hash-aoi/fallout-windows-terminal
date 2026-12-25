"""Plays Fallout 1 or 2 inside Windows Terminal. usage: play.py <1|2>"""

import ctypes
import os
import sys
import threading
import time

from fit import Fit, choose_resolution
from gamewindow import GameError, GameWindow, user32
from mouselayer import MouseLayer
from setup_games import GAMES, game_folder, set_option, set_resolution, setup
from sixel import CELL_H, CELL_W, SixelEncoder
from terminal import (ANY_ALT, ENHANCED_KEY, FOCUS_EVENT, KEY_EVENT, MOUSE_EVENT, MOUSE_WHEELED, SIZE_EVENT,
                      Console, TextArea)

FRAME_TIME = 1 / 60
BUSY_TIME = 0.3  # for this long after some input, watch the game more closely
BUSY_WAIT = 0.003
MIN_CLICK = 0.05  # the games poll the buttons, and could miss a shorter click
SETTLE_TIME = 0.15  # after this long, the game has handled everything sent to it
SM_SWAPBUTTON = 23


class Input:
    """Forwards keyboard and mouse from the terminal to the game."""

    def __init__(self, console, area, game):
        self.console, self.area, self.game = console, area, game
        self.layer = MouseLayer(area)
        self.resized = threading.Event()
        self.last_action = 0.0
        self.fit = Fit(game.width, game.height, *console.size())
        self._keys = {}  # pressed keys: (scan code, extended) -> virtual key
        self._cursor = (game.width // 2, game.height // 2)  # the games start centred
        self._cell = None
        self._sent_at = 0.0
        self._mismatch = None
        self._buttons = [False, False]
        self._pressed_at = [0.0, 0.0]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(1)
        self.layer.close()

    def _run(self):
        while not self._stop.is_set():
            for record in self.console.read(4):
                if record.type == KEY_EVENT:
                    self._key(record.event.key)
                elif record.type == MOUSE_EVENT:
                    self._mouse(record.event.mouse)
                elif record.type == SIZE_EVENT:
                    self.area.refresh()
                    self.resized.set()
                elif record.type == FOCUS_EVENT:
                    self.area.pane_focused = bool(record.event.focus.focused)
                    if not self.area.pane_focused:
                        self._release_everything()
            while self.layer.events:
                kind, *values = self.layer.events.popleft()
                if kind == "wheel":
                    self.game.wheel(*values)
                else:
                    self._follow_pointer()
                    self._button(*values)
            self._correct_cursor()
            self._follow_pointer()
            self._update_buttons()

    def _key(self, key):
        scan_code = key.scan_code or user32.MapVirtualKeyW(key.virtual_key, 0)
        extended = bool(key.state & ENHANCED_KEY)
        name = scan_code, extended
        if not scan_code or bool(key.down) == (name in self._keys):
            return  # the games repeat held keys on their own
        if key.down:
            self._keys[name] = key.virtual_key
        else:
            del self._keys[name]
        self.last_action = time.monotonic()
        self.game.key(key.virtual_key, scan_code, extended, key.down, bool(key.state & ANY_ALT))

    def _mouse(self, mouse):
        self._cell = mouse.position.X, mouse.position.Y
        if mouse.flags & MOUSE_WHEELED:
            self.game.wheel(ctypes.c_short(mouse.buttons >> 16).value)
            return
        self._follow_pointer()
        for index in range(2):
            self._button(index, bool(mouse.buttons & (1 << index)))

    def _button(self, index, down):
        self.last_action = time.monotonic()
        if down and not self._buttons[index]:
            self._pressed_at[index] = time.monotonic()
            sent = list(self._sent())
            sent[index] = True
            self.game.set_buttons(*sent)
        self._buttons[index] = down

    def _sent(self):
        return bool(self.game.buttons & 1), bool(self.game.buttons & 2)

    def _update_buttons(self):
        """Release buttons, once they were held for long enough."""
        now = time.monotonic()
        swapped = user32.GetSystemMetrics(SM_SWAPBUTTON)
        sent = list(self._sent())
        for index in range(2):
            if sent[index] and now - self._pressed_at[index] >= MIN_CLICK:
                # The terminal does not report a release outside its window.
                physical = user32.GetAsyncKeyState(2 if bool(index) != bool(swapped) else 1) & 0x8000
                if not self._buttons[index] or not physical:
                    self._buttons[index] = sent[index] = False
        self.game.set_buttons(*sent)

    def _follow_pointer(self):
        position = self.area.pointer() if self.area.focused else None
        if position is None:
            if self._cell is None or self.area.place is not None:
                return
            # Without the exact position, use the middle of the cell.
            position = (self._cell[0] + 0.5) * CELL_W, (self._cell[1] + 0.5) * CELL_H

        x, y = self.fit.to_game(*position)
        if (x, y) != self._cursor:
            self.game.move(x - self._cursor[0], y - self._cursor[1])
            self._cursor = x, y
            self._sent_at = self.last_action = time.monotonic()

    def _correct_cursor(self):
        """Notice when the game's cursor is not where it was sent to.

        The games move it themselves at times, such as for the action menu. That
        is left alone while a button is held, since the menu depends on it.
        """
        now = time.monotonic()
        if self.game.buttons:
            self._sent_at = now
        if now - self._sent_at < SETTLE_TIME:
            return
        self._sent_at = now  # look again after the same time
        actual = self.game.cursor()
        if actual is None or actual == self._cursor:
            self._mismatch = None
        elif actual != self._mismatch:
            # The next move starts from the actual position. If that does not
            # change anything, the game is busy, and more moves would pile up.
            self._mismatch = actual
            self._cursor = actual

    def _release_everything(self):
        for (scan_code, extended), virtual_key in self._keys.items():
            self.game.key(virtual_key, scan_code, extended, False)
        self._keys.clear()
        self._buttons = [False, False]


def reset_mouse_sensitivity(number):
    """The game's cursor only stays under the pointer at normal speed."""
    path = os.path.join(game_folder(number), GAMES[number]["config"])
    with open(path, encoding="cp1252") as file:
        text = file.read()
    with open(path, "w", encoding="cp1252") as file:
        file.write(set_option(text, "mouse_sensitivity", "1.000000"))


def show(console, game, player):
    encoder = SixelEncoder()
    size = None
    while game.running:
        started = time.monotonic()
        if player.resized.is_set() or console.size() != size:
            player.resized.clear()
            size = console.size()
            player.fit = Fit(game.width, game.height, *size)
            encoder.invalidate()
            console.write(b"\x1b[2J")
        frame = game.capture()
        data = b"" if frame is None else encoder.encode(player.fit.scale(frame), *size)
        if data:
            console.write(data)
        elif started - player.last_action < BUSY_TIME:
            # Show the reaction as soon as the game has drawn it.
            time.sleep(BUSY_WAIT)
            continue
        time.sleep(max(0.001, FRAME_TIME - (time.monotonic() - started)))


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in GAMES:
        raise SystemExit(__doc__)
    number = sys.argv[1]
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # exact pixels

    exe = setup(number)
    reset_mouse_sensitivity(number)
    with Console() as console:
        if not console.supports_sixel():
            raise SystemExit("This terminal cannot show graphics. Use Windows Terminal 1.22 or newer.")
        console.write(b"\x1b]0;Fallout %s\x07\x1b[?1049h\x1b[?25l\x1b[2J" % number.encode())
        set_resolution(number, *choose_resolution(*console.size()))
        area = TextArea(console)
        game = GameWindow(exe, GAMES[number]["cursor"])
        player = Input(console, area, game)
        try:
            show(console, game, player)
        finally:
            player.stop()
            game.close()


if __name__ == "__main__":
    try:
        main()
    except GameError as error:
        raise SystemExit(f"Fallout could not start: {error}")
