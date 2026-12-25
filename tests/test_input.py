"""Tests of the mouse handling, with a stand-in for the game. usage: python test_input.py"""

import os
import random
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import play
from fit import Fit, choose_resolution


class FakeGame:
    """Moves its cursor the way the games do."""
    width, height = 960, 540

    def __init__(self):
        self.position, self.buttons, self.busy, self.waiting = (480, 270), 0, False, []

    def move(self, dx, dy):
        self.waiting.append((dx, dy))
        if not self.busy:
            self.work()

    def work(self):
        self.busy = False
        for dx, dy in self.waiting:
            self.position = (min(max(self.position[0] + dx, 0), self.width - 1),
                             min(max(self.position[1] + dy, 0), self.height - 1))
        self.waiting.clear()

    def cursor(self):
        return self.position


def make_input(pointer):
    player = play.Input.__new__(play.Input)
    area = SimpleNamespace(focused=True, place=(0, 0, 20, 40), pointer=lambda: pointer[0])
    player.area, player.game = area, FakeGame()
    player.fit = Fit(960, 540, 96, 27)
    player._cursor, player._cell, player._sent_at, player._mismatch = (480, 270), None, 0.0, None
    return player


def run(player, seconds):
    end = clock[0] + seconds
    while clock[0] < end:
        clock[0] += 0.004
        player._correct_cursor()
        player._follow_pointer()


clock = [100.0]
play.time = SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep)


def test_follows_pointer():
    pointer = [(480.5, 270.5)]
    player = make_input(pointer)
    for _ in range(200):
        pointer[0] = random.uniform(0, 960), random.uniform(0, 540)
        run(player, 0.004)
        assert player.game.position == (int(pointer[0][0]), int(pointer[0][1]))


def test_corrects_itself():
    player = make_input([(300.5, 200.5)])
    run(player, 0.1)
    player.game.position = 700, 90
    run(player, 0.5)
    assert player.game.position == (300, 200)


def test_leaves_action_menu_alone():
    player = make_input([(300.5, 500.5)])
    run(player, 0.1)
    player.game.buttons, player.game.position = 1, (300, 380)
    run(player, 1)
    assert player.game.position == (300, 380)
    player.game.buttons = 0
    run(player, 0.5)
    assert player.game.position == (300, 500)


def test_busy_game():
    pointer = [(300.5, 200.5)]
    player = make_input(pointer)
    run(player, 0.1)
    player.game.busy = True
    pointer[0] = 640.5, 410.5
    run(player, 5)
    assert len(player.game.waiting) <= 3, "moves must not pile up"
    player.game.work()
    run(player, 1)
    assert player.game.position == (640, 410)


def test_fit_covers_terminal():
    for cols, rows in ((96, 27), (209, 56), (120, 30), (80, 24), (100, 30), (192, 54), (60, 40), (240, 40)):
        width, height = choose_resolution(cols, rows)
        fit = Fit(width, height, cols, rows)
        assert fit.to_game(-50, -50) == (0, 0)
        assert fit.to_game(cols * 10 + 50, rows * 20 + 50) == (width - 1, height - 1)
        x, y = fit.to_game(fit.left + fit.size[0] / 2, fit.top + fit.size[1] / 2)
        assert abs(x - width / 2) <= 1 and abs(y - height / 2) <= 1


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
