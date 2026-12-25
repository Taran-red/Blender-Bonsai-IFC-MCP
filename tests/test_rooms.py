"""Rooms found from the walls a plan cuts, and where their dimensions go (blender/rooms.py); the verifier's own way of
finding them (blender/drawcheck.py)."""
import math
import random
import sys
import time
from xml.dom import minidom

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "tests")]
import dimensions as dim  # noqa: E402
import drawcheck as dc  # noqa: E402
import rooms  # noqa: E402


def edges(*points):
    return [(*a, *b) for a, b in zip(points, points[1:] + points[:1])]


def rect(x0, y0, x1, y1):
    return edges((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def door(x0, y0, x1, y1):
    return {"edges": rect(x0, y0, x1, y1), "true": True}


# 10 x 6 m of 200 mm walls, split by a 100 mm wall at x = 4000 with a door in it; a front door at x = 6000
HOUSE = [rect(0, 0, 6000, 200) + rect(7000, 0, 10000, 200), rect(9800, 200, 10000, 6000), rect(0, 5800, 9800, 6000), rect(0, 200, 200, 5800),
         rect(4000, 200, 4100, 2000) + rect(4000, 2900, 4100, 5800)]
DOORS = [door(6000, 0, 7000, 200), door(4000, 2000, 4100, 2900)]


def spans(found):
    return sorted((d["way"], round(d["a"]), round(d["b"])) for d in found)


def test_each_room_is_measured_both_ways():
    assert spans(rooms.dimension(HOUSE, DOORS, scale=100)) == [
        ("x", 200, 4000), ("x", 4100, 9800), ("y", 200, 2000), ("y", 200, 5800), ("y", 200, 5800), ("y", 2000, 2900)]


def test_an_open_doorway_joins_two_rooms():
    # without its door the inner wall's gap is open: one space, measured through the gap and either side of it
    found = rooms.dimension(HOUSE, DOORS[:1], scale=100)
    assert spans(found) == [("x", 200, 4000), ("x", 200, 9800), ("x", 4100, 9800), ("y", 200, 5800)]
    across = next(d for d in found if d["b"] - d["a"] == 9600)
    assert 2000 < across["at"] < 2900  # through the gap, not through the wall


def test_a_gap_in_the_outside_wall_is_no_room():
    assert spans(rooms.dimension(HOUSE, DOORS[1:], scale=100)) == [("x", 200, 4000), ("y", 200, 5800)]


def test_an_l_shaped_room():
    walls = [rect(0, 0, 9000, 200), rect(8800, 200, 9000, 4000), rect(4000, 3800, 8800, 4000), rect(4000, 4000, 4200, 8000),
             rect(0, 7800, 4000, 8000), rect(0, 200, 200, 7800)]
    found = rooms.dimension(walls, [], scale=100)
    assert spans(found) == [("x", 200, 4000), ("x", 200, 8800), ("y", 200, 3800), ("y", 200, 7800)]  # both arms, both ways
    at = {(d["way"], round(d["b"])): d["at"] for d in found}
    assert at["x", 8800] < 3800 < at["x", 4000] and at["y", 7800] < 4000 < at["y", 3800]
    dims, cut = dc.dims(plan(found)), cut_edges(walls)
    assert dc.room_problems(dims, cut, [], [(1, 0), (0, -1)], 100, []) == (1, [])
    for size in (3600, 3800, 7600, 8600):
        wrong = dc.room_problems([d for d in dims if d["mm"] != size], cut, [], [(1, 0), (0, -1)], 100, [])[1]
        assert len(wrong) == 1 and str(size) in wrong[0]


def test_two_arms_of_the_same_size_are_both_measured():
    u = [rect(0, 0, 9000, 200), rect(8800, 200, 9000, 6000), rect(6000, 5800, 8800, 6000), rect(6000, 2500, 6200, 5800),
         rect(2800, 2300, 6200, 2500), rect(2800, 2500, 3000, 5800), rect(0, 5800, 3000, 6000), rect(0, 200, 200, 5800)]
    found = rooms.dimension(u, [], scale=100)
    assert spans(found) == [("x", 200, 2800), ("x", 200, 8800), ("x", 6200, 8800), ("y", 200, 2300), ("y", 200, 5800)]
    dims = dc.dims(plan(found))
    assert dc.room_problems(dims, cut_edges(u), [], [(1, 0), (0, -1)], 100, []) == (1, [])
    one = next(d for d in dims if d["mm"] == 2600)
    wrong = dc.room_problems([d for d in dims if d is not one], cut_edges(u), [], [(1, 0), (0, -1)], 100, [])[1]
    assert len(wrong) == 1 and "2600" in wrong[0]


def test_a_narrow_nook_gets_no_size_of_its_own():
    nook = [rect(0, 0, 6000, 200), rect(5800, 200, 6000, 4000), rect(0, 3800, 5800, 4000), rect(0, 200, 200, 3800), rect(200, 200, 500, 500)]
    assert spans(rooms.dimension(nook, [], scale=100)) == [("x", 200, 5800), ("y", 200, 3800)]


# ---- doors in inner walls

def chain(found, way="y"):
    return [d for d in found if d["way"] == way and not (d["a"] == 200 and d["b"] == 5800)]


def test_an_inner_door_is_placed_from_the_nearer_corner():
    found = chain(rooms.dimension(HOUSE, DOORS, scale=100))
    assert spans(found) == [("y", 200, 2000), ("y", 2000, 2900)] and len({d["at"] for d in found}) == 1
    at = found[0]["at"]
    assert 3000 <= at <= 3700 or 4400 <= at <= 5100  # beside its wall, off its face


@pytest.mark.parametrize("swing,left_room", [([(4100, 2900, 5000, 2900), (5000, 2900, 4100, 2000)], True),
                                             ([(4000, 2900, 3100, 2900), (3100, 2900, 4000, 2000)], False)])
def test_its_dimension_is_on_the_side_it_does_not_open_into(swing, left_room):
    found = chain(rooms.dimension(HOUSE, DOORS, lines=swing, scale=100))
    assert spans(found) == [("y", 200, 2000), ("y", 2000, 2900)] and (found[0]["at"] < 4000) == left_room


CORRIDOR = [rect(0, 0, 12000, 200), rect(11800, 200, 12000, 7000), rect(0, 6800, 11800, 7000), rect(0, 200, 200, 6800),
            rect(200, 2000, 1000, 2100) + rect(1900, 2000, 5000, 2100) + rect(5900, 2000, 11800, 2100), rect(3900, 2100, 4000, 6800)]
ALONG = [door(1000, 2000, 1900, 2100), door(5000, 2000, 5900, 2100)]


def test_doors_along_a_corridor_share_one_row():
    found = [d for d in rooms.dimension(CORRIDOR, ALONG, scale=100) if d["way"] == "x" and d["at"] < 2000 and d["b"] - d["a"] < 11000]
    assert spans(found) == [("x", 200, 1000), ("x", 1000, 1900), ("x", 1900, 5000), ("x", 5000, 5900)] and len({d["at"] for d in found}) == 1


def test_a_short_piece_has_its_number_clear_of_wall_and_neighbours():
    walls = HOUSE[:-1] + [rect(4000, 200, 4100, 300) + rect(4000, 1200, 4100, 5800)]
    found = rooms.dimension(walls, [DOORS[0], door(4000, 300, 4100, 1200)], scale=100)
    assert ("y", 200, 300) in spans(found) and ("y", 300, 1200) in spans(found)
    for i, d in enumerate(found):
        assert not any(rooms._meets(e, d["box"]) for w in walls for e in w)
        assert not any(overlap(d["box"], o["box"]) for o in found[i + 1:])
    dims = dc.dims(plan(found))
    assert dc.dim_problems(dims, 100, {}) == [] or all("over each other" not in p for p in dc.dim_problems(dims, 100, {}))
    holes = cut_edges([rect(6000, 0, 7000, 200), rect(4000, 300, 4100, 1200)])
    assert dc.room_problems(dims, cut_edges(walls), holes, [(1, 0), (0, -1)], 100, []) == (2, [])


def test_an_inner_door_without_its_place_is_caught():
    dims = dc.dims(plan(rooms.dimension(HOUSE, DOORS, scale=100)))
    walls, holes = cut_edges(HOUSE), cut_edges([d["edges"] for d in DOORS])
    assert dc.room_problems(dims, walls, holes, [(1, 0), (0, -1)], 100, []) == (2, [])
    for gone, says in ((900, "900"), (1800, "where")):
        wrong = dc.room_problems([d for d in dims if d["mm"] != gone], walls, holes, [(1, 0), (0, -1)], 100, [])[1]
        assert len(wrong) == 1 and "door" in wrong[0] and says in wrong[0], wrong


def test_a_door_between_two_shallow_spaces_is_let_off():
    tight = [rect(0, 0, 6000, 100), rect(5900, 100, 6000, 2000), rect(0, 1900, 5900, 2000), rect(0, 100, 100, 1900),
             rect(100, 950, 2000, 1050) + rect(2900, 950, 5900, 1050)]
    hole = door(2000, 950, 2900, 1050)
    dims = dc.dims(plan(rooms.dimension(tight, [hole], scale=100)))
    assert dc.room_problems(dims, cut_edges(tight), cut_edges([hole["edges"]]), [(1, 0), (0, -1)], 100, [])[1] == []


def test_nothing_is_measured_to_a_curved_wall():
    bow = [(3000 + 2000 * math.sin(math.radians(a)), 3000 - 2800 * math.cos(math.radians(a))) for a in range(0, 181, 5)]
    walls = [rect(0, 0, 3000, 200), rect(0, 5800, 3000, 6000), rect(0, 200, 200, 5800),
             edges(*bow, *[(x + 200, y) for x, y in bow[::-1]])]
    assert [d["way"] for d in rooms.dimension(walls, [], scale=100)] == ["y"]


def test_a_free_column_is_kept_clear_of():
    column = rect(6900, 2900, 7100, 3100)
    for d in rooms.dimension(HOUSE, DOORS, columns=[column], scale=100):
        if d["a"] > 4000 or d["way"] == "y" and d["at"] > 4100:
            assert not 2900 < d["at"] < 3100 if d["way"] == "x" else not 6900 < d["at"] < 7100


def overlap(p, q):
    return p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]


def test_numbers_stay_off_labels_doors_and_each_other():
    label = (6000, 2600, 7900, 3400)
    swing = [(4100, 2900, 5000, 2900), (5000, 2900, 4100, 2000)]
    found = [d for d in rooms.dimension(HOUSE, DOORS, texts=[label], lines=swing, scale=100) if d["a"] > 4000 or d["at"] > 4100]
    x, y = (next(d for d in found if d["way"] == w) for w in "xy")
    assert not overlap(x["box"], label) and not overlap(y["box"], label) and not overlap(x["box"], y["box"])
    assert not (label[1] < x["at"] < label[3]) and not (label[0] < y["at"] < label[2])
    assert not (x["box"][0] < y["at"] < x["box"][2]) and not (y["box"][1] < x["at"] < y["box"][3])


def test_a_space_too_small_for_its_number_is_left_out():
    duct = [rect(0, 0, 3000, 100), rect(0, 600, 3000, 700), rect(0, 100, 100, 600), rect(2900, 100, 3000, 600)]
    assert rooms.dimension(duct, [], scale=100) == []  # 5 mm of paper: a line and its number would sit on the walls
    assert spans(rooms.dimension(duct, [], scale=20)) == [("x", 100, 2900), ("y", 100, 600)]


# ---- drawn, then read back

def plan(found, scale=100, turn=0.0):
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    g = dim.group(doc)
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dim.inside(doc, g, found, (20, 200), (c, -s), (-s, -c), scale)
    doc.documentElement.appendChild(g)
    return minidom.parseString(doc.toxml()).documentElement


def cut_edges(walls, scale=100, turn=0.0):
    """Walls as the verifier has them: pieces of outline on the paper."""
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    at = lambda x, y: (20 + (x * c - y * s) / scale, 200 - (x * s + y * c) / scale)  # noqa: E731
    return [np.array([(at(*e[:2]), at(*e[2:])) for e in w]) for w in walls]


@pytest.mark.parametrize("turn", [0.0, 25.0, -40.0])
def test_room_dimensions_read_back(turn):
    found = rooms.dimension(HOUSE, DOORS, scale=100)
    root = plan(found, turn=turn)
    dims = dc.dims(root)
    assert sorted(d["mm"] for d in dims) == [900, 1800, 3800, 5600, 5600, 5700]
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    walls, holes = cut_edges(HOUSE, turn=turn), cut_edges([d["edges"] for d in DOORS], turn=turn)
    ways = [(c, -s), (-s, -c)]
    assert dc.room_problems(dims, walls, holes, ways, 100, []) == (2, [])
    wrong = dc.room_problems([d for d in dims if d["mm"] != 3800], walls, holes, ways, 100, [])[1]
    assert len(wrong) == 1 and "3800" in wrong[0]


def test_a_dimension_through_a_wall_is_caught():
    root = plan([{"way": "x", "a": 200, "b": 9800, "at": 1000, "mid": 5000, "box": (0, 0, 0, 0)}])
    _, wrong = dc.room_problems(dc.dims(root), cut_edges(HOUSE), cut_edges([d["edges"] for d in DOORS]), [(1, 0), (0, -1)], 100, [])
    assert any("through a wall" in w for w in wrong)


def test_a_number_over_a_label_is_caught():
    root = plan([{"way": "x", "a": 4100, "b": 9800, "at": 3000, "mid": 7000, "box": (0, 0, 0, 0)}])
    label = (np.array([20 + 70.0, 200 - 31.0]), 6.0, 3.0, np.array([1.0, 0.0]))
    _, wrong = dc.room_problems(dc.dims(root), cut_edges(HOUSE), cut_edges([d["edges"] for d in DOORS]), [(1, 0), (0, -1)], 100, [label])
    assert any("label" in w for w in wrong)


# a hall with a door at each end: only slivers beside the doors run from wall to wall
HALL = [rect(0, 0, 7000, 100), rect(0, 1300, 7000, 1400), rect(0, 100, 100, 250) + rect(0, 1150, 100, 1300),
        rect(6900, 100, 7000, 250) + rect(6900, 1150, 7000, 1300)]
ENDS = [door(0, 250, 100, 1150), door(6900, 250, 7000, 1150)]


def test_a_line_keeps_off_the_walls_beside_it():
    found = rooms.dimension(HALL, ENDS, scale=50)
    assert spans(found) == [("x", 100, 6900), ("y", 100, 1300)]
    assert 250 < next(d for d in found if d["way"] == "x")["at"] < 1150  # across the doorways, where it can be seen


def test_a_line_along_a_wall_is_caught():
    walls, holes = cut_edges(HALL), cut_edges([d["edges"] for d in ENDS])
    for at, bad in ((130, True), (700, False)):
        root = plan([{"way": "x", "a": 100, "b": 6900, "at": at, "mid": 3000, "box": (0, 0, 0, 0)}])
        _, wrong = dc.room_problems(dc.dims(root), walls, holes, [(1, 0), (0, -1)], 100, [])
        assert any("along a wall" in w for w in wrong) == bad


def test_what_a_plan_shows_beyond_its_cut_is_kept_clear_of_too():
    # the engine puts what lies beyond the cut (a stair's treads) in a group with no element of its own
    view = minidom.parseString('<g class="IfcBuildingStorey"><g class="IfcDoor" ifc:guid="d" xmlns:ifc="x"><path d="M0,0 L1,0"/></g>'
                               '<g class="IfcWall" ifc:guid="w" xmlns:ifc="x"><path d="M5,5 L6,5"/></g>'
                               '<g class="projection"><path d="M2,2 L3,2 L3,4"/></g></g>').documentElement
    texts, lines = dim._on_plan(view, lambda x, y: (x, y))
    assert texts == [] and sorted(lines) == [(0, 0, 1, 0), (2, 2, 3, 2), (3, 2, 3, 4)]


def test_a_floor_of_many_rooms_is_quick():
    import time
    walls = [rect(0, i * 4000, 60000, i * 4000 + 100) for i in range(11)]
    walls += [rect(i * 6000, j * 4000 + 100, i * 6000 + 100, j * 4000 + 4000) for i in range(11) for j in range(10)]
    began = time.monotonic()
    found = rooms.dimension(walls, [], scale=100)
    assert len(found) == 200
    assert dc.room_problems(dc.dims(plan(found)), cut_edges(walls), [], [(1, 0), (0, -1)], 100, []) == (100, [])
    assert time.monotonic() - began < 12  # about 3 s here; it was 30


@pytest.mark.parametrize("stair", [(200, 1700, 3000, 1900), (200, 1500, 3000, 1800), (4100, 1650, 7000, 4000)])
def test_a_line_does_not_run_along_the_edge_of_what_is_drawn(stair):
    found = rooms.dimension(HOUSE, DOORS, lines=rect(*stair), scale=100)
    for d in found:
        k = 1 if d["way"] == "x" else 0  # across the line
        if stair[3 - k] - stair[1 - k] < 500:
            continue  # too short an edge to hide a line
        if d["a"] < stair[3 - k] - 200 and d["b"] > stair[1 - k] + 200:
            assert min(abs(d["at"] - stair[k]), abs(d["at"] - stair[k + 2])) >= 140, d


def test_many_segments_at_once_meet_what_each_one_meets():
    rng = random.Random(3)
    spot = lambda: rng.choice((0.0, 100.0, 250.0, rng.uniform(-400, 400)))
    lines = [(spot(), spot(), spot(), spot()) for _ in range(3000)] + [(0.0, 0.0, 0.0, 0.0), (100.0, -5.0, 100.0, 5.0)]
    many = rooms.Segments(lines)
    for _ in range(60):
        x, y = spot(), spot()
        box, line = (x, y, x + rng.uniform(0, 300), y + rng.uniform(0, 300)), (x, y, x + 200, y) if rng.random() < .5 else (x, y, x, y + 200)
        assert list(many.meet(box)) == [rooms._meets(e, box) for e in lines]
        assert list(many.boxes_met(line)) == [rooms._meets(line, (min(e[0], e[2]), min(e[1], e[3]), max(e[0], e[2]), max(e[1], e[3]))) for e in lines]
        for k in (0, 1):
            assert many.hide(line, k, 40.0) == rooms._hidden(line, k, lines, 40.0)
    assert not len(rooms.Segments([]).meet((0, 0, 1, 1))) and not rooms.Segments([]).hide((0, 0, 1, 0), 0, 5)


def test_a_finely_drawn_plan_is_dimensioned_quickly():
    """A STEP part with curved faces draws thousands of short lines in one place on a plan."""
    rng = random.Random(5)
    drawn = [(x, y, x + 9, y + 5) for x, y in ((rng.uniform(8600, 9500), rng.uniform(4700, 5500)) for _ in range(12000))]
    start = time.process_time()
    found = rooms.dimension(HOUSE, DOORS, lines=drawn, scale=50)
    took = time.process_time() - start
    assert spans(found) == spans(rooms.dimension(HOUSE, DOORS, scale=50))
    assert took < 1.5  # 0.2 s here; it was 9


def test_dimension_lines_in_a_narrow_hall_stay_apart():
    """A 1.2 m hall at 1:100 is 12 mm of paper, with doors on both sides: two rows and the hall's own length don't fit."""
    walls = [rect(0, 0, 12000, 250), rect(0, 7750, 12000, 8000), rect(0, 0, 250, 8000), rect(11750, 0, 12000, 8000), rect(5250, 250, 5350, 7750),
             rect(5350, 2650, 11750, 2750), rect(5350, 3950, 11750, 4050), rect(7250, 250, 7350, 2650), rect(8350, 4050, 8450, 7750)]
    holes = [door(5650, 3950, 6550, 4050), door(9050, 3950, 9950, 4050), door(5650, 2650, 6450, 2750), door(7950, 2650, 8850, 2750), door(5250, 2900, 5350, 3800)]
    swings = [(x, y, x + w * (1 - np.cos(a)), y + out * w * np.sin(a)) for x, y, w, out in ((5650, 4050, 900, 1), (9050, 4050, 900, 1), (5650, 2650, 800, -1), (7950, 2650, 900, -1)) for a in np.linspace(0.1, 1.5, 9)]
    found = rooms.dimension(walls, holes, lines=swings, scale=100)
    close = [(round(p["b"] - p["a"]), round(q["b"] - q["a"]), round(abs(p["at"] - q["at"]))) for i, p in enumerate(found) for q in found[:i]
             if p["way"] == q["way"] and abs(p["at"] - q["at"]) < 200 and min(p["b"], q["b"]) - max(p["a"], q["a"]) > 100]
    assert close == []
    lengths = [round(d["b"] - d["a"]) for d in found if d["way"] == "x"]
    assert 6400 in lengths and lengths.count(900) == 3  # the hall's own length, and each door of 900
