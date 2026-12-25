"""Moving part of a wall, and taking along what stands against it. Real IFC, measured from its meshes.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402
import shapely  # noqa: E402
import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402

from test_elements_ifc import mesh  # noqa: E402
from test_moves_ifc import box, boxes, house, named  # noqa: E402
import moves  # noqa: E402
from common import Resolver  # noqa: E402

POST = {"shape": "rectangle", "width_mm": 200, "depth_mm": 200}


def go(ifc, by, wall, part=None, take=(), **more):
    """move_wall with names instead of references. part: (from, to), or a room's name."""
    aliases = {"w": named(ifc, wall), **{f"t{i}": named(ifc, n) for i, n in enumerate(take)}}
    f = {"walls": ["$w"], "by_mm": by, **more}
    if isinstance(part, str):
        aliases["room"] = named(ifc, part)
        f["part"] = {"room": "$room"}
    elif part:
        f["part"] = {"from_mm": part[0], "to_mm": part[1]}
    if take:
        f["take"] = [f"$t{i}" for i in range(len(take))]
    return moves.move_wall(ifc, Resolver(ifc, {}, aliases), None, f)


def plan(ifc, name):
    """An element seen from above, m2-accurate, in mm."""
    v, t = mesh(named(ifc, name))
    tri = v[t][:, :, :2]
    a, b = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    return shapely.union_all(shapely.polygons(tri[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1]), grid_size=0.01)


def same(shape, *rects, minus=()):
    want = shapely.union_all([shapely.box(*r) for r in rects])
    for r in minus:
        want = want.difference(shapely.box(*r))
    return shape.symmetric_difference(want).area < 50


def new_walls(ifc, before):
    """{(x0, y0, x1, y1): wall} of the walls that weren't there."""
    out = {}
    for w in ifc.by_type("IfcWall"):
        if w.Name not in before:
            b = box(ifc, w.Name)
            out[tuple(round(b[i]) for i in (0, 1, 3, 4))] = w
    return out


def valid(ifc):
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    return log.statements


def test_a_bay_in_the_middle_of_an_outside_wall():
    ifc, _ = house(roof=None)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    assert box(ifc, "gnorth") == [1000, 6700, 0, 3000, 7000, 2800]
    fresh = new_walls(ifc, was)
    assert sorted(fresh) == [(0, 5700, 1000, 6000), (1000, 5700, 1300, 6700), (2700, 5700, 3000, 6700), (3000, 5700, 8000, 6000)]
    assert all(box(ifc, w.Name)[2::3] == [0, 2800] for w in fresh.values())
    assert same(plan(ifc, "left room"), (300, 300, 3950, 5700), (1300, 5700, 2700, 6700))
    assert same(plan(ifc, "gslab"), (0, 0, 8000, 6000), (1000, 6000, 3000, 7000))
    left = {n for n in was if box(ifc, n) != was[n]}
    assert left == {"gnorth", "left room", "gslab"}
    assert valid(ifc) == []


def test_a_recess_in_an_outside_wall():
    ifc, _ = house(roof=None)
    was = boxes(ifc)
    go(ifc, [0, -1000], "gnorth", (1000, 3000))
    assert box(ifc, "gnorth") == [1000, 4700, 0, 3000, 5000, 2800]
    assert sorted(new_walls(ifc, was)) == [(0, 5700, 1000, 6000), (1000, 5000, 1300, 6000), (2700, 5000, 3000, 6000), (3000, 5700, 8000, 6000)]
    assert same(plan(ifc, "left room"), (300, 300, 3950, 5700), minus=[(1000, 4700, 3000, 5700)])
    assert same(plan(ifc, "gslab"), (0, 0, 8000, 6000), minus=[(1300, 5000, 2700, 6000)])


