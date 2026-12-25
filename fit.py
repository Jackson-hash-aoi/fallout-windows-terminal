"""Makes the game's picture cover the terminal."""

import numpy as np

from sixel import CELL_H, CELL_W

MIN_WIDTH, MIN_HEIGHT = 640, 480
MAX_PIXELS = 800_000  # more than this gets too slow to redraw smoothly
MAX_STRETCH = 1.12  # how far the picture may be distorted to avoid black bars


def choose_resolution(cols, rows):
    """Pick the game resolution that covers a terminal without distortion."""
    full_width, full_height = cols * CELL_W, rows * CELL_H
    shrink = 1
    while full_width * full_height > MAX_PIXELS * shrink * shrink:
        shrink += 1
    grow = max(1, MIN_WIDTH * shrink / full_width, MIN_HEIGHT * shrink / full_height)
    width = int(full_width / shrink * grow + 0.5)
    height = int(full_height / shrink * grow + 0.5)
    return max(MIN_WIDTH, width & ~1), max(MIN_HEIGHT, height & ~1)


class Fit:
    """Scales pictures from the game's size to that of the terminal."""

    def __init__(self, width, height, cols, rows):
        self.game = width, height
        full_width, full_height = cols * CELL_W, rows * CELL_H
        scale_x, scale_y = full_width / width, full_height / height
        if max(scale_x, scale_y) > MAX_STRETCH * min(scale_x, scale_y):
            scale_x = scale_y = min(scale_x, scale_y)
        self.cols = max(1, min(cols, round(width * scale_x / CELL_W)))
        self.rows = max(1, min(rows, round(height * scale_y / CELL_H)))
        self.left = (cols - self.cols) // 2 * CELL_W
        self.top = (rows - self.rows) // 2 * CELL_H
        self.size = self.cols * CELL_W, self.rows * CELL_H
        self._x = np.arange(self.size[0]) * width // self.size[0]
        self._y = np.arange(self.size[1]) * height // self.size[1]

    def scale(self, frame):
        if self.size == self.game:
            return frame
        return frame[self._y].take(self._x, axis=1)

    def to_game(self, x, y):
        """Turn a place in the terminal into one in the game. Past an edge
        counts as the edge, which is where the games scroll the map."""
        x = int((x - self.left) * self.game[0] // self.size[0])
        y = int((y - self.top) * self.game[1] // self.size[1])
        return max(0, min(self.game[0] - 1, x)), max(0, min(self.game[1] - 1, y))
