"""Stairs with landings, roofs with wings and curved walls: blender/shapes.py measured by blender/elementcheck.py (which
shares no code with it), and wrong shapes that the checker must catch."""
import copy
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import elementcheck as ec  # noqa: E402
import shapes  # noqa: E402
from meshes import join, prism, turned  # noqa: E402

LANDINGS = {
    "straight": [{"after": 8, "turn": "none", "length": 1200}],
    "left": [{"after": 8, "turn": "left"}],
    "right": [{"after": 10, "turn": "right"}],
    "half_left": [{"after": 9, "turn": "half_left", "gap": 150}],
    "half_right": [{"after": 9, "turn": "half_right", "gap": 0, "length": 1100}],
    "two quarters": [{"after": 5, "turn": "left"}, {"after": 11, "turn": "left"}],
}


def stair_mesh(s, width):
    parts = []
    for f in s["flights"]:
        side = prism(f["profile"], width)  # (along, up) extruded: stand it up, with the flight's middle on y = 0
        v = np.stack([side[0][:, 0], width / 2 - side[0][:, 2], side[0][:, 1]], 1)
        parts.append((turned(v, f["heading"]) + [*f["at"], f["base"]], side[1]))
    for p in s["landings"]:
        v, t = prism(p["outline"], p["thickness"])
        parts.append((v + [0, 0, p["top"] - p["thickness"]], t))
    return join(*parts)


def walk(s, landings, width=1000, height=3000, going=280):
    return ec.stair_walk(*stair_mesh(s, width), 17, height, going, width, landings)


@pytest.mark.parametrize("name", LANDINGS)
def test_a_stair_with_landings_measures_right(name):
    s = shapes.stair_flights(3000, 280, 150, 1000, LANDINGS[name])
    m = walk(s, LANDINGS[name])
    assert m["problems"] == []
    assert m["riser_mm"] == pytest.approx(3000 / 17, abs=0.1) and m["steps"] == 16 - len(LANDINGS[name])
    assert sum(f["risers"] for f in s["flights"]) == 17


def test_the_wrong_turn_or_landing_height_is_caught():
    left, right = LANDINGS["left"], [{"after": 8, "turn": "right"}]
    s = shapes.stair_flights(3000, 280, 150, 1000, left)
    assert walk(s, right)["problems"] and walk(s, [{"after": 9, "turn": "left"}])["problems"]
    low = copy.deepcopy(s)
    low["landings"][0]["top"] -= 10
    assert any("landing 1" in p for p in walk(low, left)["problems"])
    narrow = copy.deepcopy(s)
    assert walk(narrow, left, width=1100)["problems"]


def test_flights_meet_their_landings():
    s = shapes.stair_flights(3000, 280, 150, 1000, LANDINGS["left"])
    lower, upper, landing = *s["flights"], s["landings"][0]
    under = landing["top"] - landing["thickness"]
    assert max(z for _, z in lower["profile"]) == pytest.approx(under) or max(z for _, z in lower["profile"]) >= under
    assert min(z for x, z in upper["profile"] if x == 0) < 0  # it hangs on the landing's edge, not on a line


@pytest.mark.parametrize("landings,why", [
    ([{"after": 1, "turn": "left"}], "at least 2 risers"), ([{"after": 16, "turn": "left"}], "at least 2 risers"),
    ([{"after": 9, "turn": "left"}, {"after": 5, "turn": "left"}], "in order"),
    ([{"after": 8, "turn": "none", "length": 100}], "too short")])
def test_landings_that_cannot_be_built(landings, why):
    with pytest.raises(ValueError, match=why):
        shapes.stair_flights(3000, 280, 150, 1000, landings)