def test_one_room_gets_wider_over_its_whole_side():
    """The wall runs past the partition: the new end wall stands flush with it, and at the corner the crosswise wall gets longer."""
    ifc, _ = house(roof=None)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", "living")
    assert box(ifc, "gnorth") == [3750, 6700, 0, 8000, 7000, 2800]
    assert sorted(new_walls(ifc, was)) == [(0, 5700, 3750, 6000), (3750, 5700, 4050, 6700)]
    assert box(ifc, "living") == [4050, 300, 0, 7700, 6700, 2800]
    assert box(ifc, "geast") == [7700, 0, 0, 8000, 7000, 2800]
    assert box(ifc, "part") == was["part"] and box(ifc, "left room") == was["left room"]
    assert same(plan(ifc, "gslab"), (0, 0, 8000, 6000), (3750, 6000, 8000, 7000))


def test_part_of_an_inside_wall():
    ifc, _ = house()
    was = boxes(ifc)
    go(ifc, [-800, 0], "part", (3500, 5700))
    assert box(ifc, "part") == [3150, 3500, 0, 3250, 5700, 2800]
    assert sorted(new_walls(ifc, was)) == [(3250, 3500, 4050, 3600), (3950, 300, 4050, 3500)]
    assert same(plan(ifc, "living"), (4050, 300, 7700, 5700), (3250, 3600, 4050, 5700))
    assert same(plan(ifc, "left room"), (300, 300, 3950, 5700), minus=[(3150, 3500, 3950, 5700)])
    assert {n for n in was if box(ifc, n) != was[n]} == {"part", "living"}  # the left room is an L now, as long and as wide as before


def test_openings_stay_with_their_own_piece():
    for part, moves_ in (((4000, 7500), True), ((1000, 3000), False)):
        ifc, _ = house(roof=None)
        was = boxes(ifc)
        go(ifc, [0, -800], "gsouth", part)
        y = -800 if moves_ else 0
        assert box(ifc, "window") == [v + (y if i in (1, 4) else 0) for i, v in enumerate(was["window"])]
        hole = named(ifc, "window").FillsVoids[0].RelatingOpeningElement
        host = hole.VoidsElements[0].RelatingBuildingElement
        b = box(ifc, host.Name)
        assert (host.Name == "gsouth") is moves_ and b[0] <= 5000 and b[3] >= 6500
        assert len(ifc.by_type("IfcOpeningElement")) == 3
        cut = plan_at(ifc, host.Name, 1500)
        assert same(cut, (b[0], b[1], b[3], b[4]), minus=[(5000, b[1], 6500, b[4])])


def plan_at(ifc, name, z):
    """Where the element's body, holes cut, is solid at height z."""
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    g = ifcopenshell.geom.create_shape(s, named(ifc, name)).geometry
    v, t = np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)
    lines = []
    for tri in v[t]:
        p = [a + (b - a) * (z - a[2]) / (b[2] - a[2]) for a, b in zip(tri, np.roll(tri, -1, axis=0)) if (a[2] > z) != (b[2] > z)]
        if len(p) == 2:
            lines.append(shapely.LineString([p[0][:2], p[1][:2]]))
    return shapely.union_all(list(shapely.polygonize([shapely.union_all(lines, grid_size=0.1)]).geoms))


def test_every_storey_in_line_gets_the_bay():
    ifc, _ = house(roof=None, storeys=2)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    assert box(ifc, "unorth") == [1000, 6700, 3000, 3000, 7000, 5800]
    assert len([w for w in ifc.by_type("IfcWall") if w.Name not in was]) == 8
    for slab in ("gslab", "uslab"):
        assert same(plan(ifc, slab), (0, 0, 8000, 6000), (1000, 6000, 3000, 7000))


def test_one_storey_only_leaves_the_roof_alone():
    ifc, _ = house(storeys=2)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000), storeys="this")
    assert box(ifc, "unorth") == was["unorth"] and box(ifc, "roof +y") == was["roof +y"]
    assert same(plan(ifc, "uslab"), (0, 0, 8000, 6000), (1000, 6000, 3000, 7000))


