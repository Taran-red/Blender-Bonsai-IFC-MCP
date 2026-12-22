"""Railing geometry (blender/railings.py) and the verifier's own measuring of it (blender/railcheck.py). Pure numpy: the
pieces are turned into meshes here, so generator and checker meet without IFC or Blender."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import railcheck as rc  # noqa: E402
import railings  # noqa: E402
import shapes  # noqa: E402

STAIR = (3000, 280, 150, 1000)  # height, going, waist, width: 17 risers of 176.5
TURNS = {
    "straight": [],
    "straight on": [{"after": 9, "turn": "none"}],
    "short landing": [{"after": 9, "turn": "none", "length": 330}],
    "left": [{"after": 8, "turn": "left"}],
    "right": [{"after": 8, "turn": "right"}],
    "back left": [{"after": 9, "turn": "half_left", "gap": 200, "length": 1100}],
    "back right, no gap": [{"after": 9, "turn": "half_right"}],
    "two quarters": [{"after": 6, "turn": "left"}, {"after": 12, "turn": "left"}],
    "there and round": [{"after": 5, "turn": "right"}, {"after": 11, "turn": "half_left", "gap": 100}]}


def solid(piece):
    """A piece as a closed mesh: its side profile in columns between its corners, given a thickness."""
    p = piece["profile"]
    us = sorted({round(u, 6) for u, _ in p})

    def at(u, pick):
        z = [a[1] + (b[1] - a[1]) * (u - a[0]) / (b[0] - a[0]) for a, b in zip(p, p[1:] + p[:1])
             if abs(b[0] - a[0]) > 1e-6 and min(a[0], b[0]) - 1e-6 <= u <= max(a[0], b[0]) + 1e-6]
        return pick(z)
    low, high, n = [at(u, min) for u in us], [at(u, max) for u in us], len(us)
    (x, y), (dx, dy), half = piece["at"], piece["way"], piece["thick"] / 2
    v = [(x + dx * u - dy * s, y + dy * u + dx * s, z) for s in (-half, half) for zs in (low, high) for u, z in zip(us, zs)]
    quad = lambda a, b, c, d: [[a, b, c], [a, c, d]]  # noqa: E731
    f = []
    for i in range(n - 1):
        f += quad(i, i + 1, n + i + 1, n + i) + quad(2 * n + i, 2 * n + i + 1, 3 * n + i + 1, 3 * n + i)
        f += quad(i, i + 1, 2 * n + i + 1, 2 * n + i) + quad(n + i, n + i + 1, 3 * n + i + 1, 3 * n + i)
    for i in (0, n - 1):
        f += quad(i, n + i, 3 * n + i, 2 * n + i)
    return np.array(v, float), np.array(f)


def mesh(pieces):
    vs, fs, n = [], [], 0
    for v, f in map(solid, pieces):
        vs.append(v)
        fs.append(f + n)
        n += len(v)
    return np.vstack(vs), np.vstack(fs)


def on_stair(landings=(), side="left", height=1000, gap=100, stair=STAIR):
    h, going, waist, width = stair
    s = shapes.stair_flights(h, going, waist, width, landings)
    return mesh(railings.build(railings.beside(s, width, side), height, gap))


def check(m, landings=(), side="left", height=1000, gap=100, stair=STAIR):
    h, going, _, width = stair
    return rc.on_stair(*m, math.ceil(h / 180), h, going, width, landings, side, height, gap)


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("name", TURNS)
def test_a_railing_follows_every_stair(name, side):
    m = check(on_stair(TURNS[name], side), TURNS[name], side)
    assert m["problems"] == []
    assert m["height_mm"] == pytest.approx(1000, abs=1) and m["widest_gap_mm"] <= 100


def test_a_railing_stays_inside_the_stairs_edge():
    v, _ = on_stair()
    assert v[:, 1].max() == pytest.approx(475) and v[:, 1].min() == pytest.approx(425)
    assert v[:, 0].min() == pytest.approx(0) and v[:, 0].max() == pytest.approx(16 * 280)


@pytest.mark.parametrize("built,asked,says", [
    ({"height": 900}, {}, "900 mm above"),
    ({"gap": 150}, {}, "gap"),
    ({"stair": (3000, 280, 150, 900)}, {}, "no railing"),
    ({"side": "right"}, {}, "no railing"),
    ({"landings": TURNS["left"]}, {"landings": TURNS["right"]}, "no railing"),
    ({"stair": (2700, 280, 150, 1000)}, {}, "no railing")])
def test_wrong_railings_are_caught(built, asked, says):
    problems = check(on_stair(**built), **asked)["problems"]
    assert problems and any(says in p for p in problems), problems


def test_a_missing_baluster_or_post_is_caught():
    s = shapes.stair_flights(*STAIR[:3], STAIR[3])
    pieces = railings.build(railings.beside(s, 1000, "left"), 1000, 100)
    bars = [i for i, p in enumerate(pieces) if p["what"] == "baluster"]
    assert any("gap" in p for p in check(mesh([p for i, p in enumerate(pieces) if i != bars[7]]))["problems"])
    lifted = [{**p, "profile": [(u, z + 30 if z < 1000 else z) for u, z in p["profile"]]} if p["what"] == "post" else p for p in pieces]
    assert any("stand" in p for p in check(mesh(lifted))["problems"])


SQUARE = [(0, 0), (4000, 0), (4000, 1500), (0, 1500)]


@pytest.mark.parametrize("path,closed", [(SQUARE, True), (SQUARE, False), ([(0, 0), (3000, 1000)], False),
                                         ([(0, 0), (120, 0)], False), ([(0, 0), (2000, 0), (3000, 1700)], False)])
def test_a_railing_along_a_path(path, closed):
    m = mesh(railings.build(railings.along(path, closed), 1100, 100))
    got = rc.along_path(*m, path, closed, 1100, 100)
    assert got["problems"] == [] and got["height_mm"] == pytest.approx(1100, abs=1)
    if closed:
        assert any("no railing" in p for p in rc.along_path(*mesh(railings.build(railings.along(path, False), 1100, 100)),
                                                            path, True, 1100, 100)["problems"])


def test_posts_stand_on_something():
    floor = (np.array([[-100, -100, -200], [4100, -100, -200], [4100, 800, -200], [-100, 800, -200],
                       [-100, -100, 0], [4100, -100, 0], [4100, 800, 0], [-100, 800, 0]], float),
             np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]))
    m = mesh(railings.build(railings.along(SQUARE, True), 1100, 100))
    bare = rc.unsupported(*m, {"floor": floor})
    assert {(0, 1500), (1000, 1500), (2000, 1500), (3000, 1500), (4000, 1500)} <= set(bare)  # the posts over the hole
    assert len(bare) > 40 and all(y > 800 for _, y in bare)  # and the balusters
    low = mesh(railings.build(railings.along(SQUARE[:2], False), 1100, 100))
    assert rc.unsupported(*low, {"floor": floor}) == []


def test_pieces_do_not_run_into_each_other():
    """Everything is one element with one volume, so nothing may be counted twice."""
    s = shapes.stair_flights(*STAIR[:3], STAIR[3], TURNS["left"])
    pieces = railings.build(railings.beside(s, 1000, "left"), 1000, 100)
    boxes = [(solid(p)[0].min(0) + 0.01, solid(p)[0].max(0) - 0.01) for p in pieces if p["what"] in ("post", "baluster")]
    for i, (lo, hi) in enumerate(boxes):
        assert not any(np.all(lo < h) and np.all(l < hi) for l, h in boxes[i + 1:])


def test_length_is_measured_along_the_rail():
    s = shapes.stair_flights(*STAIR[:3], STAIR[3])
    runs = railings.beside(s, 1000, "left")
    r = 3000 / 17
    assert railings.length(runs) == pytest.approx(16 * math.hypot(280, r))
    assert railings.length(railings.along(SQUARE, True)) == pytest.approx(11000)


@pytest.mark.parametrize("path,closed,says", [
    ([(0, 0)], False, "two points"), ([(0, 0), (0, 40)], False, "too short"), ([(0, 0), (1000, 0)], True, "three points"),
    ([(0, 0), (1000, 0), (100, 100)], False, "sharp")])
def test_paths_that_cannot_be_built(path, closed, says):
    with pytest.raises(ValueError, match=says):
        railings.build(railings.along(path, closed), 1000, 100)


@pytest.mark.parametrize("height,gap,says", [(250, 100, "height"), (1000, 5, "gap")])
def test_sizes_that_cannot_be_built(height, gap, says):
    with pytest.raises(ValueError, match=says):
        railings.build(railings.along(SQUARE, False), height, gap)


def test_a_narrow_stair_has_no_room_for_one():
    s = shapes.stair_flights(3000, 280, 150, 120)
    with pytest.raises(ValueError, match="narrow"):
        railings.beside(s, 120, "left")


def test_its_length_is_measured_along_the_rail():
    for landings in ([], [{"after": 8, "turn": "left"}], [{"after": 8, "turn": "half_left"}]):
        s = shapes.stair_flights(3000, 280, 150, 1000, landings)
        where = railings.beside(s, 1000, "left")
        m = rc.on_stair(*mesh(railings.build(where, 1000, 100)), 17, 3000, 280, 1000, landings, "left", 1000, 100)
        assert m["length_mm"] == pytest.approx(railings.length(where), rel=0.02), landings
    where = railings.along([(0, 0), (3000, 0), (3000, 2000)])
    assert rc.along_path(*mesh(railings.build(where, 1000, 100)), [(0, 0), (3000, 0), (3000, 2000)], False, 1000, 100)["length_mm"] == pytest.approx(5000, abs=5)
