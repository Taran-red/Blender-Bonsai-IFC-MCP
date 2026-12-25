"""Another storey on a finished building: the top one copied up, the roof lifted, and the check of it.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.api.material  # noqa: E402
import ifcopenshell.api.pset  # noqa: E402
import ifcopenshell.api.style  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.placement as up  # noqa: E402
import ifcopenshell.util.unit as uu  # noqa: E402
import numpy as np  # noqa: E402

from test_elements_ifc import mesh  # noqa: E402
from test_movecheck_ifc import push  # noqa: E402
from test_moves_ifc import LEN, WID, T, boxes, house, named  # noqa: E402
from test_wallparts_ifc import valid  # noqa: E402
import elements  # noqa: E402
import moves  # noqa: E402
import storeys  # noqa: E402
from common import Resolver  # noqa: E402

STAIRWELL = [[1000, 1000], [3000, 1000], [3000, 2000], [1000, 2000]]


def add(ifc, name="Second", like=None):
    made = {}
    storey = storeys.add_storey(ifc, Resolver(ifc, {}, {}), None, {"name": name, **({"like": {"guid": named(ifc, like).GlobalId}} if like else {})}, made)
    return storey, made


def level(ifc, name):
    st = named(ifc, name)
    assert st.Elevation * uu.calculate_unit_scale(ifc) == pytest.approx(up.get_local_placement(st.ObjectPlacement)[2, 3] * uu.calculate_unit_scale(ifc))
    return round(st.Elevation * uu.calculate_unit_scale(ifc) * 1000)


def raised(box, by):
    return [box[0], box[1], box[2] + by, box[3], box[4], box[5] + by]


def front_door(make):
    make("opening", "front", host="$gsouth", offset_mm=1000, width_mm=1000, height_mm=2100, fill={"ifc_class": "IfcDoor"})


def test_the_top_storey_is_copied_and_the_roof_goes_up():
    ifc, _ = house(storeys=2)
    was, roofs = boxes(ifc), [e.Name for e in ifc.by_type("IfcSlab") if e.PredefinedType == "ROOF"] + [w.Name for w in ifc.by_type("IfcWall") if "Gable" in w.Name]
    storey, made = add(ifc)
    now = boxes(ifc)
    assert level(ifc, "Ground") == 0 and level(ifc, "Upper") == 3000 and level(ifc, "Second") == 6000
    assert ue.get_aggregate(storey) == ue.get_aggregate(named(ifc, "Upper"))
    for n in ("uslab", "unorth", "usouth", "ueast", "uwest"):
        assert now[n + " Second"] == raised(was[n], 3000) and ue.get_container(named(ifc, n + " Second")) == storey
    assert len(roofs) == 4 and all(now[n] == raised(was[n], 3000) for n in roofs)
    assert ue.get_container(named(ifc, "roof")) == storey
    assert all(now[n] == b for n, b in was.items() if n not in roofs)
    assert len(made["pairs"]) == 5 and not valid(ifc)


def test_a_single_storey_house_with_rooms_doors_and_windows():
    ifc, make = house()
    front_door(make)
    was = boxes(ifc)
    _, made = add(ifc, "First")
    now = boxes(ifc)
    for n in ("part", "living", "left room", "gslab", "window", "eastwin", "door"):
        assert now[n + " First"] == raised(was[n], 3000), n
    assert "front First" not in now and [x["name"] for x in made["left_out"]] == ["front"]
    assert "outside" in made["left_out"][0]["why"]
    south, part = named(ifc, "gsouth First"), named(ifc, "part First")
    assert [r.RelatedOpeningElement.HasFillings[0].RelatedBuildingElement.Name for r in south.HasOpenings] == ["window First"]
    assert [r.RelatedOpeningElement.HasFillings[0].RelatedBuildingElement.Name for r in part.HasOpenings] == ["door First"]
    assert len(named(ifc, "gsouth").HasOpenings) == 2 and len(named(ifc, "part").HasOpenings) == 1
    assert ue.get_aggregate(named(ifc, "living First")).Name == "First"
    assert level(ifc, "Upper") == 6000  # an empty storey above goes up as well


def test_names_take_the_new_storeys_name():
    ifc, _ = house(storeys=2)
    named(ifc, "uslab").Name = "Upper floor"
    add(ifc)
    assert named(ifc, "Second floor")


def test_copies_are_like_the_originals_and_independent():
    ifc, _ = house(storeys=2, roof=None)
    wall = named(ifc, "unorth")
    kind = api.root.create_entity(ifc, ifc_class="IfcWallType", name="brick")
    api.type.assign_type(ifc, related_objects=[wall], relating_type=kind)
    api.material.assign_material(ifc, products=[wall], material=api.material.add_material(ifc, name="Brick"))
    api.pset.edit_pset(ifc, pset=api.pset.add_pset(ifc, product=wall, name="Pset_WallCommon"), properties={"IsExternal": True})
    style = api.style.add_style(ifc, name="red")
    ifc.createIfcStyledItem(wall.Representation.Representations[0].Items[0], [style])
    add(ifc)
    new = named(ifc, "unorth Second")
    assert ue.get_type(new) == kind and ue.get_material(new).Name == "Brick" and ue.get_pset(new, "Pset_WallCommon", "IsExternal") is True
    assert new.Representation.Representations[0].Items[0].StyledByItem[0].Styles[0] == style
    before = mesh(wall)[0]
    moves.move_wall(ifc, Resolver(ifc, {}, {"w": new}), None, {"walls": ["$w"], "by_mm": [0, 500], "storeys": "this"})
    assert np.allclose(mesh(wall)[0], before)


def test_walls_that_met_still_meet_on_the_new_storey():
    ifc, _ = house(storeys=2, roof=None)
    api.geometry.connect_path(ifc, relating_element=named(ifc, "unorth"), related_element=named(ifc, "ueast"), relating_connection="ATSTART", related_connection="ATEND")
    add(ifc)
    rels = {(r.RelatingElement.Name, r.RelatedElement.Name) for r in ifc.by_type("IfcRelConnectsPathElements")}
    assert rels == {("unorth", "ueast"), ("unorth Second", "ueast Second")}


def test_the_stairwell_is_copied_the_stair_and_the_furniture_are_not():
    ifc, make = house(storeys=2)
    make("slab_opening", "well", host="$uslab", outline_mm=STAIRWELL)
    make("stair", "stair", container="$u", start_mm=[1000, 4000], direction_deg=0, width_mm=900, height_mm=2500)
    table = api.root.create_entity(ifc, ifc_class="IfcFurniture", name="table")
    api.spatial.assign_container(ifc, relating_structure=named(ifc, "Upper"), products=[table])
    api.geometry.edit_object_placement(ifc, product=table, matrix=up.get_local_placement(named(ifc, "Upper").ObjectPlacement), is_si=False)
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    api.geometry.assign_representation(ifc, product=table, representation=elements.extrusion(ifc, body, [[5000, 3000], [6000, 3000], [6000, 4000], [5000, 4000]], 700))
    _, made = add(ifc)
    assert len(named(ifc, "uslab Second").HasOpenings) == 1 and len(named(ifc, "uslab").HasOpenings) == 1
    assert sorted(x["name"] for x in made["left_out"]) == ["stair", "table"]
    assert len(ifc.by_type("IfcStair")) == 1 and len(ifc.by_type("IfcFurniture")) == 1


@pytest.mark.parametrize("version,prefix", [("IFC2X3", "MILLI"), ("IFC4", None), ("IFC4X3", "MILLI")])
def test_other_versions_and_metres(version, prefix):
    ifc, make = house(storeys=1, version=version, prefix=prefix)
    front_door(make)
    was, people = boxes(ifc), len(ifc.by_type("IfcApplication")) + len(ifc.by_type("IfcPerson"))
    add(ifc, "First")
    now = boxes(ifc)
    assert level(ifc, "First") == 3000 and now["gnorth First"] == raised(was["gnorth"], 3000) and now["window First"] == raised(was["window"], 3000)
    assert len(ifc.by_type("IfcApplication")) + len(ifc.by_type("IfcPerson")) == people


def test_the_floor_joint_is_the_buildings_own():
    """Where the walls below run up to the storey's own level, past the slab, the new storey does the same."""
    ifc, make = house(storeys=2, roof=None)
    for side, a, b in (("south", [0, 0], [LEN, 0]), ("north", [LEN, WID], [0, WID]), ("east", [LEN, T], [LEN, WID - T]), ("west", [0, WID - T], [0, T])):
        api.root.remove_product(ifc, product=named(ifc, "g" + side))
        make("wall", "g" + side, container="$g", start_mm=a, end_mm=b, height_mm=3000, thickness_mm=T, align="left")
    add(ifc)
    assert level(ifc, "Second") == 5800 and boxes(ifc)["uslab Second"][5] == 5800


