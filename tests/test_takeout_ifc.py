"""Taking a wall out of a finished building: its door goes too, the rooms beside it become one, nothing else changes.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import csv

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402

from test_elements_ifc import elements, matrix_mm, model  # noqa: E402
from test_moves_ifc import LEN, T, WID, box, boxes, house, named  # noqa: E402
import movecheck as mc  # noqa: E402
import moves  # noqa: E402
import takeout  # noqa: E402
import takeoutcheck as tc  # noqa: E402
from common import Resolver  # noqa: E402


def refs(ifc, *names):
    return {f"w{i}": named(ifc, n) for i, n in enumerate(names)}


def take_out(ifc, *names, **more):
    aliases = refs(ifc, *names)
    for k, v in more.items():
        if k == "keep":
            aliases["kept"] = named(ifc, v)
    f = {"op": "remove_wall", "walls": ["$" + a for a in aliases if a != "kept"], **{k: "$kept" if k == "keep" else v for k, v in more.items()}}
    return takeout.remove_wall(ifc, Resolver(ifc, {}, aliases), f)


def room(ifc, name, x, y, z=(0, 2800), storey=0, outline=None):
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    sp = api.root.create_entity(ifc, ifc_class="IfcSpace", name=name)
    api.aggregate.assign_object(ifc, relating_object=ifc.by_type("IfcBuildingStorey")[storey], products=[sp])
    api.geometry.edit_object_placement(ifc, product=sp, matrix=matrix_mm([x[0], y[0], z[0]]), is_si=True)
    api.geometry.assign_representation(ifc, product=sp, representation=elements.extrusion(
        ifc, body, outline or [[0, 0], [x[1] - x[0], 0], [x[1] - x[0], y[1] - y[0]], [0, y[1] - y[0]]], z[1] - z[0]))
    return sp


def valid(ifc):
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    return log.statements


def names(ifc):
    return {e.Name for e in ifc.by_type("IfcProduct") if e.Representation}


# ---- the step

@pytest.mark.parametrize("version, prefix", [("IFC4", "MILLI"), ("IFC2X3", None)])
def test_two_rooms_become_one_and_the_door_goes_with_the_wall(version, prefix):
    ifc, _ = house(version=version, prefix=prefix)
    old, before = boxes(ifc), len(valid(ifc))
    made = take_out(ifc, "part")
    new = boxes(ifc)
    assert old.keys() - new.keys() == {"part", "door", "Opening door", "living"}  # the bigger room stays: the left one
    assert new.pop("left room") == [T, T, 0, LEN - T, WID - T, 2800]
    assert all(new[n] == old[n] for n in new)
    assert [g["name"] for g in made["gone"] if g["class"] != "IfcOpeningElement"] == ["part", "door", "living"]
    assert len(valid(ifc)) <= before


def test_the_job_says_which_room_stays_and_what_it_is_called():
    ifc, _ = house()
    kept = named(ifc, "living").GlobalId
    take_out(ifc, "part", keep="living", name="Living and dining")
    sp, = ifc.by_type("IfcSpace")
    assert (sp.GlobalId, sp.Name) == (kept, "Living and dining")


def test_the_new_name_goes_where_the_room_had_its_name():
    ifc, _ = house()
    for i, sp in enumerate(ifc.by_type("IfcSpace")):
        sp.LongName, sp.Name = sp.Name, f"10{i}"
    take_out(ifc, "part", name="Studio")
    sp, = ifc.by_type("IfcSpace")
    assert (sp.Name, sp.LongName) == ("100", "Studio")


def test_furniture_of_the_room_that_goes_stays_in_the_model():
    ifc, _ = house()
    sofa = api.root.create_entity(ifc, ifc_class="IfcFurniture", name="sofa")
    api.spatial.assign_container(ifc, products=[sofa], relating_structure=named(ifc, "living"))
    take_out(ifc, "part")
    assert ue.get_container(named(ifc, "sofa")).Name == "left room"


def test_a_model_without_room_objects_only_loses_the_wall():
    ifc, _ = house()
    for sp in ifc.by_type("IfcSpace"):
        api.root.remove_product(ifc, product=sp)
    old = names(ifc)
    made = take_out(ifc, "part")
    assert old - names(ifc) == {"part", "door", "Opening door"} and made["rooms"] == []


def test_the_wall_that_ended_on_it_stays_and_every_room_that_opens_up_is_joined():
    ifc, make = house()
    api.root.remove_product(ifc, product=named(ifc, "living"))
    make("wall", "cross", container="$g", start_mm=[4050, 3000], end_mm=[LEN - T, 3000], height_mm=2800, thickness_mm=100)
    room(ifc, "kitchen", (4050, LEN - T), (T, 2950))
    room(ifc, "bedroom", (4050, LEN - T), (3050, WID - T))
    take_out(ifc, "part")
    sp, = ifc.by_type("IfcSpace")
    m = mc.measure(ifc)[sp.GlobalId]
    assert moves._plan_area(m["v"], m["t"]) == pytest.approx((7400 * 5400 - 3650 * 100) / 1e6, abs=1e-3)
    assert "cross" in names(ifc)


def test_two_walls_go_in_one_step():
    ifc, make = house()
    api.root.remove_product(ifc, product=named(ifc, "living"))
    make("wall", "cross", container="$g", start_mm=[4050, 3000], end_mm=[LEN - T, 3000], height_mm=2800, thickness_mm=100)
    room(ifc, "kitchen", (4050, LEN - T), (T, 2950))
    room(ifc, "bedroom", (4050, LEN - T), (3050, WID - T))
    take_out(ifc, "part", "cross")
    assert box(ifc, "left room") == [T, T, 0, LEN - T, WID - T, 2800] and len(ifc.by_type("IfcSpace")) == 1


def test_a_wall_that_stands_free_in_a_room_leaves_no_notch():
    ifc, make = house()
    for sp in ifc.by_type("IfcSpace"):
        api.root.remove_product(ifc, product=sp)
    api.root.remove_product(ifc, product=named(ifc, "part"))
    make("wall", "stub", container="$g", start_mm=[4000, T], end_mm=[4000, 2300], height_mm=2800, thickness_mm=100)
    sp = room(ifc, "hall", (T, LEN - T), (T, WID - T), outline=[[0, 0], [3650, 0], [3650, 2000], [3750, 2000], [3750, 0], [7400, 0], [7400, 5400], [0, 5400]])
    take_out(ifc, "stub")
    m = mc.measure(ifc)[sp.GlobalId]
    assert moves._plan_area(m["v"], m["t"]) == pytest.approx(7.4 * 5.4, abs=1e-3)


@pytest.mark.parametrize("names_, more, words", [
    (["geast"], {}, "outside wall"),
    (["part"], {"keep": "door"}, "not a room"),
])
def test_what_cannot_go_is_refused(names_, more, words):
    ifc, _ = house()
    with pytest.raises(ValueError, match=words):
        take_out(ifc, *names_, **more)


def test_rooms_of_another_height_are_refused():
    ifc, _ = house()
    api.root.remove_product(ifc, product=named(ifc, "living"))
    room(ifc, "low", (4050, LEN - T), (T, WID - T), (0, 2400))
    with pytest.raises(ValueError, match="ceiling"):
        take_out(ifc, "part")


def test_a_room_to_keep_that_is_not_beside_the_wall_is_refused():
    ifc, _ = house(storeys=2)
    room(ifc, "upstairs", (T, LEN - T), (T, WID - T), (3000, 5800), storey=1)
    with pytest.raises(ValueError, match="isn't beside"):
        take_out(ifc, "part", keep="upstairs")


# ---- the check, which shares nothing with the step

def spoiled(ifc, *walls, storeys=1, wreck=None, tmp=None, **more):
    old, model_ = tc.read(ifc), {n: named(ifc, n).GlobalId for n in walls}
    before = moves.snapshot(ifc)
    made = take_out(ifc, *walls, **more)
    if wreck:
        wreck(ifc)
    moves.write_changes(ifc, before, tmp / "changes.csv", gone=made["gone"])
    return tc.compare(old, tc.read(ifc), list(model_.values()), mc.read_csv(tmp / "changes.csv"))


def test_a_right_result_passes(tmp_path):
    ifc, _ = house()
    found = spoiled(ifc, "part", tmp=tmp_path)
    assert found["problems"] == []
    assert found["rooms"] == ["left room: 7400 x 5400 mm, 39.96 m2, from left room (19.71 m2) and living (19.71 m2)"]
    assert set(found["gone"]) == {"part", "door", "living"}
    rows = list(csv.DictReader((tmp_path / "changes.csv").open(encoding="utf-8")))
    assert {r["Name"]: r["Change"] for r in rows} == {"part": "removed", "door": "removed", "living": "removed", "left room": "new size"}


def push(name, by):
    def wreck(ifc):
        import numpy as np
        import ifcopenshell.util.placement as up
        e = named(ifc, name)
        m = np.array(up.get_local_placement(e.ObjectPlacement), float)
        m[:3, 3] = m[:3, 3] / 1000 + np.array(by) / 1000
        api.geometry.edit_object_placement(ifc, product=e, matrix=m, is_si=True)
    return wreck


def drop(name):
    return lambda ifc: api.root.remove_product(ifc, product=named(ifc, name))


@pytest.mark.parametrize("wreck, words", [
    (push("left room", [20, 0, 0]), "left room"),
    (push("gnorth", [0, 15, 0]), "gnorth"),
    (drop("window"), "window"),
    (lambda ifc: room(ifc, "ghost", (5000, 6000), (1000, 2000)), "ghost"),
])
def test_what_went_wrong_is_named(wreck, words, tmp_path):
    ifc, _ = house()
    assert any(words in p for p in spoiled(ifc, "part", wreck=wreck, tmp=tmp_path)["problems"])


def test_a_room_that_was_not_joined_is_named(tmp_path):
    ifc, _ = house()
    old, wall, before = tc.read(ifc), named(ifc, "part").GlobalId, moves.snapshot(ifc)
    api.root.remove_product(ifc, product=named(ifc, "part"))
    moves.write_changes(ifc, before, tmp_path / "changes.csv")
    problems = tc.compare(old, tc.read(ifc), [wall], mc.read_csv(tmp_path / "changes.csv"))["problems"]
    assert any("still two rooms" in p for p in problems) and any("part" in p and "list of changes" in p for p in problems)


def test_furniture_left_nowhere_is_named(tmp_path):
    ifc, _ = house()
    sofa = api.root.create_entity(ifc, ifc_class="IfcFurniture", name="sofa")
    api.spatial.assign_container(ifc, products=[sofa], relating_structure=named(ifc, "living"))
    problems = spoiled(ifc, "part", tmp=tmp_path, wreck=lambda f: api.spatial.unassign_container(f, products=[named(f, "sofa")]))["problems"]
    assert any("sofa" in p for p in problems)


def test_an_outside_wall_is_noticed(tmp_path):
    ifc, _ = house(roof=None)
    old, wall, before = tc.read(ifc), named(ifc, "geast").GlobalId, moves.snapshot(ifc)
    api.root.remove_product(ifc, product=named(ifc, "geast"))
    moves.write_changes(ifc, before, tmp_path / "changes.csv")
    assert any("outside wall" in p for p in tc.compare(old, tc.read(ifc), [wall], mc.read_csv(tmp_path / "changes.csv"))["problems"])


def test_what_stood_on_the_wall_is_a_warning(tmp_path):
    ifc, make = house(storeys=2)
    make("wall", "above", container="$u", start_mm=[4000, T], end_mm=[4000, WID - T], height_mm=2800, thickness_mm=100)

    ps = api.pset.add_pset(ifc, product=named(ifc, "part"), name="Pset_WallCommon")
    api.pset.edit_pset(ifc, pset=ps, properties={"LoadBearing": True})
    found = spoiled(ifc, "part", tmp=tmp_path)
    assert found["problems"] == []
    assert any("above" in w and "stood over" in w for w in found["warnings"]) and any("load-bearing" in w for w in found["warnings"])


def test_a_gap_in_the_floor_and_a_loose_wall_end_are_warnings(tmp_path):
    ifc, make = house(roof=None)
    api.root.remove_product(ifc, product=named(ifc, "gslab"))
    make("slab", "floor left", container="$g", outline_mm=[[0, 0], [3950, 0], [3950, WID], [0, WID]], depth_mm=200)
    make("slab", "floor right", container="$g", outline_mm=[[4050, 0], [LEN, 0], [LEN, WID], [4050, WID]], depth_mm=200)
    make("wall", "cross", container="$g", start_mm=[4050, 3000], end_mm=[6000, 3000], height_mm=2800, thickness_mm=100)
    warnings = " | ".join(spoiled(ifc, "part", tmp=tmp_path)["warnings"])
    assert "no floor where part stood" in warnings and "cross ended at part" in warnings


def test_a_house_that_stands_at_an_angle_and_rooms_that_stop_short_of_the_wall(tmp_path):
    import math

    import numpy as np
    ifc, make = model("IFC4", "MILLI")
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    at = lambda x, y: [x * c - y * s, x * s + y * c]  # noqa: E731
    make("slab", "floor", container="$g", outline_mm=[at(0, 0), at(8000, 0), at(8000, 6000), at(0, 6000)], depth_mm=200)
    for name, a, b in (("south", (0, 0), (8000, 0)), ("east", (8000, 0), (8000, 6000)), ("north", (8000, 6000), (0, 6000)), ("west", (0, 6000), (0, 0))):
        make("wall", name, container="$g", start_mm=at(*a), end_mm=at(*b), height_mm=2800, thickness_mm=300, align="left")
    make("wall", "part", container="$g", start_mm=at(4000, 300), end_mm=at(4000, 5700), height_mm=2800, thickness_mm=100)
    for name, x0, x1 in (("a", 400, 3850), ("b", 4150, 7600)):  # 100 mm short of every wall
        sp = room(ifc, name, (0, x1 - x0), (0, 5200))
        m = np.eye(4)
        m[:2, 0], m[:2, 1], m[:2, 3] = (c, s), (-s, c), np.array(at(x0, 400)) / 1000
        api.geometry.edit_object_placement(ifc, product=sp, matrix=m, is_si=True)
    found = spoiled(ifc, "part", tmp=tmp_path)
    assert found["problems"] == []
    m, = [m for m in mc.measure(ifc).values() if m["kind"] == "IfcSpace"]
    assert moves._plan_area(m["v"], m["t"]) == pytest.approx(7.2 * 5.2, abs=1e-3)


def test_tiles_on_the_wall_go_with_it_and_the_floor_finish_moves_to_the_room_that_stays(tmp_path):
    ifc, _ = house()
    tiles, parquet = (api.root.create_entity(ifc, ifc_class="IfcCovering", name=n) for n in ("tiles", "parquet"))
    api.spatial.assign_container(ifc, products=[tiles, parquet], relating_structure=ifc.by_type("IfcBuildingStorey")[0])
    ifc.createIfcRelCoversBldgElements(ifcopenshell.guid.new(), None, None, None, named(ifc, "part"), [tiles])
    ifc.createIfcRelCoversSpaces(ifcopenshell.guid.new(), None, None, None, named(ifc, "living"), [parquet])
    found = spoiled(ifc, "part", tmp=tmp_path)
    assert found["problems"] == [] and "tiles" not in {e.Name for e in ifc.by_type("IfcCovering")}
    assert ifc.by_type("IfcRelCoversSpaces")[0].RelatingSpace.Name == "left room" and not ifc.by_type("IfcRelCoversBldgElements")
    assert valid(ifc) == []
