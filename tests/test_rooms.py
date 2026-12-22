"""Rooms found from the walls a plan cuts, and where their dimensions go (blender/rooms.py); the verifier's own way of
finding them (blender/drawcheck.py)."""
import math
import sys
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
    assert spans(rooms.dimension(HOUSE, DOORS, scale=100)) == [("x", 200, 4000), ("x", 4100, 9800), ("y", 200, 5800), ("y", 200, 5800)]


def test_an_open_doorway_joins_two_rooms():
    # without its door the inner wall's gap is open: one space, measured at its longest
    found = rooms.dimension(HOUSE, DOORS[:1], scale=100)
    assert spans(found) == [("x", 200, 9800), ("y", 200, 5800)]
    across = next(d for d in found if d["way"] == "x")
    assert 2000 < across["at"] < 2900  # through the gap, not through the wall


def test_a_gap_in_the_outside_wall_is_no_room():
    assert spans(rooms.dimension(HOUSE, DOORS[1:], scale=100)) == [("x", 200, 4000), ("y", 200, 5800)]


def test_an_l_shaped_room():
    walls = [rect(0, 0, 9000, 200), rect(8800, 200, 9000, 4000), rect(4000, 3800, 8800, 4000), rect(4000, 4000, 4200, 8000),
             rect(0, 7800, 4000, 8000), rect(0, 200, 200, 7800)]
    found = rooms.dimension(walls, [], scale=100)
    assert spans(found) == [("x", 200, 8800), ("y", 200, 7800)]
    assert next(d for d in found if d["way"] == "x")["at"] < 3800 and next(d for d in found if d["way"] == "y")["at"] < 4000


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
    assert sorted(d["mm"] for d in dims) == [3800, 5600, 5600, 5700]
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
