"""A way round obstacles for a pipe run (blender/piperoute.py): pure numpy, on boxes. Whether a way is clear is measured here on its own,
by walking along the finished pipe's middle line, bends included."""
import heapq
import math
import sys
import time
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import piperoute as pr  # noqa: E402
import piping  # noqa: E402

DN100, DN300 = piping.pipe_size("DN100"), piping.pipe_size("DN300")
X, Y, Z = np.eye(3)


def box(lo, hi, **more):
    lo, hi = np.array(lo, float), np.array(hi, float)
    v = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
    f = np.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])
    return pr.solid(v, f, **more)


FLOOR = box((-3000, -4000, -200), (12000, 4000, 0), host=True)


def middle(line, radius):
    """Points every 5 mm along a run's middle line, round its bends."""
    line, out, here = [np.asarray(p, float) for p in line], [], np.asarray(line[0], float)
    for a, b, c in zip(line, line[1:], line[2:]):
        one, two = (b - a) / np.linalg.norm(b - a), (c - b) / np.linalg.norm(c - b)
        start, centre = b - one * radius, b + (two - one) * radius
        out += [here + (start - here) * t for t in np.linspace(0, 1, int(np.linalg.norm(start - here) // 5) + 2)]
        out += [centre - two * radius * math.cos(t) + one * radius * math.sin(t) for t in np.linspace(0, math.pi / 2, 30)]
        here = b + two * radius
    return np.array(out + [here + (line[-1] - here) * t for t in np.linspace(0, 1, int(np.linalg.norm(line[-1] - here) // 5) + 2)])


def clear(line, size, boxes):
    """The least room between the pipe's wall and any of the boxes."""
    at = middle(line, size["radius"])
    return min(np.linalg.norm(np.maximum(np.maximum(b["lo"] - at, at - b["hi"]), 0), axis=1).min() for b in boxes) - size["od"] / 2


def find(a, da, b, db, solids, size=DN100, hold=(0.0, 0.0), out=(None, None), lo=(-3000, -4000, 0), hi=(12000, 4000, 3000), open_below=0.0):
    ends = (np.array(a, float), np.asarray(da, float), np.array(b, float), np.asarray(db, float))
    line = pr.way_round(*ends, size, hold, out, solids, (lo, hi), open_below)
    if line is None:
        return None, None
    moves = pr.as_moves(line, *ends, size["radius"], hold, out)
    again = piping.route(*ends, moves, size["radius"], hold, out)
    assert len(again) == len(line) and np.allclose(again, line, atol=0.5), "the moves give this very line"
    return line, moves


def test_it_goes_round_a_column():
    column = box((2800, -200, 0), (3200, 200, 3000))
    line, moves = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, column])
    assert clear(line, DN100, [column]) >= 25 and clear(line, DN100, [FLOOR]) >= 25
    assert len(line) == 6 and 1 <= len(moves) <= 3, "four bends, and no more moves than it takes"


def test_nothing_in_the_way_is_the_straight_line():
    line, moves = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR])
    assert len(line) == 2 and moves == []


def test_it_takes_the_shorter_way():
    low = box((2500, -3000, 0), (3500, 3000, 1200))
    line, _ = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, low])
    assert max(p[2] for p in line) < 1500 and max(abs(p[1]) for p in line) < 1, "over it, not 3 m aside"
    assert clear(line, DN100, [low]) >= 25


def test_no_way_is_none_and_takes_no_time():
    cage = [box((2500, -4000, -200), (2600, 4000, 4000))]
    began = time.time()
    assert find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, *cage]) == (None, None)
    assert time.time() - began < 10


def test_through_a_wall_only_when_it_must_and_squarely():
    wall = box((2900, -4000, 0), (3100, 1500, 3000), host=True)
    short, _ = find((0, 1000, 1000), X, (6000, 1000, 1000), -X, [FLOOR, wall])
    assert clear(short, DN100, [wall]) >= 25, "round its end, half a metre on"
    whole = box((2900, -4000, 0), (3100, 4000, 3000), host=True)
    pump = box((2300, -300, 0), (2850, 300, 2000))
    line, _ = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, whole, pump])
    inside = [i for i, (p, q) in enumerate(zip(line, line[1:])) if min(p[0], q[0]) < 3100 and max(p[0], q[0]) > 2900]
    assert len(inside) == 1 and clear(line, DN100, [pump]) >= 25
    p, q = line[inside[0]], line[inside[0] + 1]
    assert np.allclose(p[1:], q[1:]) and min(p[0], q[0]) <= 2900 - DN100["radius"] and max(p[0], q[0]) >= 3100 + DN100["radius"], "its bends stay out of the wall"


