"""Putting a wall into a finished building: it runs from wall to wall, and the room it stands in becomes two.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import csv
import math

import numpy as np
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402

from test_elements_ifc import elements, model  # noqa: E402
from test_moves_ifc import LEN, T, WID, boxes, house, named  # noqa: E402
from test_takeout_ifc import push, room, valid  # noqa: E402
import movecheck as mc  # noqa: E402
import moves  # noqa: E402
import splitcheck as sc  # noqa: E402
import splitroom  # noqa: E402
from common import Resolver  # noqa: E402


def split(ifc, which, wall, size=None, **more):
    aliases = {"room": named(ifc, which), "from": named(ifc, wall)}
    f = {"op": "split_room", "name": "new wall", "room": "$room", "from": "$from", "new_room": "Study", **more}
    if size is not None:
        f["size_mm"] = size
    if "like" in f:
        aliases["like"] = named(ifc, f["like"])
        f["like"] = "$like"
    return splitroom.split_room(ifc, Resolver(ifc, {}, aliases), f)


# ---- the step

@pytest.mark.parametrize("version, prefix", [("IFC4", "MILLI"), ("IFC2X3", None)])
def test_a_wall_from_wall_to_wall_makes_two_rooms(version, prefix):
    ifc, _ = house(version=version, prefix=prefix)
    old, before, kept = boxes(ifc), len(valid(ifc)), named(ifc, "left room").GlobalId
    split(ifc, "left room", "gwest", 1500)
    new = boxes(ifc)
    assert new.pop("new wall") == [1800, T, 0, 1900, WID - T, 2800]  # as thick and as high as the inside wall there is
    assert new.pop("Study") == [T, T, 0, 1800, WID - T, 2800]
    assert new.pop("left room") == [1900, T, 0, 3950, WID - T, 2800]
    assert named(ifc, "left room").GlobalId == kept
    assert all(new[n] == old[n] for n in new) and len(new) == len(old) - 1
    assert ue.get_container(named(ifc, "new wall")).Name == "Ground" and ue.get_aggregate(named(ifc, "Study")).Name == "Ground"
    assert len(valid(ifc)) <= before


def test_without_a_size_both_rooms_are_as_wide():
    ifc, _ = house()
    split(ifc, "left room", "gwest")
    new = boxes(ifc)
    assert (new["Study"][3] - new["Study"][0], new["left room"][3] - new["left room"][0]) == (1775, 1775)


def test_measured_from_the_far_wall_the_new_room_lies_there():
    ifc, _ = house()
    split(ifc, "living", "gnorth", 2000)
    new = boxes(ifc)
    assert new["Study"] == [4050, 3700, 0, LEN - T, WID - T, 2800] and new["living"] == [4050, T, 0, LEN - T, 3600, 2800]


def test_the_wall_copies_type_and_properties_of_the_one_it_is_like():
    ifc, _ = house()
    kind = api.root.create_entity(ifc, ifc_class="IfcWallType", name="Stud 100")
    api.type.assign_type(ifc, related_objects=[named(ifc, "part")], relating_type=kind)
    ps = api.pset.add_pset(ifc, product=named(ifc, "part"), name="Pset_WallCommon")
    api.pset.edit_pset(ifc, pset=ps, properties={"FireRating": "EI30"})
    split(ifc, "left room", "gwest", 1500, like="part")
    wall = named(ifc, "new wall")
    assert ue.get_type(wall) == kind and ue.get_pset(wall, "Pset_WallCommon")["FireRating"] == "EI30"
    assert not wall.HasOpenings and len(named(ifc, "part").HasOpenings) == 1  # the other wall's door stays there


def test_a_given_thickness_makes_a_plain_wall():
    ifc, _ = house()
    split(ifc, "left room", "gwest", 1500, thickness_mm=150)
    assert boxes(ifc)["new wall"] == [1800, T, 0, 1950, WID - T, 2800]


def test_the_new_room_gets_its_name_where_the_old_one_has_it_and_the_next_free_number():
    ifc, _ = house()
    for i, sp in enumerate(ifc.by_type("IfcSpace")):
        sp.LongName, sp.Name = sp.Name, f"10{i + 1}"
    split(ifc, "101", "gwest", 1500)
    assert {(s.Name, s.LongName) for s in ifc.by_type("IfcSpace")} == {("101", "left room"), ("102", "living"), ("103", "Study")}


def test_furniture_belongs_to_the_room_it_stands_in():
    ifc, _ = house()
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    for name, x in (("desk", 500), ("sofa", 3000)):
        e = api.root.create_entity(ifc, ifc_class="IfcFurniture", name=name)
        api.geometry.edit_object_placement(ifc, product=e, matrix=elements.matrix_mm([x, 1000, 0]), is_si=True)
        api.geometry.assign_representation(ifc, product=e, representation=elements.extrusion(ifc, body, [[0, 0], [500, 0], [500, 500], [0, 500]], 700))
        api.spatial.assign_container(ifc, products=[e], relating_structure=named(ifc, "left room"))
    split(ifc, "left room", "gwest", 1500)
    assert {n: ue.get_container(named(ifc, n)).Name for n in ("desk", "sofa")} == {"desk": "Study", "sofa": "left room"}


@pytest.mark.parametrize("which, wall, size, more, start, way", [
    ("left room", "gwest", 1500, {}, (1800, T), (0, 1)), ("living", "geast", 600, {"thickness_mm": 100}, (7000, T), (0, 1)),
    ("left room", "gsouth", 1500, {}, (T, 1800), (1, 0)), ("living", "gnorth", 2000, {"thickness_mm": 100}, (4050, 3600), (1, 0)),
])
def test_the_wall_starts_at_its_west_end_or_its_south_end(which, wall, size, more, start, way):  # so that a door's offset is known
    ifc, _ = house()
    split(ifc, which, wall, size, **more)
    import ifcopenshell.util.placement as up
    m = np.array(up.get_local_placement(named(ifc, "new wall").ObjectPlacement), float)
    assert tuple(np.round(m[:2, 0], 6)) == way
    along = 0 if way[0] else 1
    assert m[along, 3] == pytest.approx(start[along]) and start[1 - along] - 1 < m[1 - along, 3] < start[1 - along] + 101


def test_under_a_lower_ceiling_slab_the_wall_stops_there():
    ifc, make = house(roof=None)
    make("slab", "lid", container="$u", outline_mm=[[0, 0], [LEN, 0], [LEN, WID], [0, WID]], depth_mm=100, top_mm=-300)  # 2600 to 2700
    split(ifc, "left room", "gwest", 1500)
    assert boxes(ifc)["new wall"][5] == 2600


def l_room(ifc):
    api.root.remove_product(ifc, product=named(ifc, "living"))
    room(ifc, "elbow", (4050, LEN - T), (T, WID - T), outline=[[0, 0], [3650, 0], [3650, 5400], [2000, 5400], [2000, 3000], [0, 3000]])


@pytest.mark.parametrize("which, wall, size, more, words", [
    ("living", "gnorth", 2700, {}, "eastwin|door"),            # it would end on a window and a door
    ("left room", "gsouth", 5400, {}, "only|leave"),           # nothing left on the other side
    ("left room", "gwest", 100, {}, "size_mm"),
    ("left room", "geast", 1500, {}, "isn't at"),              # not a wall of this room
    ("left room", "gwest", 1500, {"like": "gslab"}, "like"),
])
def test_what_cannot_stand_there_is_refused(which, wall, size, more, words):
    ifc, _ = house()
    with pytest.raises(ValueError, match=words):
        split(ifc, which, wall, size, **more)


def test_the_refusal_says_which_sizes_fit():
    ifc, _ = house()
    with pytest.raises(ValueError, match=r"up to 2400 mm|3700 mm"):
        split(ifc, "living", "gnorth", 2700)


def test_a_column_in_the_way_is_refused_by_name():
    ifc, make = house()
    make("column", "post", container="$g", at_mm=[1900, 3000], height_mm=2800, profile="HEA200")
    with pytest.raises(ValueError, match="post"):
        split(ifc, "left room", "gwest", 1500)
    split(ifc, "left room", "gwest", 1000)


def test_an_open_side_is_refused():
    ifc, _ = house(roof=None)
    api.root.remove_product(ifc, product=named(ifc, "gnorth"))
    with pytest.raises(ValueError, match="no wall"):
        split(ifc, "left room", "gwest", 1500)


def test_a_room_with_a_corner_is_split_where_it_is_whole():
    ifc, _ = house()
    l_room(ifc)
    split(ifc, "elbow", "gsouth", 1500)
    assert boxes(ifc)["Study"] == [4050, T, 0, LEN - T, 1800, 2800]


# ---- the check, which shares nothing with the step

def checked(ifc, which, wall, size=None, tmp=None, wreck=None, **more):
    old, g = sc.read(ifc), {"room": named(ifc, which).GlobalId, "from": named(ifc, wall).GlobalId}
    before = moves.snapshot(ifc)
    made = split(ifc, which, wall, size, **more)
    if wreck:
        wreck(ifc)
    moves.write_changes(ifc, before, tmp / "changes.csv")
    return sc.compare(old, sc.read(ifc), {**g, "wall": made["wall"], "new": made["room"], "size": size}, mc.read_csv(tmp / "changes.csv"))


def test_a_right_result_passes_and_a_room_without_a_door_is_a_warning(tmp_path):
    ifc, _ = house()
    found = checked(ifc, "left room", "gwest", 1500, tmp=tmp_path)
    assert found["problems"] == []
    assert found["rooms"] == ["Study: 1500 x 5400 mm, 8.10 m2, no door, no window", "left room: 2050 x 5400 mm, 11.07 m2, 1 door, no window"]
    assert found["warnings"] == ["nothing leads into Study: it has no door"]
    rows = list(csv.DictReader((tmp_path / "changes.csv").open(encoding="utf-8")))
    assert {r["Name"]: r["Change"] for r in rows} == {"new wall": "new", "Study": "new", "left room": "new size"}


def longer(name, by):
    def wreck(ifc):
        s = named(ifc, name).Representation.Representations[-1].Items[0]
        s.Depth += by
    return wreck


@pytest.mark.parametrize("size", [1500, None])
@pytest.mark.parametrize("wreck, words", [
    (push("new wall", [15, 0, 0]), "wide"),
    (push("new wall", [0, 15, 0]), "end"),
    (push("Study", [20, 0, 0]), "Study"),
    (push("left room", [0, 20, 0]), "left room"),
    (push("gnorth", [0, 15, 0]), "gnorth"),
    (longer("new wall", -300), "ceiling|high"),
    (lambda ifc: api.root.remove_product(ifc, product=named(ifc, "window")), "window"),
    (lambda ifc: room(ifc, "ghost", (5000, 6000), (1000, 2000)), "ghost"),
])
def test_what_went_wrong_is_named(size, wreck, words, tmp_path):
    import re
    ifc, _ = house()
    problems = checked(ifc, "left room", "gwest", size, wreck=wreck, tmp=tmp_path)["problems"]
    assert any(re.search(words, p) for p in problems), problems


def test_furniture_left_in_the_wrong_room_is_named(tmp_path):
    ifc, _ = house()
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    desk = api.root.create_entity(ifc, ifc_class="IfcFurniture", name="desk")
    api.geometry.edit_object_placement(ifc, product=desk, matrix=elements.matrix_mm([500, 1000, 0]), is_si=True)
    api.geometry.assign_representation(ifc, product=desk, representation=elements.extrusion(ifc, body, [[0, 0], [500, 0], [500, 500], [0, 500]], 700))
    api.spatial.assign_container(ifc, products=[desk], relating_structure=named(ifc, "left room"))
    back = lambda f: api.spatial.assign_container(f, products=[named(f, "desk")], relating_structure=named(f, "left room"))  # noqa: E731
    assert any("desk" in p for p in checked(ifc, "left room", "gwest", 1500, wreck=back, tmp=tmp_path)["problems"])


def test_a_house_that_stands_at_an_angle_and_a_room_that_stops_short_of_its_walls(tmp_path):
    ifc, make = model("IFC4", "MILLI")
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    at = lambda x, y: [x * c - y * s, x * s + y * c]  # noqa: E731
    make("slab", "floor", container="$g", outline_mm=[at(0, 0), at(8000, 0), at(8000, 6000), at(0, 6000)], depth_mm=200)
    for name, a, b in (("south", (0, 0), (8000, 0)), ("east", (8000, 0), (8000, 6000)), ("north", (8000, 6000), (0, 6000)), ("west", (0, 6000), (0, 0))):
        make("wall", name, container="$g", start_mm=at(*a), end_mm=at(*b), height_mm=2800, thickness_mm=300, align="left")
    sp = room(ifc, "hall", (0, 7200), (0, 5200))  # 100 mm short of every wall
    m = np.eye(4)
    m[:2, 0], m[:2, 1], m[:2, 3] = (c, s), (-s, c), np.array(at(400, 400)) / 1000
    api.geometry.edit_object_placement(ifc, product=sp, matrix=m, is_si=True)
    found = checked(ifc, "hall", "west", 3000, thickness_mm=100, tmp=tmp_path)
    assert found["problems"] == []
    area = {m["name"]: moves._plan_area(m["v"], m["t"]) for m in mc.measure(ifc).values() if m["kind"] == "IfcSpace"}
    assert area == pytest.approx({"Study": 2.9 * 5.2, "hall": 4.2 * 5.2}, abs=1e-3)
    assert any("3000 mm" in w and "2900 mm" in w for w in found["warnings"])  # the room object is narrower than the room


def test_rooms_with_a_number_are_told_by_their_name_too(tmp_path):
    ifc, _ = house()
    for i, sp in enumerate(ifc.by_type("IfcSpace")):
        sp.LongName, sp.Name = sp.Name, f"10{i + 1}"
    before = moves.snapshot(ifc)
    found = checked(ifc, "101", "gwest", 1500, tmp=tmp_path)
    assert found["rooms"][0].startswith("Study (103): 1500") and found["warnings"] == ["nothing leads into Study (103): it has no door"]
    assert "Study (103): new room, 1500 x 5400 x 2800 mm" in moves.write_changes(ifc, before, tmp_path / "again.csv")