def test_new_walls_are_like_the_one_they_come_from():
    ifc, _ = house(roof=None)
    w = named(ifc, "gnorth")
    kind = api.root.create_entity(ifc, ifc_class="IfcWallType", name="Brick 300")
    api.type.assign_type(ifc, related_objects=[w], relating_type=kind)
    material = api.material.add_material(ifc, name="brick")
    api.material.assign_material(ifc, products=[w], material=material)
    pset = api.pset.add_pset(ifc, product=w, name="Pset_WallCommon")
    api.pset.edit_pset(ifc, pset=pset, properties={"IsExternal": True, "FireRating": "REI 60"})
    style = api.style.add_style(ifc, name="red")
    api.style.assign_representation_styles(ifc, shape_representation=w.Representation.Representations[0], styles=[style])
    was, before = boxes(ifc), len(valid(ifc))
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    fresh = list(new_walls(ifc, was).values())
    assert len(fresh) == 4 and len({x.Name for x in fresh}) == 4 and all(x.Name.startswith("gnorth ") for x in fresh)
    for x in [w, *fresh]:
        assert ue.get_type(x) == kind and ue.get_material(x) == material and ue.get_container(x).Name == "Ground"
        assert ue.get_pset(x, "Pset_WallCommon")["FireRating"] == "REI 60"
        assert [s for i in x.Representation.Representations[0].Items for st in i.StyledByItem for s in st.Styles] == [style]
    assert len(valid(ifc)) == before


def test_new_walls_bring_no_second_author_or_program():
    """In IFC2X3 every property set names who made it; copying one copied the program's own record too."""
    ifc, _ = house(roof=None, version="IFC2X3")
    pset = api.pset.add_pset(ifc, product=named(ifc, "gnorth"), name="Pset_WallCommon")
    api.pset.edit_pset(ifc, pset=pset, properties={"FireRating": "REI 60"})
    kinds = ("IfcApplication", "IfcOrganization", "IfcPerson", "IfcPersonAndOrganization")
    was = [len(ifc.by_type(k)) for k in kinds]
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    assert [len(ifc.by_type(k)) for k in kinds] == was
    assert ue.get_pset(named(ifc, "gnorth end 1"), "Pset_WallCommon")["FireRating"] == "REI 60"
    assert all(r.OwnerHistory for r in ifc.by_type("IfcRoot") if r.is_a("IfcPropertySet"))


def test_the_outer_face_stays_outside():
    """A wall made of layers has a front: along the bay it has to turn with the wall."""
    ifc, make = house(roof=None)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    place = lambda e: ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)  # noqa: E731
    fresh = new_walls(ifc, was)
    side = place(named(ifc, "gnorth"))[:2, 1]  # gnorth's own Y points into the house
    assert side.round() .tolist() == [0, -1]
    assert place(fresh[1000, 5700, 1300, 6700])[:2, 1].round().tolist() == [1, 0]
    assert place(fresh[2700, 5700, 3000, 6700])[:2, 1].round().tolist() == [-1, 0]
    assert place(fresh[0, 5700, 1000, 6000])[:2, 1].round().tolist() == [0, -1]


@pytest.mark.parametrize("version,prefix", [("IFC2X3", None), ("IFC4", None)])
def test_other_versions_and_metres(version, prefix):
    ifc, _ = house(roof=None, version=version, prefix=prefix)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    assert box(ifc, "gnorth") == [1000, 6700, 0, 3000, 7000, 2800]
    assert same(plan(ifc, "gslab"), (0, 0, 8000, 6000), (1000, 6000, 3000, 7000))