def test_a_stair_turning_over_itself_has_its_own_headroom_measured():
    # four quarter turns bring the last flight over the first: it starts on the landing 15 risers up, its soffit
    # 150 / cos(slope) = 177 mm below that, over the first tread: 15 x 176.5 - 177 - 176.5 = 2294 mm
    turns = [{"after": k, "turn": "left"} for k in (4, 8, 12)] + [{"after": 15, "turn": "left"}]
    s = shapes.stair_flights(3000, 280, 150, 1000, turns)
    points = ec.stair_points(17, 3000, 280, 1000, turns)
    v, t = stair_mesh(s, 1000)
    room = ec.headroom_at([p for p in points if p["flight"] == 0], {"itself": (v, t)})
    assert room["min_mm"] == pytest.approx(2294, abs=2) and room["tread"] == 1


# ---- roofs with wings

WINGS = {
    "L at the start": [{"side": "+y", "offset": 0, "width": 4000, "length": 3000}],
    "L at the end": [{"side": "+y", "offset": 6000, "width": 4000, "length": 3000}],
    "T": [{"side": "-y", "offset": 3000, "width": 3600, "length": 2500}],
    "U": [{"side": "+y", "offset": 0, "width": 3000, "length": 3000}, {"side": "+y", "offset": 7000, "width": 3000, "length": 4000}],
    "cross": [{"side": "+y", "offset": 3000, "width": 3000, "length": 3000}, {"side": "-y", "offset": 4000, "width": 4000, "length": 2000}],
    "as wide as the house": [{"side": "+y", "offset": 1500, "width": 6000, "length": 3000}],
    "wide L": [{"side": "+y", "offset": 0, "width": 6000, "length": 3000}],
}


def roof_mesh(r):
    parts = []
    for p in r["planes"]:
        v, t = prism(p["outline"], 1.0)
        n = len(p["outline"])
        z = np.array(p["z"], float)
        v = v.copy()
        v[:n, 2], v[n:, 2] = z, z + r["vertical"]
        parts.append((v, t))
    return join(*parts)


@pytest.mark.parametrize("shape", ["gable", "hip"])
@pytest.mark.parametrize("name", WINGS)
def test_a_roof_with_wings_covers_the_whole_plan(shape, name):
    r = shapes.roof(shape, 10000, 6000, 35, 200, 400, wings=WINGS[name])
    m = ec.roof(*roof_mesh(r), shape, 10000, 6000, 35, 200, 400, wings=WINGS[name])
    assert m["problems"] == [], m


@pytest.mark.parametrize("shape", ["gable", "hip"])
@pytest.mark.parametrize("side", ["-x", "+x"])
def test_wings_on_the_other_sides(shape, side):
    wings = [{"side": side, "offset": 1000, "width": 3000, "length": 2000}]
    kw = {"ridge": "y"} if shape == "gable" else {}
    r = shapes.roof(shape, 10000, 6000, 30, 200, 300, wings=wings, **kw)
    assert ec.roof(*roof_mesh(r), shape, 10000, 6000, 30, 200, 300, wings=wings, **kw)["problems"] == []


def test_every_plane_is_anticlockwise_and_simple():
    for shape in ("gable", "hip"):
        for wings in WINGS.values():
            for p in shapes.roof(shape, 10000, 6000, 35, 200, 400, wings=wings)["planes"]:
                ring = p["outline"]
                assert sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) > 1000
                assert len({(round(x), round(y)) for x, y in ring}) == len(ring)


def test_wrong_wings_are_caught():
    wings = WINGS["L at the start"]
    r = shapes.roof("gable", 10000, 6000, 35, 200, 400, wings=wings)
    def problems(asked, planes=r["planes"], shape="gable"):
        return ec.roof(*roof_mesh({**r, "planes": planes}), shape, 10000, 6000, 35, 200, 400, wings=asked)["problems"]
    assert problems([{**wings[0], "length": 3500}]) and problems([{**wings[0], "offset": 500}]) and problems([])
    assert problems(wings, shape="hip") and problems(wings, planes=r["planes"][:-1])


