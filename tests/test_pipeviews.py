"""Names of pipes and valves on elevations and sections: what a view shows of them (pipeviews.py), where the names go, and the verifier's
own picture of the view (pipeplancheck.py). Plain geometry, no Blender. A view looks down its third axis: right, up, towards the viewer."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("shapely")
import pipeplan as pp  # noqa: E402
import pipeplancheck as pk  # noqa: E402
import pipeviews as pv  # noqa: E402
from pipemesh import tube  # noqa: E402

PIPE = tube((0, 1000, -2000), (1, 0, 0), 4000, 114.3, 107.1)  # across the view, 2 m behind its plane
END_ON = tube((500, 2000, -3000), (0, 0, 1), 1000, 114.3, 107.1)
at50 = lambda q: np.array([100 + q[0] / 50, 80 - q[1] / 50])  # noqa: E731


def box(x0, y0, z0, x1, y1, z1):
    v = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], float)
    return v, np.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])


def line(mesh, straight=True):
    return {"guid": "a", "text": "P-1 DN100", "parts": [(*mesh, straight)], "ids": ["pipe"], "valves": []}


def shown(mesh, *others, hi=0.0, straight=True):
    blockers = pv.Blockers([("pipe", *mesh), *((f"other {i}", *o) for i, o in enumerate(others))])
    return pv.places(line(mesh, straight), blockers, at50, hi)


# ---- what a view shows

def test_a_pipe_in_plain_view_can_be_named_all_along():
    (a, b, half), = shown(PIPE)["straights"]
    assert {round(a[0]), round(b[0])} == {100, 180} and half == pytest.approx(1.143, abs=0.02)


def test_only_what_shows_beside_a_tank_can_be_named():
    got = sorted(sorted((a[0], b[0])) for a, b, _ in shown(PIPE, box(1000, 0, -1000, 2500, 2000, -500))["straights"])
    assert np.allclose(got, [(100, 120), (150, 180)], atol=0.6)


def test_a_pipe_behind_a_wall_has_no_place_for_a_name():
    assert shown(PIPE, box(-500, 0, -1000, 5000, 3000, -800)) == {"straights": [], "spots": []}


def test_what_a_section_cuts_away_hides_nothing():
    wall = box(-500, 0, 800, 5000, 3000, 1000)
    assert len(shown(PIPE, wall)["straights"]) == 1
    assert shown(PIPE, wall, hi=np.inf) == {"straights": [], "spots": []}, "an elevation cuts nothing away"


def test_a_pipe_in_front_of_the_section_isn_t_there():
    assert shown((PIPE[0] + (0, 0, 4000), PIPE[1])) == {"straights": [], "spots": []}


def test_a_pipe_that_the_section_cuts_lengthwise_shows():
    assert len(shown((PIPE[0] + (0, 0, 2000), PIPE[1]))["straights"]) == 1


def test_a_pipe_seen_on_its_end_is_a_spot():
    got = shown(END_ON)
    (at, half), = got["spots"]
    assert np.allclose(at, (110, 40), atol=0.1) and not got["straights"]


def test_a_line_of_which_only_a_bend_shows_can_be_named_there():
    got = shown(PIPE, box(300, 0, -1000, 5000, 3000, -800), straight=False)
    (at, _), = got["spots"]
    assert 100 <= at[0] <= 106


def test_a_valve_s_place_is_what_shows_of_it():
    valve = box(0, 0, -2000, 300, 300, -1800)
    see = lambda *others: pv.box_of("v", valve, pv.Blockers([("v", *valve), *others]), at50, 0.0)  # noqa: E731
    box_, on = see()
    assert np.allclose(box_, (100, 74, 106, 80), atol=0.01) and 100 <= on[0] <= 106 and 74 <= on[1] <= 80
    assert see(("wall", *box(-100, -100, -1000, 400, 400, -900))) is None


# ---- where a valve's name goes

def valve(name, x0, y0, x1, y1):
    return {"text": name, "line": "a", "straights": [], "spots": [], "boxes": [(x0, y0, x1, y1)]}


def test_a_valve_s_name_stands_right_beside_it_and_level():
    got, = pp.place([valve("V-1", 40, 40, 46, 44)], [], [], [])
    assert got["leader"] is None and got["way"] == pytest.approx((1, 0))
    dx = max(40 - got["at"][0], got["at"][0] - 46, 0) - pp.wide("V-1") / 2
    dy = max(40 - got["at"][1], got["at"][1] - 44, 0) - pp.HIGH
    assert max(dx, dy) == pytest.approx(pp.GAP, abs=0.8)


def test_the_names_of_two_valves_on_a_riser_can_t_be_mixed_up():
    boxes = [(40, 40, 46, 44), (40, 45.5, 46, 49.5)]
    got = pp.place([valve(f"V-{i}", *b) for i, b in enumerate(boxes)], [], [((43, 0), (43, 40)), ((43, 49.5), (43, 90))], [])
    away = lambda at, b: np.hypot(max(b[0] - at[0], at[0] - b[2], 0), max(b[1] - at[1], at[1] - b[3], 0))  # noqa: E731
    for i, t in enumerate(got):
        assert t["leader"] or away(t["at"], boxes[i]) + 0.2 < away(t["at"], boxes[1 - i])


# ---- the check's own picture

def picture(*others, hi=0.0):
    return pk.sight({"pipe": PIPE, **{f"other {i}": o for i, o in enumerate(others)}}, at50, hi)


def test_the_check_sees_what_is_in_front():
    whole, part = picture(), picture(box(1000, 0, -1000, 2500, 2000, -500))
    assert np.allclose(np.concatenate([whole["pipe"].min((0, 1)), whole["pipe"].max((0, 1))]), (100, 58.86, 180, 61.14), atol=0.2)
    assert pk.area(part["pipe"]) == pytest.approx(pk.area(whole["pipe"]) * 50 / 80, rel=0.02)
    assert "pipe" not in picture(box(-500, 0, -1000, 5000, 3000, -800))
    assert "pipe" in picture(box(-500, 0, 800, 5000, 3000, 1000)) and "pipe" not in picture(box(-500, 0, 800, 5000, 3000, 1000), hi=np.inf)


def said(text, x, y, leader=None):
    return {"text": text, "box": (np.array([x, y], float), 6.0, 0.8, np.array([1.0, 0.0])), "points_at": None if leader is None else np.array(leader, float)}


def wrong(found, *others):
    seen = picture(*others)
    return " ".join(pk.label_problems(found, {"a": {"text": "P-1 DN100", "seen": seen.get("pipe"), "wanted": "pipe" in seen}}, None, None, None, []))


def test_the_check_of_names_in_a_view():
    tank = box(1000, 0, -1000, 2500, 2000, -500)
    assert wrong([said("P-1 DN100", 140, 57)]) == "" and wrong([said("P-1 DN100", 165, 57)], tank) == ""
    assert "no label at P-1" in wrong([])
    assert "beside nothing" in wrong([said("P-1 DN100", 135, 57)], tank), "it stands where the tank hides the pipe"
    assert "beside nothing" in wrong([said("P-1 DN100", 140, 57)], box(-500, 0, -1000, 5000, 3000, -800))
    assert "no label" not in wrong([], box(-500, 0, -1000, 5000, 3000, -800))


def test_a_valve_s_name_isn_t_written_on_a_pipe():
    circle = [(43 + 12 * np.cos(a), 42 + 12 * np.sin(a)) for a in np.linspace(0, 2 * np.pi, 60)]  # a tank under the valve
    pipe = {"text": "P-1 DN50", "guid": "a", "straights": [((0, 42), (90, 42), 0.6)], "spots": []}
    lines = [*zip(circle, circle[1:]), ((0, 41.4), (90, 41.4)), ((0, 42.6), (90, 42.6))]
    _, got = pp.place([pipe, valve("V-1", 30, 41, 33, 43)], [], lines, [])
    assert abs(got["at"][1] - 42) >= 0.6 + pp.HIGH


def test_the_name_of_a_short_stub_keeps_off_the_wall_it_comes_out_of():
    stub = {"text": "P-1 DN50", "straights": [((40, 42), (44, 42), 0.6)], "spots": []}
    wall = [((44, 0), (44, 90))]
    got, = pp.place([stub], [], wall, [])
    assert got["leader"] is None and got["at"][0] + pp.wide("P-1 DN50") / 2 <= 44.4


def test_a_line_glimpsed_through_a_gap_has_no_name():
    left, right = box(-500, 0, -1000, 950, 3000, -800), box(1050, 0, -1000, 5000, 3000, -800)  # a gap of 2 mm of paper
    assert shown(PIPE, left, right) == {"straights": [], "spots": []}
    assert shown(PIPE, left, right, straight=False) == {"straights": [], "spots": []}


def test_the_dot_of_a_name_lands_inside_its_pipe_not_on_the_edge_another_shows_behind():
    behind = tube((500, 0, -5000), (0, 1, 0), 4000, 114.3, 107.1)
    bend = box(450, 1950, -3300, 550, 2050, -3010)  # what the line goes on with, seen down its bore
    seen = pk.sight({"end on": (np.vstack([END_ON[0], bend[0]]), np.vstack([END_ON[1], bend[1] + len(END_ON[0])])), "behind": behind}, at50, 0.0)
    runs = {k: {"text": t, "seen": seen[k], "wanted": False} for k, t in (("end on", "P-1 DN100"), ("behind", "P-2 DN100"))}
    for turn in np.radians(np.arange(0, 360, 30)):  # whichever side the words stand on
        far = np.array([110, 40]) + 9 * np.array([np.cos(turn), np.sin(turn)])
        keep = [[(x - 1, y - 1), (x + 1, y - 1), (x + 1, y + 1), (x - 1, y + 1)] for x, y in
                (np.array([110, 40]) + 6 * np.array([np.cos(t), np.sin(t)]) for t in np.radians(np.arange(0, 360, 30))) if np.hypot(x - far[0], y - far[1]) > 4]
        got, = pp.place([{"text": "P-1 DN100", **shown(END_ON)}], [], [], keep)
        if got and got["leader"]:
            assert np.linalg.norm(np.subtract(got["leader"][1], (110, 40))) < 0.9 * 1.143
            assert pk.label_problems([said("P-1 DN100", *got["at"], leader=got["leader"][1])], runs, None, None, None, []) == []


def test_a_thick_pipe_behind_a_narrow_gap_is_named_as_the_check_wants():
    thick = tube((0, 1000, -2000), (1, 0, 0), 4000, 168.3, 160.0)
    walls = box(-500, 0, -1000, 950, 3000, -800), box(1050, 0, -1000, 5000, 3000, -800)
    seen = pk.sight({"pipe": thick, "left": walls[0], "right": walls[1]}, at50, 0.0)["pipe"]
    assert np.ptp(seen.reshape(-1, 2), axis=0).max() >= 3, "the check asks for a name here"
    got = shown(thick, *walls)
    assert got["straights"] or got["spots"]
