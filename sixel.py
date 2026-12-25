"""Turns game frames into sixel updates for Windows Terminal.

Windows Terminal maps every text cell to a fixed block of 10x20 sixel pixels,
whatever the font size, so a 640x480 frame covers exactly 64x24 cells. Only the
cells that changed since the previous frame are sent.
"""

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

CELL_W = 10
CELL_H = 20
MAX_GAP = 2  # clean cells between two dirty ones that are cheaper to redraw
MAX_WIDTH = 4096
BAND_ROWS = 3  # cell rows that a whole number of sixel lines fills exactly
SLICE = 60  # rows encoded per task; a multiple of both 6 and the cell height
WORKERS = max(1, min(8, (os.cpu_count() or 2) // 2))


def _repeat_table():
    """Row n holds the text for a sixel repeated n times, 1 marking the sixel."""
    table = np.zeros((MAX_WIDTH, 6), np.uint8)
    for n in range(1, MAX_WIDTH):
        text = b"\x01" * n if n <= 3 else b"!%d\x01" % n
        table[n, :len(text)] = np.frombuffer(text, np.uint8)
    return table


_RUN = _repeat_table()
_GAP = np.where(_RUN == 1, ord("?"), _RUN).astype(np.uint8)
_COLOR = np.zeros((256, 4), np.uint8)
for _n in range(256):
    _text = b"#%d" % _n
    _COLOR[_n, :len(_text)] = np.frombuffer(_text, np.uint8)


class SixelEncoder:
    def __init__(self):
        self._shown = None  # pixels on screen, None = unknown
        self._size = None  # terminal size in cells
        self._slots = np.zeros(1 << 18, np.uint8)
        self._present = np.zeros(1 << 18, bool)
        self._pool = ThreadPoolExecutor(WORKERS)

    def invalidate(self):
        """Forget what is on screen, so that the next frame is sent in full."""
        self._shown = None

    def encode(self, frame, cols, rows):
        """Return the bytes that update the terminal, b"" if nothing changed.

        `frame` is a uint32 array of 0xRRGGBB pixels whose size is a multiple of
        the cell size. It is centred, and cropped if the terminal is smaller.
        """
        height, width = frame.shape
        view_cols = min(width // CELL_W, cols)
        view_rows = min(height // CELL_H, rows)
        if view_cols <= 0 or rows < BAND_ROWS or view_rows <= 0:
            return b""
        left = (cols - view_cols) // 2 + 1
        top = (rows - view_rows) // 2 + 1
        frame = frame[:view_rows * CELL_H, :view_cols * CELL_W]

        if self._shown is None or self._size != (cols, rows) or self._shown.shape != frame.shape:
            rects = [(0, 0, view_cols, view_rows)]
        else:
            dirty = (frame != self._shown).reshape(view_rows, CELL_H, view_cols, CELL_W).any(axis=(1, 3))
            rects = _dirty_rects(dirty)
        if not rects:
            return b""
        if top - 1 + view_rows == rows:
            rects = [part for rect in rects for part in _fit_bottom(rect, view_rows)]

        self._size = (cols, rows)
        self._shown = frame.copy()

        # Fallout colours have 6 bits per channel, which gives an 18-bit key.
        keys = (frame >> 6 & 0x3F000) | (frame >> 4 & 0xFC0) | (frame >> 2 & 0x3F)
        areas = [keys[t * CELL_H:b * CELL_H, l * CELL_W:r * CELL_W] for l, t, r, b in rects]
        colors = self._colors(areas)
        if len(colors) > 256:
            # Caught the game in the middle of a palette change. Drop precision
            # for this frame, and send it again once things have settled.
            for mask in (0x3CF3C, 0x38E38, 0x30C30):
                areas = [area & mask for area in areas]
                colors = self._colors(areas)
                if len(colors) <= 256:
                    break
            self._shown = None

        # The terminal hands out colour slots from 1 up, wrapping to 0 after
        # 255, in the order colours are defined. Numbering them the same way
        # lets the other images of this frame use them without definitions.
        numbers = np.arange(1, len(colors) + 1) & 0xFF
        self._slots[colors] = numbers
        palette = b"".join(
            b"#%d;2;%d;%d;%d" % (n, _percent(c >> 12), _percent(c >> 6 & 63), _percent(c & 63))
            for n, c in zip(numbers.tolist(), colors.tolist()))

        out = [b"\x1b[?2026h"]  # synchronized output: never show half a frame
        for (l, t, _, _), area in zip(rects, areas):
            out.append(b"\x1b[%d;%dH\x1bP7;1q" % (top + t, left + l))
            out.append(palette)
            palette = b""
            slices = [area[y:y + SLICE] for y in range(0, len(area), SLICE)]
            if len(slices) > 1:
                out.append(b"-".join(self._pool.map(self._encode_slice, slices)))
            else:
                out.append(self._encode_slice(area))
            out.append(b"\x1b\\")
        out.append(b"\x1b[?2026l")
        return b"".join(out)

    def _encode_slice(self, keys):
        return _encode_area(self._slots[keys])

    def _colors(self, areas):
        present = self._present
        for area in areas:
            present[area] = True
        colors = np.flatnonzero(present)
        present[colors] = False
        return colors


def _percent(component):
    # Components are 6-bit values that the games scale up by 4.
    return (component * 4 * 100 + 127) // 255


def _dirty_rects(dirty):
    """Group dirty cells into (left, top, right, bottom) rectangles."""
    rects = []
    growing = {}
    for row in np.flatnonzero(dirty.any(axis=1)).tolist():
        cells = np.flatnonzero(dirty[row])
        splits = np.flatnonzero(np.diff(cells) > MAX_GAP + 1)
        lefts = cells[np.concatenate(([0], splits + 1))].tolist()
        rights = (cells[np.concatenate((splits, [len(cells) - 1]))] + 1).tolist()
        current = {}
        for span in zip(lefts, rights):
            index = growing.get(span)
            if index is not None and rects[index][3] == row:
                l, t, r, _ = rects[index]
                rects[index] = (l, t, r, row + 1)
            else:
                index = len(rects)
                rects.append((span[0], row, span[1], row + 1))
            current[span] = index
        growing = current
    return rects


def _fit_bottom(rect, rows):
    """Make sure that an image does not reach past the last row.

    A line of sixels is 6 pixels high and a cell 20, so the last line can stick
    out. On the last row that would make the terminal scroll everything up.
    """
    left, top, right, bottom = rect
    extra = -(bottom - top) % BAND_ROWS
    if bottom < rows or extra == 0:
        return [rect]
    if top >= extra:
        return [(left, top - extra, right, bottom)]
    split = top + (bottom - top) % BAND_ROWS
    parts = [(left, top, right, split), (left, split, right, bottom)]
    return [part for part in parts if part[1] < part[3]]


def _encode_area(slots):
    """Sixel data for a 2-D array of colour slots."""
    height, width = slots.shape

    # One number per pixel, which sorts by band, colour, column and then row.
    y = np.arange(height, dtype=np.uint32)[:, None]
    x = np.arange(width, dtype=np.uint32)[None, :]
    pixels = ((y // 6) << 23 | y % 6) | (slots.astype(np.uint32) << 15) | (x << 3)
    pixels = pixels.ravel()
    pixels.sort()

    # Merge pixels of the same band, colour and column into one sixel.
    column = pixels >> 3
    starts = np.flatnonzero(np.concatenate(([True], column[1:] != column[:-1])))
    bits = np.left_shift(np.uint8(1), (pixels & 7).astype(np.uint8))
    sixels = np.add.reduceat(bits, starts, dtype=np.uint8)
    column = column[starts]

    # Merge equal neighbours into runs.
    breaks = np.concatenate(([True], (column[1:] != column[:-1] + 1) | (sixels[1:] != sixels[:-1])))
    runs = np.flatnonzero(breaks)
    lengths = np.diff(np.append(runs, len(column)))
    sixels = sixels[runs]
    column = column[runs]
    x = (column & 0xFFF).astype(np.int64)
    group = column >> 12  # band and colour
    band = group >> 8

    new_group = np.concatenate(([True], group[1:] != group[:-1]))
    new_band = np.concatenate(([False], band[1:] != band[:-1]))
    ends = x + lengths
    gaps = x.copy()
    gaps[1:] -= np.where(new_group[1:], 0, ends[:-1])

    # Lay the text out in fixed columns, then squeeze out the unused bytes.
    text = np.zeros((len(runs), 17), np.uint8)
    text[:, 0] = np.where(new_band, ord("-"), np.where(new_group, ord("$"), 0))
    text[0, 0] = 0
    text[:, 1:5] = _COLOR[group & 0xFF] * new_group[:, None]
    text[:, 5:11] = _GAP[gaps]
    run = _RUN[lengths]
    text[:, 11:17] = np.where(run == 1, (sixels + ord("?"))[:, None], run)
    return text[text != 0].tobytes()