def gable_end(ifc):
    """The west wall in one piece up to the roof."""
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    w = named(ifc, "uwest")
    api.geometry.edit_object_placement(ifc, product=w, matrix=np.array([[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 3], [0, 0, 0, 1]], float), is_si=True)
    w.Representation = ifc.createIfcProductDefinitionShape(None, None, [elements.extrusion(ifc, body, [[0, 0], [6000, 0], [6000, 2800], [3000, 4500], [0, 2800]], 300)])


@pytest.mark.parametrize("change,like,said", [
    (None, "Ground", "above it"), (gable_end, None, "'uwest'.*up into the roof"),
    (lambda ifc: api.root.remove_product(ifc, product=named(ifc, "uslab")), None, "no floor"),
    (lambda ifc: setattr(named(ifc, "Upper"), "Name", "Second"), None, "already")])
def test_what_cannot_be_done_is_said(change, like, said):
    ifc, _ = house(storeys=2, roof=None)
    if change:
        change(ifc)
    with pytest.raises(ValueError, match=said):
        add(ifc, like=like)


def test_a_flat_roof_between_parapets_is_refused():
    ifc, make = house(roof=None)
    make("slab", "deck", container="$g", outline_mm=[[T, T], [LEN - T, T], [LEN - T, WID - T], [T, WID - T]], depth_mm=200, top_mm=2500)
    with pytest.raises(ValueError, match="run up past.*'deck'"):
        add(ifc)


