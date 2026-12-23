"""Pipe runs as numbers (blender/piping.py): sizes, nozzles found on a mesh, the route, and the pieces it is made of."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import piping as pp  # noqa: E402
from pipemesh import counterbore, flange_mesh, joined, lathe, plate, shoulder, tube  # noqa: E402

X, Y, Z = np.eye(3)


def turns(points):
    return len(points) - 2


# --- sizes

def test_a_size_by_name():
    s = pp.pipe_size("dn 100")
    assert (s["name"], s["od"], s["wall"], s["radius"], s["tee"]) == ("DN100", 114.3, 3.6, 152, 105)
    assert pp.pipe_size("DN100", 6.3)["wall"] == 6.3


def test_an_unknown_size_says_which_there_are():
    with pytest.raises(ValueError, match="DN90.*DN80.*DN100"):
        pp.pipe_size("DN90")
    with pytest.raises(ValueError, match="wall"):
        pp.pipe_size("DN100", 60)


# --- nozzles on equipment

def test_a_pipe_stub_has_a_ring_at_each_end():
    found = pp.rings(*tube((1040, 450, 820), X, 250, 114, 90))
    assert [tuple(np.round(r["facing"])) for r in found].count((1, 0, 0)) == 1
    end = pp.pick_ring(found, "+x", None)
    assert np.allclose(end["at"], (1290, 450, 820), atol=0.01)
    assert end["od"] == pytest.approx(114, abs=0.1) and end["bore"] == pytest.approx(90, abs=0.1) and end["bolts"] is None


def test_a_flange_shows_its_bolt_circle():
    end = pp.pick_ring(pp.rings(*flange_mesh((0, 0, 0), Z, 220, 102, 20, 180, 8, 18)), "+z", None)
    assert np.allclose(end["at"], (0, 0, 20), atol=0.01)
    circle, count, hole = end["bolts"]
    assert circle == pytest.approx(180, abs=0.2) and count == 8 and hole == pytest.approx(18, abs=0.2)
    turn = math.degrees(math.atan2(end["hole"][1], end["hole"][0])) % 45  # which way its holes sit
    assert end["hole"] @ Z == pytest.approx(0, abs=1e-6) and turn == pytest.approx(22.5, abs=0.2)


def test_the_outermost_ring_on_an_axis_is_the_end():
    both = joined(flange_mesh((0, 0, 0), Z, 229, 102, 22, 190, 8, 22), tube((0, 0, 22), Z, 38, 140, 102))
    assert pp.pick_ring(pp.rings(*both), "+z", None)["at"][2] == pytest.approx(60)


def test_plates_with_holes_are_not_nozzles():
    assert pp.rings(*plate()) == []


def test_several_nozzles_must_be_told_apart():
    two = joined(tube((0, 0, 500), X, 100, 60.3, 54.5), tube((0, 0, 900), X, 100, 60.3, 54.5))
    with pytest.raises(ValueError, match=r"2 nozzles.*near_mm.*\[100, 0, 500\].*\[100, 0, 900\]"):
        pp.pick_ring(pp.rings(*two), "+x", None)
    assert pp.pick_ring(pp.rings(*two), "+x", (100, 0, 870))["at"][2] == pytest.approx(900)
    with pytest.raises(ValueError, match=r"no nozzle.*\+y.*facing \+x"):
        pp.pick_ring(pp.rings(*two), "+y", None)


# --- how an end is joined

def test_a_plain_end_of_the_pipe_s_size_is_welded():
    assert pp.joint(pp.pipe_size("DN100"), {"od": 114.0, "bore": 90.0, "bolts": None}, None) is None


def test_a_flange_gets_its_match():
    size = pp.pipe_size("DN100")
    assert pp.joint(size, {"od": 220, "bore": 107, "bolts": (180, 8, 18)}, None) == "PN16"
    assert pp.joint(size, {"od": 229, "bore": 102, "bolts": (190, 8, 22)}, None) == "CLASS150"


def test_ends_that_do_not_fit_are_refused():
    size = pp.pipe_size("DN100")
    with pytest.raises(ValueError, match="60.3.*DN50.*reducer"):
        pp.joint(size, {"od": 60.3, "bore": 54.5, "bolts": None}, None)
    with pytest.raises(ValueError, match="165.*125.*DN50 PN16.*reducer"):
        pp.joint(size, {"od": 165, "bore": 54.5, "bolts": (125, 4, 18)}, None)
    with pytest.raises(ValueError, match="bolt"):
        pp.joint(size, {"od": 229, "bore": 102, "bolts": (190, 8, 22)}, "PN16")
    with pytest.raises(ValueError, match="plain"):
        pp.joint(size, {"od": 114.3, "bore": 107, "bolts": None}, "PN16")


# --- reducers

FLANGED = {"od": 220, "bore": 107.1, "bolts": (180, 8, 18)}  # DN100 PN16


def test_a_reducer_joins_two_sizes():
    got = pp.reducer(pp.pipe_size("DN150"), FLANGED, "concentric", X)
    assert (got["size"]["name"], got["length"]) == ("DN100", 140) and np.allclose(got["shift"], 0)
    got = pp.reducer(pp.pipe_size("DN80"), FLANGED, "concentric", X)  # and the other way round: a nozzle larger than its pipe
    assert (got["size"]["name"], got["length"]) == ("DN100", 102)
    assert pp.reducer(pp.pipe_size("DN100"), {"od": 88.9, "bore": 82.5, "bolts": None}, "concentric", X)["size"]["name"] == "DN80"


@pytest.mark.parametrize("size,style,up", [("DN150", "eccentric_flat_top", -27), ("DN150", "eccentric_flat_bottom", 27), ("DN80", "eccentric_flat_top", 12.7)])
def test_an_eccentric_reducer_keeps_one_side_level(size, style, up):
    pipe = pp.pipe_size(size)
    shift = pp.reducer(pipe, FLANGED, style, X)["shift"]
    assert np.allclose(shift, (0, 0, up))
    side = 1 if style.endswith("top") else -1
    assert shift[2] + side * pipe["od"] / 2 == pytest.approx(side * 114.3 / 2)


def test_reducers_that_cannot_be_had():
    with pytest.raises(ValueError, match="already DN100.*leave out reducer"):
        pp.reducer(pp.pipe_size("DN100"), FLANGED, "concentric", X)
    with pytest.raises(ValueError, match="no standard.*DN300.*DN100"):
        pp.reducer(pp.pipe_size("DN300"), FLANGED, "concentric", X)
    with pytest.raises(ValueError, match="level.*concentric"):
        pp.reducer(pp.pipe_size("DN150"), FLANGED, "eccentric_flat_top", Z)
    with pytest.raises(ValueError, match="none of the sizes"):
        pp.reducer(pp.pipe_size("DN150"), {"od": 100, "bore": 90, "bolts": None}, "concentric", X)


def test_a_run_with_a_reducer_at_each_end():
    size = pp.pipe_size("DN150")
    one = pp.reducer(size, FLANGED, "eccentric_flat_top", X)
    two = pp.reducer(size, {"od": 114.3, "bore": 107.1, "bolts": None}, "concentric", -X)
    got = pp.pieces([np.array((0, 0, 0), float), np.array((2000, 0, 0), float)], size, "PN16", None, reducers=(one, two))
    assert [p["kind"] for p in got] == ["flange", "reducer", "pipe", "reducer"]
    flange, first, pipe, last = got
    assert np.allclose(flange["at"], (0, 0, 27)) and flange["size"]["name"] == "DN100"  # on the nozzle, above the pipe's own line
    assert np.allclose(first["start"], (52, 0, 27)) and np.allclose(first["end"], (192, 0, 0))
    assert [s["name"] for s in first["sizes"]] == ["DN100", "DN150"] and [s["name"] for s in last["sizes"]] == ["DN150", "DN100"]
    assert np.allclose(pipe["start"], first["end"]) and np.allclose(pipe["end"], last["start"]) and np.allclose(last["end"], (2000, 0, 0))
    rows = [(r["Item"], r["Size"], r["Quantity"]) for r in pp.listed("P", size, got)]
    assert rows[1:] == [("Reducer concentric", "DN150 x DN100", 1), ("Reducer eccentric", "DN150 x DN100", 1), ("Flange PN16 weld neck", "DN100", 1)]


# --- the route

def test_two_ends_in_line_need_no_bend():
    assert turns(pp.route((0, 0, 500), X, (3000, 0, 500), -X, [], 152)) == 0


def test_a_route_fills_in_what_the_moves_leave_out():
    p = pp.route((0, 0, 500), X, (4000, 2000, 900), -X, [{"z": 2400}], 152)
    assert np.allclose(p[0], (0, 0, 500)) and np.allclose(p[-1], (4000, 2000, 900))
    assert any(abs(a[2] - 2400) < 1e-6 and abs(b[2] - 2400) < 1e-6 for a, b in zip(p, p[1:]))
    first, last = p[1] - p[0], p[-1] - p[-2]
    assert first[0] > 0 and np.allclose(first[1:], 0) and last[0] > 0 and np.allclose(last[1:], 0)


def test_the_first_move_along_the_nozzle_sets_how_far_out_it_goes():
    p = pp.route((0, 0, 500), X, (4000, 0, 2500), Z, [{"x": 700}, {"z": 3200}], 152)
    assert np.allclose(p[1], (700, 0, 500)) and np.allclose(p[2], (700, 0, 3200)) and np.allclose(p[3], (4000, 0, 3200))
    assert len(p) == 5


def test_out_mm_is_kept():
    p = pp.route((0, 0, 500), X, (4000, 2000, 500), -X, [], 152, out=(600, None))
    assert p[1][0] >= 600 - 1e-6


def test_a_leg_too_short_for_its_bends_is_refused_with_the_length_it_needs():
    with pytest.raises(ValueError, match=r"200 mm.*304 mm"):
        pp.route((0, 0, 500), X, (4000, 200, 500), -X, [{"x": 2000}, {"y": 200}], 152)


def test_a_route_that_would_double_back_is_refused():
    with pytest.raises(ValueError, match="back"):
        pp.route((0, 0, 500), X, (4000, 0, 500), -X, [{"x": 2000}, {"x": 1000}], 152)


def test_a_turned_nozzle_gets_a_bend_that_is_not_square():
    way = np.array([math.cos(math.radians(30)), 0.5, 0])
    p = pp.route((0, 0, 500), way, (5000, 3000, 500), -X, [], 152)
    assert np.allclose((p[1] - p[0]) / np.linalg.norm(p[1] - p[0]), way)


# --- the pieces

def straight(piece):
    return float(np.linalg.norm(piece["end"] - piece["start"]))


def test_pieces_join_end_to_end_and_add_up():
    size = pp.pipe_size("DN100")
    got = pp.pieces([np.array(p, float) for p in ((0, 0, 0), (1000, 0, 0), (1000, 0, 2000))], size, "PN16", None)
    assert [p["kind"] for p in got] == ["flange", "pipe", "bend", "pipe"]
    flange, one, bend, two = got
    assert np.allclose(flange["at"], (0, 0, 0)) and np.allclose(flange["facing"], -X) and flange["length"] == 52
    assert np.allclose(one["start"], (52, 0, 0)) and np.allclose(one["end"], (848, 0, 0))
    assert np.allclose(bend["start"], one["end"]) and np.allclose(bend["end"], (1000, 0, 152)) and bend["angle"] == pytest.approx(90)
    assert np.allclose(two["start"], bend["end"]) and straight(two) == pytest.approx(1848)


def test_bends_that_touch_leave_no_empty_pipe_between_them():
    size = pp.pipe_size("DN100")
    pts = [np.array(p, float) for p in ((0, 0, 0), (500, 0, 0), (500, 0, 304), (1000, 0, 304))]
    assert [p["kind"] for p in pp.pieces(pts, size, None, None)] == ["pipe", "bend", "bend", "pipe"]


def test_a_tee_goes_into_the_straight_it_is_nearest_to():
    size, small = pp.pipe_size("DN100"), pp.pipe_size("DN50")
    run = pp.pieces([np.array((0, 0, 0), float), np.array((3000, 0, 0), float)], size, None, None)
    i, new, at = pp.tee(run, (1200, 30, 0), Z, size, small)
    assert i == 0 and [p["kind"] for p in new] == ["pipe", "tee", "pipe"]
    assert np.allclose(new[0]["end"], (1095, 0, 0)) and np.allclose(new[2]["start"], (1305, 0, 0))
    assert np.allclose(at, (1200, 0, 89))  # the shorter branch of a reducing tee
    assert np.allclose(pp.tee(run, (1200, 0, 0), Z, size, size)[2], (1200, 0, 105))


def test_a_tee_needs_room_a_square_branch_and_a_size_that_is_made():
    size = pp.pipe_size("DN100")
    run = pp.pieces([np.array((0, 0, 0), float), np.array((3000, 0, 0), float)], size, None, None)
    with pytest.raises(ValueError, match="105 mm"):
        pp.tee(run, (50, 0, 0), Z, size, size)
    with pytest.raises(ValueError, match="square"):
        pp.tee(run, (1200, 0, 0), X, size, size)
    with pytest.raises(ValueError, match="DN150"):
        pp.tee(run, (1200, 0, 0), Z, size, pp.pipe_size("DN150"))
    with pytest.raises(ValueError, match="DN25"):
        pp.tee(run, (1200, 0, 0), Z, size, pp.pipe_size("DN25"))


# --- the list

def test_the_list_adds_up_per_line():
    size = pp.pipe_size("DN100")
    pts = [np.array(p, float) for p in ((0, 0, 0), (1000, 0, 0), (1000, 0, 2000), (3000, 0, 2000))]
    rows = pp.listed("P-1", size, pp.pieces(pts, size, "PN16", None))
    assert [(r["Item"], r["Size"], r["Quantity"], r["Unit"]) for r in rows] == [
        ("Pipe", "DN100 (114.3 x 3.6)", 4.34, "m"), ("Bend 90 deg", "DN100", 2, "pcs"), ("Flange PN16 weld neck", "DN100", 1, "pcs")]
    assert rows[0]["Cut lengths (mm)"] == "1848; 1696; 796"


def test_a_face_round_a_shaft_or_at_the_bottom_of_a_hole_is_no_nozzle():
    assert pp.rings(*shoulder()) == []
    assert [round(r["od"]) for r in pp.rings(*counterbore())] == [400]  # only the face of the block itself
    blind = lathe((0, 0, 0), X, [(0, 0), (57, 0), (57, 250), (45, 250), (45, 20), (0, 20)])
    assert [round(r["od"]) for r in pp.rings(*blind)] == [114]


def test_a_raised_face_belongs_to_its_flange():
    raised = joined(flange_mesh((0, 0, 0), X, 220, 158, 18, 180, 8, 18), tube((18, 0, 0), X, 2, 158, 107.1))
    end = pp.pick_ring(pp.rings(*raised), "+x", None)
    assert end["at"][0] == pytest.approx(20) and end["od"] == pytest.approx(220, abs=0.1) and end["bolts"][1] == 8
    assert pp.joint(pp.pipe_size("DN100"), end, None) == "PN16"


# --- valves

def valve(**v):
    return {"name": "V-1", "kind": "gate", "near": (1500, 40, 0), **v}


def line(size, *points):
    return pp.pieces([np.array(p, float) for p in points], size, None, None)


def test_a_valve_goes_into_the_straight_between_two_flanges():
    size = pp.pipe_size("DN100")
    i, new = pp.valve(line(size, (0, 0, 0), (3000, 0, 0)), valve(), size, "PN16")
    assert i == 0 and [p["kind"] for p in new] == ["pipe", "flange", "valve", "flange", "pipe"]
    before, one, v, two, after = new
    assert np.allclose(v["start"], (1405, 0, 0)) and np.allclose(v["end"], (1595, 0, 0)) and v["length"] == 190
    assert np.allclose(one["at"], v["start"]) and np.allclose(one["facing"], X) and np.allclose(two["at"], v["end"]) and np.allclose(two["facing"], -X)
    assert np.allclose(before["end"], (1353, 0, 0)) and np.allclose(after["start"], (1647, 0, 0))
    assert np.allclose(v["stem"], Z) and np.allclose(one["hole"], two["hole"]) and np.allclose(one["hole"], v["hole"])


def test_the_stem_of_a_valve_in_a_riser():
    size = pp.pipe_size("DN100")
    run = line(size, (0, 0, 0), (0, 0, 3000))
    assert np.allclose(pp.valve(run, valve(near=(0, 0, 1000)), size, "PN16")[1][2]["stem"], X)
    assert np.allclose(pp.valve(run, valve(near=(0, 0, 1000), stem=-Y), size, "PN16")[1][2]["stem"], -Y)
    with pytest.raises(ValueError, match="V-1.*stem.*square"):
        pp.valve(run, valve(near=(0, 0, 1000), stem=Z), size, "PN16")


def test_a_valve_s_own_length_and_height():
    size = pp.pipe_size("DN100")
    v = pp.valve(line(size, (0, 0, 0), (3000, 0, 0)), valve(length=300, height=500), size, "CLASS150")[1][2]
    assert (v["length"], v["height"], v["standard"]) == (300, 500, "CLASS150")


def test_a_valve_needs_room_and_a_known_length():
    size = pp.pipe_size("DN100")
    run = line(size, (0, 0, 0), (3000, 0, 0))
    with pytest.raises(ValueError, match="V-1.*294 mm.*between .147, 0, 0. and .2853, 0, 0."):
        pp.valve(run, valve(near=(100, 0, 0)), size, "PN16")
    with pytest.raises(ValueError, match="V-1.*294 mm.*200 mm"):
        pp.valve(line(size, (0, 0, 0), (200, 0, 0)), valve(near=(100, 0, 0)), size, "PN16")
    with pytest.raises(ValueError, match="V-1.*DN125.*length_mm"):
        big = pp.pipe_size("DN125")
        pp.valve(line(big, (0, 0, 0), (3000, 0, 0)), valve(kind="ball"), big, "CLASS150")


def test_valves_are_listed_one_by_one():
    size = pp.pipe_size("DN100")
    run = pp.valve(line(size, (0, 0, 0), (3000, 0, 0)), valve(), size, "PN16")[1]
    assert [(r["Item"], r["Size"], r["Quantity"], r["Unit"]) for r in pp.listed("P-1", size, run)][1:] == [
        ("Flange PN16 weld neck", "DN100", 2, "pcs"), ("Valve V-1 gate PN16 190 mm", "DN100", 1, "pcs")]


# --- diagonals

def angles(line, size="DN100"):
    return [round(p["angle"], 2) for p in pp.pieces(line, pp.pipe_size(size), None, None) if p["kind"] == "bend"]


def test_a_diagonal_move_slides_over_at_45_degrees():
    p = pp.route((0, 0, 0), X, (6000, 1000, 0), -X, [{"x": 2000}, {"y": 1000, "diagonal": True}], 152)
    assert np.allclose(p, [(0, 0, 0), (2000, 0, 0), (3000, 1000, 0), (6000, 1000, 0)]) and angles(p) == [45, 45]
    down = pp.route((0, 0, 900), X, (6000, 0, 500), -X, [{"x": 2000}, {"z": 500, "diagonal": True}], 152)
    assert np.allclose(down[2], (2400, 0, 500)) and angles(down) == [45, 45]


def test_a_step_too_small_for_square_bends_fits_with_a_diagonal():
    end = ((6000, 200, 0), -X)
    with pytest.raises(ValueError, match="need 304 mm"):
        pp.route((0, 0, 0), X, *end, [{"x": 2000}, {"y": 200}], 152)
    assert angles(pp.route((0, 0, 0), X, *end, [{"x": 2000}, {"y": 200, "diagonal": True}], 152)) == [45, 45]


def test_a_diagonal_can_come_first_or_out_of_a_turned_nozzle():
    p = pp.route((0, 0, 0), X, (6000, 500, 0), -X, [{"y": 500, "diagonal": True}], 152)
    assert angles(p) == [45, 45] and np.allclose(p[2] - p[1], (500, 500, 0))
    way = np.array([math.cos(0.5), math.sin(0.5), 0])
    p = pp.route((0, 0, 0), way, way * 6000 + (0, 0, 700), -way, [{"z": 700, "diagonal": True}], 152)
    assert angles(p) == [45, 45]


@pytest.mark.parametrize("moves,says", [
    ([{"x": 2000}, {"x": 3000, "diagonal": True}], "already runs along X"),
    ([{"x": 2000}, {"y": 500, "diagonal": True}, {"z": 500, "diagonal": True}], "two diagonal moves in a row")])
def test_a_diagonal_that_makes_no_sense_is_refused(moves, says):
    with pytest.raises(ValueError, match=says):
        pp.route((0, 0, 0), X, (6000, 500, 500), -X, moves, 152)
