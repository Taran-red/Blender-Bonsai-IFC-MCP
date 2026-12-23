"""Pipes on plans: the dashed outline of what runs above the cut (pipeplan.py) and the verifier's own check of outlines and labels
(pipeplancheck.py). Plain geometry, no Blender."""
import sys
from pathlib import Path
from xml.dom import minidom

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("shapely")
import pipeplan as pp  # noqa: E402
import pipeplancheck as pk  # noqa: E402
from pipemesh import joined, tube  # noqa: E402

HIGH = tube((0, 0, 2500), (1, 0, 0), 4000, 114.3, 107.1)  # along X, above a cut at 1200
RISER = tube((4000, 0, 400), (0, 0, 1), 2000, 114.3, 107.1)
at50 = lambda q: np.array([100 + q[0] / 50, 80 - q[1] / 50])  # noqa: E731  (world mm -> paper mm at 1:50)


# ---- the outline

def test_the_outline_of_an_overhead_pipe_is_its_shadow():
    got = pp.overhead(*HIGH, 1200, 3000)
    assert np.allclose(got.bounds, (0, -57.15, 4000, 57.15), atol=0.5)
    assert got.area == pytest.approx(4000 * 114.3, rel=0.005) and len(got.interiors) == 0


@pytest.mark.parametrize("lo,hi", [(2700, 5000), (0, 2400)])
def test_what_is_below_the_cut_or_on_the_next_storey_is_left_out(lo, hi):
    assert pp.overhead(*HIGH, lo, hi).is_empty


def test_only_the_part_above_the_cut_counts():
    sloping = tube((0, 0, 200), (1, 0, 1), 3000, 114.3, 107.1)  # crosses the cut at x = 1000
    x0, _, x1, _ = pp.overhead(*sloping, 1200, 9000).bounds
    assert 900 < x0 < 1000 and x1 == pytest.approx(3000 / 2 ** 0.5 + 40.4, abs=1)


def test_an_open_end_that_faces_up_is_a_circle_not_a_ring():
    got = pp.piece(*RISER, 1200, 3000)
    assert len(got.interiors) == 0 and got.area == pytest.approx(np.pi * 57.15 ** 2, rel=0.01)
    ring = np.array([at50(c) for c in got.exterior.coords])
    assert pk.outline_problems([ring], [RISER], 1200, 3000, at50) == []
    through = tube((4000, 0, -500), (0, 0, 1), 9000, 114.3, 107.1)  # past both floors: the plan's cut shows it already
    assert pp.piece(*through, 1200, 3000).is_empty and pk.outline_problems([], [through], 1200, 3000, at50) == []


def test_a_loop_of_pipes_keeps_its_open_middle():
    loop = joined(HIGH, tube((0, 2000, 2500), (1, 0, 0), 4000, 114.3, 107.1), tube((0, -50, 2500), (0, 1, 0), 2100, 114.3, 107.1),
                  tube((4000, -50, 2500), (0, 1, 0), 2100, 114.3, 107.1))
    assert len(pp.overhead(*loop, 1200, 3000).interiors) == 1


def test_hairlines_between_triangles_are_not_drawn():
    import shapely
    gap = shapely.Polygon([(0, 0), (1000, 0), (1000, 100), (0, 100)], [[(400, 50), (600, 50), (600, 50.3), (400, 50.3)]])
    speck = shapely.Polygon([(2000, 0), (2000.4, 0), (2000.4, 0.4), (2000, 0.4)])
    got = pp.union([gap, speck])
    assert got.geom_type == "Polygon" and len(got.interiors) == 0 and got.area == pytest.approx(1e5, rel=0.001)
    opening = shapely.Polygon([(0, 0), (1000, 0), (1000, 100), (0, 100)], [[(400, 40), (420, 40), (420, 60), (400, 60)]])
    assert len(pp.union([opening]).interiors) == 1


# ---- where a label goes

def line(y, x0=0, x1=80, half=1.15):
    return {"text": f"P-{y:g} DN100", "straights": [((x0, y), (x1, y), half)], "spots": []}


def test_a_label_stands_along_its_pipe():
    got, = pp.place([line(40)], [], [], [])
    assert got["way"] == pytest.approx((1, 0)) and got["leader"] is None
    assert 1.15 < abs(got["at"][1] - 40) < 4 and 0 < got["at"][0] < 80


