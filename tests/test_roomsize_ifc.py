"""Moving a wall until a room has the size asked for, and the check that measures it. Real IFC, measured from its meshes.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402

from test_elements_ifc import model  # noqa: E402
from test_moves_ifc import box, house, named  # noqa: E402
import movecheck as mc  # noqa: E402
import moves  # noqa: E402
import sizecheck  # noqa: E402
from common import Resolver  # noqa: E402


def go(ifc, wall, mm, room=None, facing=None, **more):
    """move_wall to a size, with names instead of references."""
    aliases = {"w": named(ifc, wall), "x": named(ifc, room or facing)}
    size = {"clear_mm": mm, "room" if room else "wall": "$x"}
    if more.get("part") == "room":
        more["part"] = {"room": "$x"}
    return moves.move_wall(ifc, Resolver(ifc, {}, aliases), None, {"walls": ["$w"], "size": size, **more})


def step(ifc, wall, mm, room=None, facing=None, **more):
    size = {"mm": mm, "room" if room else "wall": named(ifc, room or facing).GlobalId}
    if more.get("part") == "room":
        more["part"] = {"room": size["room"]}
    return {"walls": [named(ifc, wall).GlobalId], "size": size, **more}


def wide(ifc, name, k=0):
    b = box(ifc, name)
    return b[k + 3] - b[k]


@pytest.mark.parametrize("wall,mm,room,k,edge", [
    ("geast", 4500, "living", 0, 8850), ("geast", 3000, "living", 0, 7350), ("part", 4000, "living", 0, 3700), ("part", 4000, "left room", 0, 4400),
    ("gnorth", 6000, "living", 1, 6600), ("gsouth", 5000, "left room", 1, 700), ("gwest", 4000, "left room", 0, 0 - 50),
])
def test_a_room_gets_the_size_asked_for(wall, mm, room, k, edge):
    ifc, _ = house()
    go(ifc, wall, mm, room)
    assert wide(ifc, room, k) == pytest.approx(mm, abs=0.1)
    b = box(ifc, wall)
    assert min(abs(b[k] - edge), abs(b[k + 3] - edge)) < 0.1


def test_between_two_walls_when_there_is_no_room_object():
    ifc, _ = house(roof=None)
    go(ifc, "geast", 4500, facing="part")
    assert box(ifc, "geast")[0] - box(ifc, "part")[3] == pytest.approx(4500, abs=0.1)
    go(ifc, "part", 4500, facing="gwest")
    assert box(ifc, "part")[0] - box(ifc, "gwest")[3] == pytest.approx(4500, abs=0.1)


def test_in_metres_and_on_two_storeys():
    ifc, _ = house(storeys=2, version="IFC2X3", prefix=None)
    go(ifc, "geast", 4500, "living")
    assert wide(ifc, "living") == pytest.approx(4500, abs=0.1) and box(ifc, "ueast")[3] == pytest.approx(8850, abs=0.1)


def test_turned_walls():
    ifc, make = model()
    turn = lambda x, y: [x * np.cos(0.5) - y * np.sin(0.5), x * np.sin(0.5) + y * np.cos(0.5)]  # noqa: E731
    make("wall", "one", container="$g", start_mm=turn(0, 0), end_mm=turn(5000, 0), height_mm=2800, thickness_mm=200, align="left")
    make("wall", "two", container="$g", start_mm=turn(0, 4000), end_mm=turn(5000, 4000), height_mm=2800, thickness_mm=200, align="left")
    s = step(ifc, "two", 4500, facing="one")
    assert sizecheck.by(mc.measure(ifc), s) == pytest.approx((-700 * np.sin(0.5), 700 * np.cos(0.5)), abs=0.1)  # they start 3800 apart
    go(ifc, "two", 4500, facing="one")
    assert sizecheck.wrong(mc.measure(ifc), [s])[1] == []
    m = {e["name"]: e["v"] for e in mc.measure(ifc).values()}
    n = np.array([-np.sin(0.5), np.cos(0.5), 0])
    assert (m["two"] @ n).min() - (m["one"] @ n).max() == pytest.approx(4500, abs=0.1)


def test_only_the_part_along_the_room():
    ifc, _ = house(roof=None)
    go(ifc, "gnorth", 6400, "living", part="room")
    assert wide(ifc, "living", 1) == pytest.approx(6400, abs=0.1) and wide(ifc, "left room", 1) == pytest.approx(5400, abs=0.1)


def notch(ifc, name="living"):
    """The room loses a corner, as beside a cupboard that belongs to the next room."""
    solid = next(r for r in named(ifc, name).Representation.Representations if r.RepresentationIdentifier == "Body").Items[0]
    ring = [ifc.createIfcCartesianPoint([float(c) for c in p]) for p in ([0, 0], [3650, 0], [3650, 5400], [600, 5400], [600, 4000], [0, 4000])]
    solid.SweptArea = ifc.createIfcArbitraryClosedProfileDef("AREA", None, ifc.createIfcPolyline([*ring, ring[0]]))


@pytest.mark.parametrize("wall,mm,room,facing,said", [
    ("geast", 3650, "living", None, "already 3650 mm"), ("geast", 4000, "left room", None, "doesn't lie against"), ("geast", 0, "living", None, "clear_mm"),
    ("geast", 4000, None, "gnorth", "don't face each other"), ("geast", 4000, None, "geast", "itself"), ("geast", 4000, "window", None, "not a room"),
    ("geast", 4000, None, "living", "not a wall"),
])
def test_what_cannot_be_measured_is_said(wall, mm, room, facing, said):
    ifc, _ = house()
    with pytest.raises(ValueError, match=said):
        go(ifc, wall, mm, room, facing)


def test_a_room_with_two_widths_names_both():
    ifc, _ = house(roof=None)
    notch(ifc)
    with pytest.raises(ValueError, match="3050.*3650.*`wall`"):
        go(ifc, "geast", 4500, "living")
    go(ifc, "geast", 4500, facing="part")
    assert wide(ifc, "living") == pytest.approx(4500, abs=0.1)


# ---- the check


@pytest.mark.parametrize("args,more,options", [
    (("geast", 4500, "living"), {}, {}), (("part", 4000, "living"), {}, {}), (("gsouth", 5000, "left room"), {}, {}), (("geast", 4500, None, "part"), {}, {"storeys": 2}),
    (("gnorth", 6400, "living"), {"part": "room"}, {"roof": None}), (("gnorth", 4800, "living"), {"part": "room"}, {"roof": None}),
])
def test_a_right_size_passes(args, more, options):
    ifc, _ = house(**options)
    old, s = mc.measure(ifc), step(ifc, *args, **more)
    go(ifc, *args, **more)
    new = mc.measure(ifc)
    fresh = [g for g in new if g not in old]
    found = mc.compare(old, new, [s], fresh=fresh)
    assert found["problems"] == [] and len(found["sizes"]) == 1 and f"{args[1]} mm" in found["sizes"][0]


def test_two_steps_in_one_job():
    ifc, _ = house()
    old, steps = mc.measure(ifc), [step(ifc, "geast", 4500, "living"), step(ifc, "part", 4000, "left room")]
    go(ifc, "geast", 4500, "living")
    go(ifc, "part", 4000, "left room")
    got = mc.compare(old, mc.measure(ifc), steps)["problems"]
    assert got == ["living is 4150 mm wide at geast, not the 4500 mm asked for"]  # the second step took 350 mm away again: that has to be said


def test_a_wrong_size_is_named():
    ifc, _ = house()
    old, s = mc.measure(ifc), step(ifc, "geast", 4500, "living")
    go(ifc, "geast", 4480, "living")
    got = mc.compare(old, mc.measure(ifc), [s])["problems"]
    assert any("living is 4480 mm wide at geast, not the 4500 mm asked for" in p for p in got) and any("geast isn't where" in p for p in got)


def test_a_room_object_that_stops_short_of_its_wall_is_mentioned():
    """In some models rooms end before the wall. Then the room object has the size asked for, but the space between the walls hasn't."""
    ifc, _ = house()
    m = mc.measure(ifc)
    assert sizecheck.gaps(m, [step(ifc, "geast", 3650, "living")]) == []
    short = {g: ({**e, "v": np.where(np.abs(e["v"] - [4050, 0, 0]) < [1, -1, -1], e["v"] + [100, 0, 0], e["v"])} if e["name"] == "living" else e) for g, e in m.items()}
    got = sizecheck.gaps(short, [step(ifc, "geast", 3550, "living")])
    assert len(got) == 1 and "3650 mm between the walls" in got[0] and "3550" in got[0]


def test_how_deep_two_elements_go_into_each_other():
    """Rounding in a file is no collision, whatever way the walls are turned; a millimetre and a half is."""
    ifc, _ = house()
    m = {e["name"]: e for e in mc.measure(ifc).values()}
    east, north = m["geast"], m["gnorth"]
    pushed = lambda d: {**m["part"], "v": m["part"]["v"] + [0, d, 0]}  # noqa: E731
    assert mc.depth(m["part"], north) == pytest.approx(0, abs=0.01) and mc.depth(pushed(0.02), north) == pytest.approx(0.02, abs=0.005)
    assert mc.depth(pushed(1.5), north) == pytest.approx(1.5, abs=0.01) and mc.depth(m["part"], east) < 0
    c, s = np.cos(0.7), np.sin(0.7)
    turn = lambda e: {**e, "v": e["v"] @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])}  # noqa: E731
    assert mc.depth(turn(pushed(0.02)), turn(north)) == pytest.approx(0.02, abs=0.005)