def test_its_own_equipment_is_only_let_off_at_the_nozzle():
    pump = box((-1000, -300, 0), (0, 300, 2000), near=0)
    line, _ = find((0, 0, 1000), X, (-3000, 0, 1000), X, [FLOOR, pump], hold=(52.0, 0.0), lo=(-5000, -4000, 0))
    assert np.allclose(np.sign(line[1] - line[0]), X)
    far = [p for p in middle(line, DN100["radius"]) if np.linalg.norm(p - line[0]) > 400]
    gap = [np.linalg.norm(np.maximum(np.maximum(pump["lo"] - p, p - pump["hi"]), 0)) for p in far]
    assert min(gap) - DN100["od"] / 2 >= 25, "back past the pump, not through it"


@pytest.mark.parametrize("size", [DN100, DN300], ids=["DN100", "DN300"])
def test_bends_do_not_cut_corners(size):
    block = box((1500, -3900, 0), (4000, 0, 3000))
    line, _ = find((0, -1500, 1500), Y, (5500, -1500, 1500), Y, [block, FLOOR], size)
    assert clear(line, size, [block]) >= 20


def test_a_slanting_obstacle_is_what_it_is_and_not_its_box():
    """A thin diagonal bar: its bounding box closes the room, the bar itself doesn't."""
    bar = box((-3000, -50, 0), (3000, 50, 3000))
    c = math.sqrt(0.5)
    turned = pr.solid((bar["tri"].reshape(-1, 3) @ np.array([[c, c, 0], [-c, c, 0], [0, 0, 1]])) + (3000, 0, 0), np.arange(36).reshape(-1, 3))
    line, _ = find((0, -1000, 1000), Y, (3000, 1500, 1000), -X, [FLOOR, turned])
    at = middle(line, DN100["radius"]) - (3000, 0, 0)
    assert (np.abs(at @ (-c, c, 0)) - 50 - DN100["od"] / 2).min() >= 25


def test_a_turned_nozzle_and_a_given_straight_out():
    c = math.sqrt(0.5)
    column = box((2800, -200, 0), (3200, 200, 3000))
    line, _ = find((0, 0, 1000), (c, c, 0), (6000, 0, 1000), -X, [FLOOR, column])
    assert clear(line, DN100, [column]) >= 25 and np.allclose((line[1] - line[0]) / np.linalg.norm(line[1] - line[0]), (c, c, 0))
    line, _ = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, column], out=(900.0, None))
    assert np.allclose(line[1], (900, 0, 1000))


def test_a_flange_at_the_end_gets_its_room():
    column = box((700, -200, 0), (900, 200, 3000))
    line, _ = find((0, 0, 1000), X, (6000, 0, 1000), -X, [FLOOR, column], hold=(52.0, 300.0))
    assert np.linalg.norm(line[1] - line[0]) >= 52 + DN100["radius"] and np.linalg.norm(line[-1] - line[-2]) >= 300 + DN100["radius"]


def test_an_end_outside_the_room_is_reached_quickly(monkeypatch):
    """The end lies behind a wall, so a hole is needed whatever the way: that must not make the search look everywhere else first.
    Counted in steps, not seconds: a busy PC takes as many."""
    steps = []
    monkeypatch.setattr(pr, "heapq", types.SimpleNamespace(heappush=heapq.heappush, heappop=lambda q: steps.append(1) or heapq.heappop(q)))
    room = [FLOOR, box((7800, 0, 0), (8000, 5000, 3000), host=True), box((0, 0, 0), (200, 5000, 3000), host=True),
            box((0, 0, 0), (8000, 200, 3000), host=True), box((0, 4800, 0), (8000, 5000, 3000), host=True)]
    pump = [box((4050 + 90 * i, 1270 + 20 * i, 60 * i), (5150 - 70 * i, 1730 - 20 * i, 60 * i + 60), near=0) for i in range(9)]
    column = box((6050, 1350, 0), (6350, 1650, 3000))
    zones = [box((4050, 1730, 20), (5150, 2530, 2000)), box((4050, 470, 20), (5150, 1270, 2000)), box((5150, 1270, 20), (5950, 1730, 2000))]
    more = [box((900 + 700 * i, 3000 + 130 * i, 100 * i), (1300 + 700 * i, 3400 + 130 * i, 900 + 150 * i)) for i in range(8)]
    line, moves = find((4300, 1500, 800), Z, (8200, 1500, 2600), -X, [*room, *pump, column, *zones, *more], hold=(52.0, 0.0), lo=(1500, -1000, 0), hi=(10700, 4000, 3000))
    assert line is not None and len(steps) < 8000  # 5,600; it takes 17,500 and finds nothing when nothing steers it towards the end
    assert clear(line, DN100, [column, *zones, *more]) >= 25 and len(moves) <= 4


def test_over_a_clear_floor_when_asked():
    """The shorter way past the column lies over a low machine: fine for the pipe, but nothing can stand under it there."""
    room = [FLOOR, box((3000, -600, 0), (4000, 400, 3000)), box((1500, 200, 0), (5500, 4000, 700))]
    ends = ((0, 0, 1000), X, (7000, 0, 1000), -X, room)
    assert find(*ends)[0][2][1] > 400
    line, _ = find(*ends, open_below=2.0)
    assert min(p[1] for p in line) < -600 and max(p[1] for p in line) < 1