def test_a_label_on_a_pipe_going_up_the_sheet_reads_from_the_right():
    got, = pp.place([{"text": "P-1 DN50", "straights": [((30, 0), (30, 60), 0.6)], "spots": []}], [], [], [])
    assert got["way"] == pytest.approx((0, -1))


def test_labels_keep_off_walls_words_and_each_other():
    wall = [((0, 34), (80, 34)), ((80, 34), (80, 39)), ((80, 39), (0, 39)), ((0, 39), (0, 34))]
    word = [(20, 41), (60, 41), (60, 46), (20, 46)]
    a, b = pp.place([line(40), {**line(40), "text": "P-X DN100"}], [wall], [], [word])
    for t in (a, b):
        half = pp.wide(t["text"]) / 2
        assert not 33 < t["at"][1] < 40, "in the wall"
        assert t["at"][0] + half < 20 or t["at"][0] - half > 60 or t["at"][1] > 46, "over the word"
    assert abs(a["at"][0] - b["at"][0]) > 10 or abs(a["at"][1] - b["at"][1]) > 2


def test_a_riser_gets_its_label_on_a_line():
    got, = pp.place([{"text": "P-7 DN100", "straights": [], "spots": [((50, 50), 1.15)]}], [], [], [])
    assert np.linalg.norm(np.subtract(got["leader"][1], (50, 50))) <= 1.3


def test_words_keep_off_the_line_of_another_label():
    import shapely
    riser = {"text": "P-7 DN100", "straights": [], "spots": [((50, 50), 1.15)]}
    leader = shapely.LineString(pp.place([riser], [], [], [])[0]["leader"])
    x, y = np.array(leader.interpolate(0.5, normalized=True).coords[0])
    beside = {"text": "P-8 DN100", "straights": [((x + 2.55, y - 9), (x + 2.55, y + 9), 1.15)], "spots": []}  # its best place is on that line
    _, got = pp.place([riser, beside], [], [], [])
    assert not shapely.Polygon(pp._box(np.array(got["at"]), pp.wide(got["text"]) / 2, np.array(got["way"]))).intersects(leader)


def test_a_leader_ends_clear_of_a_wall():
    import shapely
    block = lambda x0, y0, x1, y1: [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]  # noqa: E731
    wall, tank = block(4, -10, 8, 90), block(16, 28, 40, 52)
    stub = {"text": "P-100 DN50", "straights": [((0.2, 40), (16, 40), 0.6)], "spots": []}  # out of a tank and through the wall
    got, = pp.place([stub], [wall, tank], [((0, 39.4), (16, 39.4)), ((0, 40.6), (16, 40.6))], [])
    for solid in (wall, tank):
        assert got["leader"] and shapely.LineString(got["leader"]).distance(shapely.Polygon([a for a, _ in solid])) >= 0.8


def test_every_pipe_in_a_tight_rack_gets_its_name():
    at100 = lambda q: np.array([100 + q[0] / 100, 80 - q[1] / 100])  # noqa: E731
    rack = [tube((0, 200 * i, 2500), (1, 0, 0), 2500, 114.3, 107.1) for i in range(10)]
    runs = [{"text": f"P-{100 + i} DN100", "parts": [(*m, True)]} for i, m in enumerate(rack)]
    wall = [((4, 60), (200, 60)), ((200, 60), (200, 63)), ((200, 63), (4, 63)), ((4, 63), (4, 60))]
    drawn = [(at100((0, 200 * i + s * 57)), at100((2500, 200 * i + s * 57))) for i in range(10) for s in (-1, 1)]
    got = pp.place([{"text": r["text"], **pp.places_for(r, 0, 3000, at100)} for r in runs], [wall], drawn, [])
    assert all(got)
    read_back = [{"text": g["text"], "box": (np.array(g["at"]), 5.0, 0.75, np.array(g["way"])),
                  "points_at": g["leader"] and np.array(g["leader"][1])} for g in got]
    wanted = {str(i): {"text": r["text"], "meshes": [m], "wanted": True} for i, (r, m) in enumerate(zip(runs, rack))}
    assert pk.label_problems(read_back, wanted, 0, 3000, at100, []) == []


# ---- the check

def rectangle(x0, y0, x1, y1):
    return np.array([at50(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))])


RIGHT = [rectangle(0, -57.15, 4000, 57.15)]


