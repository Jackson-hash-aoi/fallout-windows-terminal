"""Round-trip tests: a small model of Windows Terminal's sixel parser decodes the
output, which must give back the source image."""

import os
import re
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sixel import CELL_H, CELL_W, SixelEncoder, _percent  # noqa: E402

IMAGE = re.compile(rb"\x1b\[(\d+);(\d+)H\x1bP7;1q([^\x1b]*)\x1b\\")
TOKEN = re.compile(rb"#(\d+)(?:;2;(\d+);(\d+);(\d+))?|!(\d+)([?-~])|([?-~])|([$-])")


class Terminal:
    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.screen = np.full((rows * CELL_H, cols * CELL_W), -1, np.int64)
        self.table = [0] * 256
        self.drawn = 0

    def feed(self, data):
        self.drawn = 0
        if not data:
            return
        assert data.startswith(b"\x1b[?2026h") and data.endswith(b"\x1b[?2026l")
        body = data[8:-8]
        position = 0
        for match in IMAGE.finditer(body):
            assert match.start() == position, "stray bytes between images"
            position = match.end()
            self._image(int(match[1]) - 1, int(match[2]) - 1, match[3])
        assert position == len(body)

    def _image(self, row, col, data):
        mapping, mapped, used = list(range(256)), set(), 0
        color = x = y = position = 0
        self._check_space(row, y)
        for token in TOKEN.finditer(data):
            assert token.start() == position, data[position:position + 20]
            position = token.end()
            if token[1] is not None:
                number = int(token[1])
                if token[2] is not None:
                    if number not in mapped:
                        mapped.add(number)
                        used += 1
                        assert used <= 256
                        mapping[number] = used % 256
                    self.table[mapping[number]] = tuple(int(token[i]) for i in (2, 3, 4))
                color = mapping[number]
            elif token[8] is not None:
                x = 0
                y += 6 if token[8] == b"-" else 0
                self._check_space(row, y)
            else:
                count = int(token[5]) if token[5] else 1
                bits = (token[6] or token[7])[0] - ord("?")
                left = col * CELL_W + x
                assert left + count <= self.cols * CELL_W
                r, g, b = self.table[color]
                for bit in range(6):
                    if bits >> bit & 1:
                        line = row * CELL_H + y + bit
                        assert line < self.rows * CELL_H
                        self.screen[line, left:left + count] = r << 16 | g << 8 | b
                        self.drawn += count
                x += count
        assert position == len(data)


    def _check_space(self, row, y):
        """The real terminal scrolls up when a line of sixels does not fit."""
        assert y + 6 <= (self.rows - row) * CELL_H, "the terminal would scroll"


def expected(frame):
    percent = np.array([_percent(c) for c in range(64)], np.int64)
    return percent[frame >> 18 & 63] << 16 | percent[frame >> 10 & 63] << 8 | percent[frame >> 2 & 63]