@pytest.mark.parametrize("shape,wing,why", [
    ("gable", {"side": "+x", "offset": 0, "width": 3000, "length": 2000}, "eaves"),
    ("gable", {"side": "+y", "offset": 0, "width": 7000, "length": 2000}, "wider"),
    ("gable", {"side": "+y", "offset": 8000, "width": 3000, "length": 2000}, "past"),
    ("shed", {"side": "+y", "offset": 0, "width": 3000, "length": 2000}, "gable and hip")])
def test_wings_that_cannot_be_built(shape, wing, why):
    with pytest.raises(ValueError, match=why):
        shapes.roof(shape, 10000, 6000, 35, 200, 400, wings=[wing])


def test_wings_too_close_for_their_overhang():
    wings = [{"side": "+y", "offset": 0, "width": 3000, "length": 2000}, {"side": "+y", "offset": 3500, "width": 3000, "length": 2000}]
    with pytest.raises(ValueError, match="overhang"):
        shapes.roof("gable", 10000, 6000, 35, 200, 400, wings=wings)


def test_a_wing_gets_its_gable_wall():
    walls = shapes.gable_walls("gable", 10000, 6000, 45, 250, wings=WINGS["T"])
    wing = [w for w in walls if w["side"] == "Wing 1"]
    assert len(walls) == 3 and len(wing) == 1
    w = wing[0]
    assert w["length"] == pytest.approx(3600) and w["height"] == pytest.approx(1800)
    inward = (-w["direction"][1], w["direction"][0])  # the body lies on the left: towards the house (+y)
    assert w["start"][1] == pytest.approx(-2500) and inward[1] == pytest.approx(1)


# ---- arcs

@pytest.mark.parametrize("a,m,b,ccw,sweep", [
    ((4000, 0), (4000 * math.cos(0.5), 4000 * math.sin(0.5)), (0, 4000), True, 90),
    ((0, 4000), (4000 * math.cos(0.5), 4000 * math.sin(0.5)), (4000, 0), False, 90),
    ((4000, 0), (-4000, 0), (0, -4000), True, 270)])
def test_arc_through_three_points(a, m, b, ccw, sweep):
    arc = shapes.arc(a, m, b)
    assert arc["centre"] == pytest.approx((0, 0), abs=1e-6) and arc["radius"] == pytest.approx(4000)
    assert (arc["sweep"] > 0) == ccw and abs(math.degrees(arc["sweep"])) == pytest.approx(sweep)


def test_points_on_a_line_are_no_arc():
    with pytest.raises(ValueError, match="straight line"):
        shapes.arc((0, 0), (1000, 0), (2000, 0))


def wall_mesh(a, m, b, t, h, align):
    ring = shapes.curved_wall(a, m, b, t, align)
    n, s = 60, ring["sweep"]
    r0, r1, c, a0 = ring["r_right"], ring["r_left"], ring["centre"], ring["start_angle"]
    at = lambda r, k: (c[0] + r * math.cos(a0 + s * k / n), c[1] + r * math.sin(a0 + s * k / n))  # noqa: E731
    pts = [at(r0, k) for k in range(n + 1)] + [at(r1, k) for k in range(n, -1, -1)]
    return prism(pts, h)


@pytest.mark.parametrize("align", ["left", "right", "center"])
@pytest.mark.parametrize("flip", [False, True])
def test_a_curved_wall_measures_right_on_its_side(align, flip):
    a, m, b = (4000, 0), (2828.427, 2828.427), (0, 4000)
    if flip:
        a, b = b, a
    v, _ = wall_mesh(a, m, b, 200, 2700, align)
    assert ec.curved_wall(v, a, m, b, 200, 2700, align)["problems"] == []
    other = {"left": "right", "right": "left", "center": "left"}[align]
    assert ec.curved_wall(v, a, m, b, 200, 2700, other)["problems"]
    assert ec.curved_wall(v, a, (3900, 800) if not flip else (800, 3900), b, 200, 2700, align)["problems"]  # flatter arc


def test_a_curved_wall_tighter_than_its_thickness():
    with pytest.raises(ValueError, match="radius"):
        shapes.curved_wall((100, 0), (0, 100), (-100, 0), 200, "left")