def test_the_check_accepts_the_right_outline():
    assert pk.outline_problems(RIGHT, [HIGH], 1200, 3000, at50) == []


@pytest.mark.parametrize("wrong,says", [([rectangle(0, 0, 4000, 114.3)], "wrong place"), ([rectangle(0, -57.15, 3000, 57.15)], "misses"),
                                        ([rectangle(0, -57.15, 5000, 57.15)], "wrong place"), ([], "isn't drawn")])
def test_the_check_names_a_wrong_outline(wrong, says):
    got = pk.outline_problems(wrong, [HIGH], 1200, 3000, at50)
    assert got and says in " ".join(got)


def test_the_check_wants_nothing_for_pipes_below_the_cut():
    assert pk.outline_problems([], [HIGH], 2700, 5000, at50) == []
    assert pk.outline_problems(RIGHT, [HIGH], 2700, 5000, at50)


def said(text, x, y, leader=None):
    return {"text": text, "box": (np.array([x, y], float), 6.0, 0.8, np.array([1.0, 0.0])), "points_at": None if leader is None else np.array(leader, float)}


RUNS = {"a": {"text": "P-1 DN100", "meshes": [HIGH], "wanted": True},
        "b": {"text": "P-2 DN100", "meshes": [tube((0, 1000, 500), (1, 0, 0), 4000, 114.3, 107.1)], "wanted": True}}
GOOD = [said("P-1 DN100", 140, 82.5), said("P-2 DN100", 140, 57)]


def labels(found, words=()):
    return pk.label_problems(found, RUNS, 0, 3000, at50, list(words))


def test_the_check_accepts_labels_beside_their_pipes():
    assert labels(GOOD) == []
    assert labels([said("P-1 DN100", 140, 95, (140, 81)), GOOD[1]]) == []


@pytest.mark.parametrize("found,says", [
    (GOOD[:1], "no label at P-2"), ([said("P-2 DN100", 140, 82.5), said("P-1 DN100", 140, 57)], "stands beside"),
    ([said("P-1 DN80", 140, 82.5), GOOD[1]], "P-1 DN80"), ([said("P-1 DN100", 140, 100), GOOD[1]], "stands beside nothing"),
    ([*GOOD, said("P-2 DN100", 141, 57.5)], "over each other"), ([said("P-1 DN100", 140, 95, (140, 90)), GOOD[1]], "stands beside nothing")])
def test_the_check_names_a_wrong_label(found, says):
    assert says in " ".join(labels(found))


def test_the_check_sees_a_label_over_a_number():
    assert "over a number" in " ".join(labels(GOOD, [(np.array([142.0, 82.0]), 3.0, 0.8, np.array([0.0, 1.0]))]))


def test_a_label_whose_pipe_is_hidden_is_noticed():
    drawn = [(at50((0, y)), at50((4000, y))) for y in (-57.15, 57.15)]
    assert pk.pointing_at_nothing(GOOD[:1], RUNS, 0, 3000, at50, drawn) == []
    assert pk.pointing_at_nothing(GOOD, RUNS, 0, 3000, at50, drawn) == ["P-2 DN100"]
    assert pk.pointing_at_nothing(GOOD[:1], RUNS, 0, 3000, at50, []) == ["P-1 DN100"]


def test_the_check_reads_what_the_generator_writes():
    doc = minidom.parseString("<svg/>")
    placed = [{"text": "P-1 DN100", "guid": "a", "at": (30.0, 20.0), "way": (0.0, -1.0), "leader": ((31.0, 20.0), (35.0, 20.0))}]
    doc.documentElement.appendChild(pp.drawn(doc, {"a": pp.overhead(*HIGH, 1200, 3000)}, at50))
    doc.documentElement.appendChild(pp.labels(doc, placed))
    outlines, found = pk.read(doc.documentElement)
    assert pk.outline_problems(outlines["a"], [HIGH], 1200, 3000, at50) == []
    middle, half, high, way = found[0]["box"]
    assert found[0]["text"] == "P-1 DN100" and np.allclose(middle, (30, 20), atol=0.1) and np.allclose(way, (0, -1), atol=1e-6)
    dot, = doc.getElementsByTagName("circle")
    assert (dot.getAttribute("cx"), dot.getAttribute("cy")) == ("35.000", "20.000")
    assert np.allclose(found[0]["points_at"], (35, 20)) and 4 < half < 8
