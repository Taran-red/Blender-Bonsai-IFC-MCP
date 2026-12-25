"""Another size for doors and windows with frames, panes and handles of their own, as other programs draw them: the frame keeps
its thickness, the glass grows, a handle stays at its height, and only the one asked for changes when several share a shape.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import numpy as np
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.geom  # noqa: E402
import ifcopenshell.util.unit as uu  # noqa: E402

from test_changeopening_ifc import body, change, checked  # noqa: E402
from test_moves_ifc import house, named  # noqa: E402
from test_takeout_ifc import valid  # noqa: E402
import movecheck as mc  # noqa: E402
from elements import extruded  # noqa: E402

FRAME, DEEP = 60, 70  # mm


def bar(ifc, x, z, y=(0, DEEP)):
    (a, b), (c, d) = x, z
    return extruded(ifc, [[a, y[0]], [b, y[0]], [b, y[1]], [a, y[1]]], d - c, origin=(0, 0, c))


def ring(ifc, w, h, t=FRAME):
    """A frame in one piece, standing: its profile is drawn upright and goes across the wall."""
    mm = uu.calculate_unit_scale(ifc) * 1000
    line = lambda pts: ifc.createIfcPolyline([ifc.createIfcCartesianPoint([float(c) / mm for c in p]) for p in [*pts, pts[0]]])  # noqa: E731
    box = lambda a: line([(a, a), (w - a, a), (w - a, h - a), (a, h - a)])  # noqa: E731
    area = ifc.createIfcArbitraryProfileDefWithVoids("AREA", None, box(0), [box(t)])
    at = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint((0.0, DEEP / mm, 0.0)), ifc.createIfcDirection((0.0, -1.0, 0.0)), ifc.createIfcDirection((1.0, 0.0, 0.0)))
    return ifc.createIfcExtrudedAreaSolid(area, at, ifc.createIfcDirection((0.0, 0.0, 1.0)), DEEP / mm)


def knob(ifc, x, z, r=12, long=50):
    """A round handle, standing out from the leaf."""
    mm = uu.calculate_unit_scale(ifc) * 1000
    at = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint((x / mm, 0.0, z / mm)), ifc.createIfcDirection((0.0, -1.0, 0.0)), ifc.createIfcDirection((1.0, 0.0, 0.0)))
    flat = ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint((0.0, 0.0)), None)
    return ifc.createIfcExtrudedAreaSolid(ifc.createIfcCircleProfileDef("AREA", None, flat, r / mm), at, ifc.createIfcDirection((0.0, 0.0, 1.0)), long / mm)


def parts(ifc, kind, w, h):
    """A window with a bar in its middle, or a door with a leaf and a handle."""
    if kind == "door":
        return [ring(ifc, w, h), bar(ifc, (FRAME, w - FRAME), (FRAME, h - FRAME), (20, 60)), knob(ifc, w - 130, 1050)]
    c = w / 2
    return [ring(ifc, w, h), bar(ifc, (c - 30, c + 30), (FRAME, h - FRAME)), bar(ifc, (FRAME, c - 30), (FRAME, h - FRAME), (30, 40)), bar(ifc, (c + 30, w - FRAME), (FRAME, h - FRAME), (30, 40))]


def meshed(ifc, items, how):
    """The same solids as other programs write them out: faces, or a list of points and triangles."""
    out, mm = [], uu.calculate_unit_scale(ifc) * 1000
    for i in items:
        s = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), i)
        v, t = np.array(s.verts).reshape(-1, 3) * 1000 / mm, np.array(s.faces).reshape(-1, 3)
        if how == "points":
            out.append(ifc.createIfcTriangulatedFaceSet(ifc.createIfcCartesianPointList3D(v.tolist()), None, True, (t + 1).tolist()))
        else:
            p = [ifc.createIfcCartesianPoint(x) for x in v.tolist()]
            out.append(ifc.createIfcFacetedBrep(ifc.createIfcClosedShell([ifc.createIfcFace([ifc.createIfcFaceOuterBound(ifc.createIfcPolyLoop([p[k] for k in f]), True)]) for f in t.tolist()])))
    return out


def frame(ifc, *names, kind="window", how="solids", shared=False, more=None):
    """Gives doors or windows of the test house a frame and panes; with `shared` they are all one shape, used several times."""
    for i, n in enumerate(names):
        e = named(ifc, n)
        mm = uu.calculate_unit_scale(ifc) * 1000
        w, h = e.OverallWidth * mm, e.OverallHeight * mm
        if not i or not shared:
            items = parts(ifc, kind, w, h) + (more(ifc, w, h) if more else [])
            items = items if how == "solids" else meshed(ifc, items, how)
            rep = ifc.createIfcShapeRepresentation(body(ifc), "Body", {"solids": "SweptSolid", "faces": "Brep", "points": "Tessellation"}[how], items)
        if shared:
            zero = ifc.createIfcCartesianPoint((0.0, 0.0, 0.0))
            if not i:
                source = ifc.createIfcRepresentationMap(ifc.createIfcAxis2Placement3D(zero, None, None), rep)
            use = ifc.createIfcMappedItem(source, ifc.createIfcCartesianTransformationOperator3D(None, None, zero, 1.0, None))
            mine = ifc.createIfcShapeRepresentation(body(ifc), "Body", "MappedRepresentation", [use])
        else:
            mine = rep
        e.Representation = ifc.createIfcProductDefinitionShape(None, None, [mine])


def levels(ifc, name, axis):
    """Where its edges are along one axis of the model, from its low side, in mm."""
    v = mc.measure(ifc)[named(ifc, name).GlobalId]["v"][:, axis]
    return sorted({round(float(x), 1) for x in v - v.min()})


KINDS = [("solids", False, "MILLI"), ("solids", True, "MILLI"), ("faces", True, None), ("points", False, None), ("solids", True, None)]


@pytest.mark.parametrize("how, shared, prefix", KINDS)
def test_the_frame_keeps_its_thickness_and_the_panes_grow(how, shared, prefix, tmp_path):
    ifc, _ = house(prefix=prefix)
    frame(ifc, "window", how=how, shared=shared)
    before = len(valid(ifc))
    assert levels(ifc, "window", 0) == [0, 60, 720, 780, 1440, 1500]
    assert checked(ifc, "window", tmp=tmp_path, width_mm=2000, height_mm=1500)["problems"] == []
    assert levels(ifc, "window", 0) == [0, 60, 970, 1030, 1940, 2000]
    assert levels(ifc, "window", 2) == [0, 60, 1440, 1500]
    assert levels(ifc, "window", 1) == [0, 30, 40, 70]
    assert len(valid(ifc)) == before


def test_only_the_one_asked_for_changes_when_the_shape_is_shared(tmp_path):
    ifc, make = house()
    make("opening", "second", host="$part", offset_mm=400, width_mm=1500, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    frame(ifc, "window", "second", shared=True)
    old = mc.measure(ifc)[named(ifc, "second").GlobalId]["v"]
    assert checked(ifc, "window", tmp=tmp_path, width_mm=1200)["problems"] == []
    assert levels(ifc, "window", 0) == [0, 60, 570, 630, 1140, 1200]
    assert np.array_equal(mc.measure(ifc)[named(ifc, "second").GlobalId]["v"], old)


def test_a_mirrored_use_of_a_shared_shape_is_stretched_too(tmp_path):
    ifc, _ = house()
    frame(ifc, "window", shared=True, more=lambda f, w, h: [knob(f, 200, 600)])
    use = named(ifc, "window").Representation.Representations[0].Items[0]
    use.MappingTarget = ifc.createIfcCartesianTransformationOperator3D(
        ifc.createIfcDirection((-1.0, 0.0, 0.0)), ifc.createIfcDirection((0.0, 1.0, 0.0)), ifc.createIfcCartesianPoint((1500.0, 0.0, 0.0)), 1.0, ifc.createIfcDirection((0.0, 0.0, 1.0)))
    assert checked(ifc, "window", tmp=tmp_path, width_mm=2000)["problems"] == []
    assert {0, 60, 970, 1030, 1940, 2000} <= set(levels(ifc, "window", 0))


@pytest.mark.parametrize("how", ["solids", "faces"])
def test_a_door_gets_wider_and_higher_and_its_handle_stays_at_its_height(how, tmp_path):
    ifc, _ = house()
    frame(ifc, "door", kind="door", how=how)
    w = levels(ifc, "door", 1)[-1]
    assert checked(ifc, "door", tmp=tmp_path, width_mm=w + 200, height_mm=2300)["problems"] == []
    up, along = levels(ifc, "door", 2), levels(ifc, "door", 1)
    assert {0, 60, 2240, 2300} <= set(up) and along[-1] == w + 200
    held = [z for z in up if 100 < z < 2200]
    assert min(held) == pytest.approx(1038, abs=1) and max(held) == pytest.approx(1062, abs=1)
    grip = [x for x in along if 60 < x < w + 140]
    assert max(grip) - min(grip) == pytest.approx(24, abs=1)  # still round
    assert min(min(grip), w + 200 - max(grip)) == pytest.approx(118, abs=1)  # still as far from its edge


def test_a_round_or_slanting_part_that_would_be_distorted_is_refused():
    def slanting(ifc, w, h):  # a bar from corner to corner
        mm = uu.calculate_unit_scale(ifc) * 1000
        pts = [(60, 60), (100, 60), (w - 60, h - 60), (w - 100, h - 60)]
        line = ifc.createIfcPolyline([ifc.createIfcCartesianPoint([c / mm for c in p]) for p in [*pts, pts[0]]])
        at = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint((0.0, 50 / mm, 0.0)), ifc.createIfcDirection((0.0, -1.0, 0.0)), ifc.createIfcDirection((1.0, 0.0, 0.0)))
        return [ifc.createIfcExtrudedAreaSolid(ifc.createIfcArbitraryClosedProfileDef("AREA", None, line), at, ifc.createIfcDirection((0.0, 0.0, 1.0)), 20 / mm)]
    for how in ("solids", "faces"):
        ifc, _ = house()
        frame(ifc, "window", how=how, more=slanting)
        old = mc.measure(ifc)[named(ifc, "window").GlobalId]["v"]
        with pytest.raises(ValueError, match="slanting or round part"):
            change(ifc, "window", width_mm=1800)
        assert np.array_equal(mc.measure(ifc)[named(ifc, "window").GlobalId]["v"], old)
        change(ifc, "window", by_mm=[-200, 0])  # it can still go along the wall


def test_a_size_that_leaves_no_glass_is_refused_with_the_least_that_works():
    ifc, _ = house()
    frame(ifc, "window")
    with pytest.raises(ValueError, match="280 mm wide"):  # three bars of 60 and two panes of 50
        change(ifc, "window", width_mm=200)
    change(ifc, "window", width_mm=280)
    assert levels(ifc, "window", 0) == [0, 60, 110, 170, 220, 280]


def test_colours_stay_on_their_parts():
    ifc, _ = house()
    frame(ifc, "window", shared=True)
    items = named(ifc, "window").Representation.Representations[0].Items[0].MappingSource.MappedRepresentation.Items
    glass = ifc.createIfcSurfaceStyle("glass", "BOTH", [ifc.createIfcSurfaceStyleShading(ifc.createIfcColourRgb(None, 0.5, 0.7, 0.9), 0.5)])
    ifc.createIfcStyledItem(items[2], [glass], None)
    change(ifc, "window", width_mm=1800)
    new = named(ifc, "window").Representation.Representations[0].Items[0].MappingSource.MappedRepresentation.Items
    assert [bool(i.StyledByItem) for i in new] == [False, False, True, False] and new[2].StyledByItem[0].Styles[0] == glass


def test_other_views_follow_or_go(tmp_path):
    ifc, _ = house()
    frame(ifc, "window")
    e = named(ifc, "window")
    box = ifc.createIfcShapeRepresentation(body(ifc), "Box", "BoundingBox", [ifc.createIfcBoundingBox(ifc.createIfcCartesianPoint((0.0, 0.0, 0.0)), 1500.0, 70.0, 1200.0)])
    arc = ifc.createIfcCircle(ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint((0.0, 0.0)), None), 1500.0)
    plan = ifc.createIfcShapeRepresentation(body(ifc), "FootPrint", "GeometricCurveSet", [ifc.createIfcGeometricCurveSet([arc])])
    e.Representation.Representations = [*e.Representation.Representations, box, plan]
    assert checked(ifc, "window", tmp=tmp_path, width_mm=1800)["problems"] == []
    reps = {r.RepresentationIdentifier: r for r in named(ifc, "window").Representation.Representations}
    assert set(reps) == {"Body", "Box"} and reps["Box"].Items[0].XDim == 1800  # a symbol with an arc can't follow, so it goes


# ---- the check

def scaled(ifc):
    """What a plain stretch does: the frame gets thicker too."""
    e = named(ifc, "window").Representation
    low = min(p[0] for q in ifc.traverse(e) if q.is_a("IfcCartesianPointList3D") for p in q.CoordList)
    for p in e.Representations[0].Items:
        for q in ifc.traverse(p):
            if q.is_a("IfcCartesianPointList3D"):
                x = np.array(q.CoordList)
                x[:, 0] = low + np.interp(x[:, 0] - low, [0, 60, 1740, 1800], [0, 72, 1728, 1800])
                q.CoordList = x.tolist()


def uneven(ifc):
    """The middle bar 100 mm out of the middle, as thick as before."""
    e = named(ifc, "window").Representation
    points = [q for q in ifc.traverse(e) if q.is_a("IfcCartesianPointList3D")]
    low = min(p[0] for q in points for p in q.CoordList)
    for q in points:
        x = np.array(q.CoordList)
        x[:, 0] = low + np.interp(x[:, 0] - low, [0, 60, 870, 930, 1740, 1800], [0, 60, 770, 830, 1740, 1800])
        q.CoordList = x.tolist()


def lifted(ifc):
    for p in named(ifc, "door").Representation.Representations[0].Items:
        if p.is_a("IfcExtrudedAreaSolid") and p.SweptArea.is_a("IfcCircleProfileDef"):
            x = p.Position.Location.Coordinates
            p.Position.Location.Coordinates = (x[0], x[1], x[2] + 80.0)


def test_the_check_names_a_frame_that_got_thicker(tmp_path):
    ifc, _ = house()
    frame(ifc, "window", how="points")
    found = checked(ifc, "window", scaled, tmp=tmp_path, width_mm=1800)
    assert any("60 mm" in p and "72" in p for p in found["problems"]), found


def test_the_check_names_a_bar_that_left_the_middle(tmp_path):
    ifc, _ = house()
    frame(ifc, "window", how="points")
    found = checked(ifc, "window", uneven, tmp=tmp_path, width_mm=1800)
    assert any("pane" in p and "710 mm" in p and "810" in p for p in found["problems"]), found


def test_the_check_names_a_handle_that_went_up(tmp_path):
    ifc, _ = house()
    frame(ifc, "door", kind="door")
    found = checked(ifc, "door", lifted, tmp=tmp_path, height_mm=2300)
    assert any("80 mm" in p and "handle" in p for p in found["problems"]), found


# ---- shapes that weren't made for these tests: windows and doors of the IfcOpenShell library, linings, casings, handles and all

def library(ifc, name, kind, **options):
    from ifcopenshell.api import geometry
    e = named(ifc, name)
    make = geometry.add_window_representation if kind == "window" else geometry.add_door_representation
    rep = make(ifc, context=body(ifc), overall_height=e.OverallHeight, overall_width=e.OverallWidth, **options)
    e.Representation = ifc.createIfcProductDefinitionShape(None, None, [rep])


@pytest.mark.parametrize("prefix", ["MILLI", None])
@pytest.mark.parametrize("name, side", [("window", 0), ("eastwin", 1)])
@pytest.mark.parametrize("wide", [900, 2100])
def test_a_window_of_the_library_keeps_its_lining(name, side, wide, prefix, tmp_path):
    ifc, _ = house(prefix=prefix)
    library(ifc, name, "window", partition_type="SINGLE_PANEL")
    old = levels(ifc, name, side)
    assert checked(ifc, name, tmp=tmp_path, width_mm=wide, height_mm=1000)["problems"] == []
    new = levels(ifc, name, side)
    assert new[-1] - old[-1] == pytest.approx(wide - (1500 if name == "window" else 1200), abs=0.2)
    assert np.allclose(np.sort(np.diff(old))[:-1], np.sort(np.diff(new))[:-1], atol=0.15)  # all steps but the glass


@pytest.mark.parametrize("prefix", ["MILLI", None])
@pytest.mark.parametrize("opens", ["SINGLE_SWING_LEFT", "SINGLE_SWING_RIGHT", "DOUBLE_DOOR_SINGLE_SWING"])
def test_a_door_of_the_library_keeps_its_lining_and_handles(opens, prefix, tmp_path):
    ifc, _ = house(prefix=prefix)
    library(ifc, "door", "door", operation_type=opens)
    old = levels(ifc, "door", 2)
    assert checked(ifc, "door", tmp=tmp_path, width_mm=1200, height_mm=2300)["problems"] == []
    new = levels(ifc, "door", 2)
    assert new[-1] == pytest.approx(old[-1] + 200, abs=0.2)
    assert [z for z in old if z < 1200] == pytest.approx([z for z in new if z < 1200], abs=0.2)