@pytest.mark.parametrize("by,wall,part,options,said", [
    ([0, -800], "gsouth", (1000, 5500), {"roof": None}, "'window'.*4999|'window'.*from_mm|'window'.*to_mm"),  # cuts through the window
    ([0, -800], "gsouth", (4900, 7600), {"roof": None}, "'window'"),  # the new end wall would stand against it
    ([0, 1000], "gnorth", (1000, 4300), {"roof": None}, "'part'.*to_mm 4350 or 4250"),  # the bay's inner face half way over the partition
    ([0, 1000], "gnorth", (1000, 3000), {}, "roof"),
    ([0, 1000], "gnorth", (1000, 1700), {"roof": None}, "at least"),
    ([0, 1000], "gnorth", (0, 8000), {"roof": None}, "whole wall"),
    ([0, 1000], "gnorth", (9000, 9900), {"roof": None}, "isn't on"),
    ([0, 1000], "gnorth", (100, 3000), {"roof": None}, "from_mm"),  # leaves a stub of 100 mm
    ([0, -5500], "gnorth", (1000, 3000), {"roof": None}, "left room"),  # nothing left of the room there
    ([0, 1000], "gsouth", "left room", {"roof": None}, None),
    ([1000, 0], "geast", "left room", {"roof": None}, "'left room'.*doesn't"),
])
def test_what_cannot_be_done_is_said(by, wall, part, options, said):
    ifc, _ = house(**options)
    if said is None:
        go(ifc, by, wall, part)
        return
    with pytest.raises(ValueError, match=said):
        go(ifc, by, wall, part)


def test_things_named_in_take_go_along():
    ifc, make = house(roof=None)
    make("column", "post", container="$g", at_mm=[2000, 5600], height_mm=2800, profile=POST)
    make("column", "other", container="$g", at_mm=[5000, 5600], height_mm=2800, profile=POST)
    was = boxes(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000), take=["post"])
    assert box(ifc, "post") == [v + (1000 if i in (1, 4) else 0) for i, v in enumerate(was["post"])]
    assert box(ifc, "other") == was["other"]


def test_take_works_with_a_whole_wall_and_takes_an_assembly_with_its_parts():
    ifc, make = house(roof=None)
    make("column", "leg", container="$g", at_mm=[7500, 3000], height_mm=800, profile=POST)
    desk = api.root.create_entity(ifc, ifc_class="IfcFurniture", name="desk")
    api.spatial.assign_container(ifc, products=[desk], relating_structure=named(ifc, "Ground"))
    api.aggregate.assign_object(ifc, relating_object=desk, products=[named(ifc, "leg")])
    was = box(ifc, "leg")
    go(ifc, [500, 0], "geast", take=["desk"])
    assert box(ifc, "leg") == [v + (500 if i in (0, 3) else 0) for i, v in enumerate(was)]


@pytest.mark.parametrize("name,said", [("part", "walls"), ("left room", "room"), ("window", "its wall")])
def test_take_refuses_what_has_its_own_way(name, said):
    ifc, _ = house(roof=None)
    with pytest.raises(ValueError, match=f"'{name}'.*{said}"):
        go(ifc, [500, 0], "geast", take=[name])


def test_new_walls_are_in_the_list_of_changes(tmp_path):
    ifc, _ = house(roof=None)
    before = moves.snapshot(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    said = moves.write_changes(ifc, before, tmp_path / "c.csv")
    rows = (tmp_path / "c.csv").read_text(encoding="utf-8").splitlines()
    assert len([r for r in rows if ",new," in r]) == 4
    assert any("new wall" in s and "1000 x 300 x 2800" in s for s in said)
    assert any(s.startswith("left room") and "28.2" not in s and "19.7 -> 21.1 m2" in s for s in said)


@pytest.mark.parametrize("part", [None, (1000, 3000)])
def test_a_wall_standing_on_top_is_another_storey(part):
    """Without a floor between the storeys, the walls above touch the one that moves. They don't meet it."""
    ifc, make = house(roof=None)
    make("wall", "upon", container="$g", start_mm=[2000, 300], end_mm=[2000, 6000], height_mm=2800, thickness_mm=100)
    e = named(ifc, "upon")
    m = np.array(ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement))
    m[2, 3] += 2800
    api.geometry.edit_object_placement(ifc, product=e, matrix=m, is_si=False)
    was = box(ifc, "upon")
    go(ifc, [0, 1000], "gnorth", part, storeys="this")
    assert box(ifc, "upon") == was