def make_frame(rng, width=640, height=480, colors=256):
    palette = (rng.integers(0, 64, (colors, 3)) * 4).astype(np.uint32)
    palette = palette[:, 0] << 16 | palette[:, 1] << 8 | palette[:, 2]
    y, x = np.mgrid[0:height, 0:width]
    flat = x // 40 * 7 + y // 30
    noise = rng.integers(0, colors, (height, width))
    return palette, np.where((x // 40 + y // 30) % 2, noise, flat % colors)


class SixelTest(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(1)

    def assertShown(self, terminal, frame):
        height, width = frame.shape
        cols, rows = min(width // CELL_W, terminal.cols), min(height // CELL_H, terminal.rows)
        left = (terminal.cols - cols) // 2 * CELL_W
        top = (terminal.rows - rows) // 2 * CELL_H
        shown = terminal.screen[top:top + rows * CELL_H, left:left + cols * CELL_W]
        np.testing.assert_array_equal(shown, expected(frame)[:rows * CELL_H, :cols * CELL_W])

    def test_full_frame_then_only_changes(self):
        encoder, terminal = SixelEncoder(), Terminal(64, 24)
        palette, indexes = make_frame(self.rng)
        terminal.feed(encoder.encode(palette[indexes], 64, 24))
        self.assertEqual(terminal.drawn, 640 * 480)
        self.assertShown(terminal, palette[indexes])

        self.assertEqual(encoder.encode(palette[indexes], 64, 24), b"")

        indexes[100, 200] ^= 1
        terminal.feed(encoder.encode(palette[indexes], 64, 24))
        self.assertEqual(terminal.drawn, CELL_W * CELL_H)
        self.assertShown(terminal, palette[indexes])

        encoder.invalidate()
        terminal.feed(encoder.encode(palette[indexes], 64, 24))
        self.assertEqual(terminal.drawn, 640 * 480)

    def test_random_updates_leave_nothing_stale(self):
        encoder, terminal = SixelEncoder(), Terminal(80, 30)
        palette, indexes = make_frame(self.rng)
        for step in range(60):
            for _ in range(self.rng.integers(1, 7)):
                w, h = self.rng.integers(1, 200), self.rng.integers(1, 150)
                x, y = self.rng.integers(0, 640 - w), self.rng.integers(0, 480 - h)
                indexes[y:y + h, x:x + w] = (self.rng.integers(0, 250) + np.arange(w) % 5) % 256
            if step % 10 == 0:  # palette animation
                palette[self.rng.integers(0, 256)] = int(self.rng.integers(0, 1 << 24)) & 0xFCFCFC
            terminal.feed(encoder.encode(palette[indexes], 80, 30))
            self.assertShown(terminal, palette[indexes])

    def test_picture_that_covers_the_terminal_never_scrolls_it(self):
        for cols, rows in ((64, 24), (96, 27), (64, 25), (64, 26), (20, 4), (20, 3)):
            encoder, terminal = SixelEncoder(), Terminal(cols, rows)
            palette, indexes = make_frame(self.rng, cols * CELL_W, rows * CELL_H)
            terminal.feed(encoder.encode(palette[indexes], cols, rows))
            self.assertShown(terminal, palette[indexes])
            for top in range(rows):
                for bottom in (top + 1, rows):
                    indexes[top * CELL_H:bottom * CELL_H, 30:90] = self.rng.integers(0, 256)
                    indexes[top * CELL_H, 150] ^= 1
                    terminal.feed(encoder.encode(palette[indexes], cols, rows))
                    self.assertShown(terminal, palette[indexes])

    def test_small_terminal_crops_and_recovers(self):
        encoder = SixelEncoder()
        palette, indexes = make_frame(self.rng)
        for size in ((40, 10), (120, 30), (64, 24)):
            terminal = Terminal(*size)
            terminal.feed(encoder.encode(palette[indexes], *size))
            self.assertShown(terminal, palette[indexes])

    def test_single_colour_frames(self):
        encoder, terminal = SixelEncoder(), Terminal(64, 24)
        for color in (0, 0xFCFCFC, 0):
            frame = np.full((480, 640), color, np.uint32)
            data = encoder.encode(frame, 64, 24)
            self.assertLess(len(data), 1000)
            terminal.feed(data)
            self.assertShown(terminal, frame)

    def test_too_many_colours_degrades_then_repairs(self):
        encoder, terminal = SixelEncoder(), Terminal(64, 24)
        torn = (self.rng.integers(0, 64, (480, 640, 3)) * 4).astype(np.uint32)
        torn = torn[..., 0] << 16 | torn[..., 1] << 8 | torn[..., 2]
        terminal.feed(encoder.encode(torn, 64, 24))
        palette, indexes = make_frame(self.rng)
        terminal.feed(encoder.encode(palette[indexes], 64, 24))
        self.assertShown(terminal, palette[indexes])


if __name__ == "__main__":
    unittest.main()