def test_a_door_onto_a_terrace_in_an_inner_corner_leads_outside():
    """There is floor outside it and a wing of the house opposite, but no walls close that side in."""
    from test_elements_ifc import model
    ifc, make = model()
    corner = [[0, 0], [9000, 0], [9000, 3000], [3000, 3000], [3000, 9000], [0, 9000]]
    make("slab", "floor", container="$g", outline_mm=[[0, 0], [9000, 0], [9000, 9000], [0, 9000]], depth_mm=200)
    for k, (a, b) in enumerate(zip(corner, corner[1:] + corner[:1])):
        make("wall", f"w{k}", container="$g", start_mm=a, end_mm=b, height_mm=2800, thickness_mm=T, align="left")
    make("wall", "shed", container="$g", start_mm=[8800, 4000], end_mm=[8800, 9000], height_mm=2800, thickness_mm=T, align="left")
    make("opening", "terrace door", host="$w3", offset_mm=2000, width_mm=900, height_mm=2100, fill={"ifc_class": "IfcDoor"})
    _, made = add(ifc, "First")
    assert [x["name"] for x in made["left_out"]] == ["terrace door"]


def test_a_copied_room_of_an_old_file_says_that_it_is_inside():  # IFC2X3 wants it on every room; other programs leave it out
    ifc, _ = house(roof=None, version="IFC2X3", prefix=None)
    old = {s.GlobalId for s in ifc.by_type("IfcSpace")}
    storeys.add_storey(ifc, Resolver(ifc, {}, {}), None, {"name": "Second"})
    new = [s for s in ifc.by_type("IfcSpace") if s.GlobalId not in old]
    assert new and all(s.InteriorOrExteriorSpace == "INTERNAL" for s in new)
