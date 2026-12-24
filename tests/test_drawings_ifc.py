"""TrueNorth and door swings end to end with the real ifcopenshell.draw: build a small model with blender/elements.py,
draw it with blender/drawings.py and measure the SVGs with blender/drawcheck.py (what the verifier uses).

Needs IfcOpenShell 0.9 (Bonsai's version) in the test's Python; skipped otherwise. The server's own environment has
0.8 for STEP reading, so on a normal install these tests skip and the Blender end-to-end jobs cover the same ground.
"""
import importlib
import json
import sys
from pathlib import Path
from xml.dom import minidom

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)
pytest.importorskip("ifcopenshell.draw")

import numpy as np  # noqa: E402
import ifcopenshell.api as api  # noqa: E402

for _m in ("project", "unit", "context", "root", "aggregate", "spatial", "geometry", "georeference", "type"):
    importlib.import_module(f"ifcopenshell.api.{_m}")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import drawcheck as dc  # noqa: E402
import drawings  # noqa: E402
import elements  # noqa: E402
from common import Resolver, matrix_mm  # noqa: E402

SCALE = 50


def build(true_north=None, doors=()):
    """A 6 x 4 m room of 200 mm walls (south wall first, walls run anticlockwise) with the given swing doors."""
    ifc = api.project.create_file(version="IFC4")
    project = api.root.create_entity(ifc, ifc_class="IfcProject", name="t")
    api.unit.assign_unit(ifc, units=[api.unit.add_si_unit(ifc, unit_type="LENGTHUNIT", prefix="MILLI")])
    model = api.context.add_context(ifc, context_type="Model")
    body = api.context.add_context(ifc, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW",
                                   parent=model)
    if true_north is not None:
        api.georeference.edit_true_north(ifc, true_north=true_north)
    site = api.root.create_entity(ifc, ifc_class="IfcSite")
    building = api.root.create_entity(ifc, ifc_class="IfcBuilding")
    storey = api.root.create_entity(ifc, ifc_class="IfcBuildingStorey", name="Ground")
    api.geometry.edit_object_placement(ifc, product=storey, matrix=matrix_mm([0, 0, 0]), is_si=True)
    storey.Elevation = 0.0
    api.aggregate.assign_object(ifc, relating_object=project, products=[site])
    api.aggregate.assign_object(ifc, relating_object=site, products=[building])
    api.aggregate.assign_object(ifc, relating_object=building, products=[storey])
    aliases = {"g": storey}
    corners = [(0, 0), (6000, 0), (6000, 4000), (0, 4000)]
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1])):
        aliases[f"w{i}"] = elements.wall(ifc, Resolver(ifc, {}, aliases), body, {
            "name": f"W{i}", "start_mm": list(a), "end_mm": list(b), "thickness_mm": 200, "height_mm": 2700,
            "container": "$g", "align": "left"})
    made = []
    for d in doors:
        f = {"name": d["name"], "host": d.get("host", "$w0"), "offset_mm": d["offset"], "width_mm": d.get("width", 900),
             "height_mm": 2100, "fill": {"ifc_class": "IfcDoor", "operation_type": d["op"], "opens_to": d["side"]}}
        made.append((elements.opening(ifc, Resolver(ifc, {}, aliases), body, f), d))
    return ifc, storey, made


def draw(ifc, tmp_path, views=("plans", "elevations")):
    return drawings.make(ifc, tmp_path, {"views": list(views), "scale": SCALE}, "t-r1", "t.ifc")


def view_group(path):
    doc = minidom.parse(str(path))
    tops = [g for g in doc.documentElement.childNodes if g.nodeType == 1 and g.tagName == "g"
            and g.getAttribute("class") in ("IfcBuildingStorey", "section")]
    assert len(tops) == 1
    return doc, tops[0]


def plane_axes(group):
    m = np.array(json.loads(group.getAttribute("ifc:plane")))
    return m[:3, 0], m[:3, 1], m[:3, 2]


def plan_offsets(group):
    """The serializer's own paper offset (fine for a test; the verifier fits it from the walls instead)."""
    m3 = json.loads(group.getAttribute("ifc:matrix3"))
    return m3[0][2], m3[1][2]


def local_box(el):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", False)
    v = np.array(ifcopenshell.geom.create_shape(s, el).geometry.verts).reshape(-1, 3) * 1000
    return v.min(0), v.max(0)


def placement(el):
    import ifcopenshell.util.placement as up
    return np.array(up.get_local_placement(el.ObjectPlacement), dtype=float)  # mm model: already mm


def test_without_true_north_names_and_no_arrow(tmp_path):
    ifc, _, _ = build()
    info = draw(ifc, tmp_path)
    assert "true_north_deg" not in info
    names = sorted(v["name"] for v in info["views"] if v["kind"] == "elevation")
    assert names == ["East elevation", "North elevation", "South elevation", "West elevation"]
    plan = next(v for v in info["views"] if v["kind"] == "plan")
    doc, g = view_group(tmp_path / plan["file"])
    u, w, _ = plane_axes(g)
    assert dc.north_arrows(doc.documentElement, u, w, dc.model_north(ifc)) == ([], [])
    assert "north_arrow" not in plan and "blender-mcp-north" not in (tmp_path / plan["file"]).read_text("utf-8")


@pytest.mark.parametrize("north", [30.0, -100.0, 0.0])
def test_true_north_names_elevations_and_draws_the_arrow(tmp_path, north):
    ifc, _, _ = build(true_north=north)
    info = draw(ifc, tmp_path)
    assert info["true_north_deg"] == pytest.approx(north)
    tn = dc.model_north(ifc)
    elevations = [v for v in info["views"] if v["kind"] == "elevation"]
    assert len({v["name"] for v in elevations}) == 4
    for v in elevations:  # each name worked out again from the camera's own axis
        _, g = view_group(tmp_path / v["file"])
        back = plane_axes(g)[2]
        assert v["name"] == dc.compass_name(back[:2], tn)[0] + " elevation"
        assert v["file"] == f"drawing-{drawings.slug(v['name'])}.svg"
    plan = next(v for v in info["views"] if v["kind"] == "plan")
    doc, g = view_group(tmp_path / plan["file"])
    u, w, _ = plane_axes(g)
    problems, rows = dc.north_arrows(doc.documentElement, u, w, tn)
    assert problems == [] and len(rows) == 1 and abs(rows[0]["error_deg"]) < 0.01
    # true north at 30 degrees anticlockwise from +Y: on the paper the arrow points up and to the left
    assert rows[0]["paper_deg"] == pytest.approx(90 + north, abs=0.01)


def test_true_north_30_names():
    tn = np.array([-0.5, 0.8660254])
    assert dc.compass_name((0, 1), tn)[0] == "North-east"  # +Y is 30 degrees east of true north
    assert dc.compass_name((1, 0), tn)[0] == "South-east"
    assert dc.compass_name((0, -1), tn)[0] == "South-west"
    assert dc.compass_name((-1, 0), tn)[0] == "North-west"
    assert [drawings.face_name(f, 30.0) for f in ("North", "East", "South", "West")] == \
        ["North-east", "South-east", "South-west", "North-west"]


DOORS = [{"name": "D-LL", "offset": 600, "op": "SINGLE_SWING_LEFT", "side": "left"},
         {"name": "D-RL", "offset": 2000, "op": "SINGLE_SWING_RIGHT", "side": "left"},
         {"name": "D-LR", "offset": 3400, "op": "SINGLE_SWING_LEFT", "side": "right"},
         {"name": "D-RR", "offset": 4800, "op": "SINGLE_SWING_RIGHT", "side": "right", "width": 800}]


def swings(ifc, tmp_path, made, swap=False):
    info = draw(ifc, tmp_path, views=("plans",))
    plan = info["views"][0]
    _, g = view_group(tmp_path / plan["file"])
    u, w, _ = plane_axes(g)
    point, direction = dc.to_paper(u, w, SCALE, *plan_offsets(g))
    out = {}
    for el, d in made:
        groups = [x for x in g.getElementsByTagName("g") if x.getAttribute("ifc:guid") == el.GlobalId]
        pts = [q for x in groups for p in x.getElementsByTagName("path") for q in dc.path_vertices(p.getAttribute("d"))]
        op = d["op"]
        if swap:
            op = "SINGLE_SWING_RIGHT" if op == "SINGLE_SWING_LEFT" else "SINGLE_SWING_LEFT"
        lo, hi = local_box(el)
        hinge, c, o, r = dc.door_swing(lo, hi, placement(el), op)
        out[d["name"]] = dc.swing_match(pts, point(hinge), direction(c), direction(o), r / SCALE, 0.4)
    return out


def test_door_swings_are_drawn_at_each_door(tmp_path):
    ifc, _, made = build(doors=DOORS)
    for el, d in made:
        ty = ifcopenshell.util.element.get_type(el)
        assert ty.OperationType == d["op"] and el.OperationType == d["op"]
        lo, hi = local_box(el)
        assert hi[0] - lo[0] == pytest.approx(d.get("width", 900), abs=0.5)  # no casing: the door is the opening
        open_dir = placement(el)[:3, 1]
        assert open_dir[1] == pytest.approx(1 if d["side"] == "left" else -1)  # south wall: its left is +Y
    assert len(ifc.by_type("IfcDoorType")) == 2  # one type per operation type, shared
    for name, (ok, info) in swings(ifc, tmp_path, made).items():
        assert ok, (name, info)


def test_a_mislabelled_swing_is_caught(tmp_path):
    ifc, _, made = build(doors=DOORS)
    for name, (ok, info) in swings(ifc, tmp_path, made, swap=True).items():
        assert not ok, (name, info)


def test_plain_doors_are_unchanged(tmp_path):
    """No operation_type: the old 60 mm block, no type, no swing (existing jobs build the same model)."""
    ifc, _, _ = build()
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    wall = next(w for w in ifc.by_type("IfcWall") if w.Name == "W0")
    el = elements.opening(ifc, Resolver(ifc, {}, {"w": wall}), body, {
        "name": "D", "host": "$w", "offset_mm": 1000, "width_mm": 900, "height_mm": 2100, "fill": {"ifc_class": "IfcDoor"}})
    lo, hi = local_box(el)
    assert hi - lo == pytest.approx([900, 60, 2100], abs=0.01)
    assert ifcopenshell.util.element.get_type(el) is None and el.OperationType is None


# ---- paper and rooms

def sheets(tmp_path, info):
    return [minidom.parse(str(tmp_path / v["file"])).documentElement for v in info["views"]]


def test_the_set_goes_on_one_standard_size(tmp_path):
    ifc, _, _ = build()
    info = drawings.make(ifc, tmp_path, True, "t-r1", "t.ifc")
    assert (info["scale"], info["paper"]) == (100, "A4")
    assert all(dc.sheet_problems(root, "A4") == [] for root in sheets(tmp_path, info))


@pytest.mark.parametrize("paper,scale", [("A4", 50), ("A2", 20)])
def test_a_named_size_picks_its_scale(tmp_path, paper, scale):
    ifc, _, _ = build()
    info = drawings.make(ifc, tmp_path, {"paper": paper}, "t-r1", "t.ifc")
    assert (info["scale"], info["paper"]) == (scale, paper)
    for root in sheets(tmp_path, info):
        assert dc.sheet_problems(root, paper) == [] and dc.title_fields(root)["scale"] == f"1:{scale}"


def test_a_scale_that_does_not_fit_is_refused_with_a_way_out(tmp_path):
    ifc, _, _ = build()
    with pytest.raises(ValueError, match="A4 at 1:10.*paper A"):
        drawings.make(ifc, tmp_path, {"paper": "A4", "scale": 10, "views": ["plans"]}, "t-r1", "t.ifc")


def test_fit_still_cuts_the_sheet_to_the_drawing(tmp_path):
    ifc, _, _ = build()
    info = drawings.make(ifc, tmp_path, {"paper": "fit", "views": ["plans"]}, "t-r1", "t.ifc")
    root, = sheets(tmp_path, info)
    assert info["paper"] == "fit" and dc.paper_name(root) is None and dc.sheet_problems(root, None) == []


def test_a_room_gets_its_clear_size(tmp_path):
    ifc, _, _ = build(doors=[{"name": "D", "offset": 1000, "op": "SINGLE_SWING_LEFT", "side": "left"}])
    info = draw(ifc, tmp_path, views=("plans",))
    sizes = [d["mm"] for d in dc.dims(sheets(tmp_path, info)[0])]
    assert sizes.count(5600) == 1 and sizes.count(3600) == 1


# ---- the door and window schedule

TWO = [{"name": "A", "offset": 1000, "op": "SINGLE_SWING_LEFT", "side": "left"}, {"name": "B", "offset": 1000, "op": "SINGLE_SWING_LEFT", "side": "left", "host": "$w2"}]


def test_doors_are_tagged_and_listed(tmp_path):
    import schedulecheck as sd
    ifc, _, made = build(doors=TWO)
    info = draw(ifc, tmp_path, views=("plans",))
    assert [v["kind"] for v in info["views"]] == ["plan", "schedule"]
    plan, table = sheets(tmp_path, info)
    assert [t["mark"] for t in sd.tags(plan)] == ["D1", "D1"]
    assert sd.printed([table]) == [("D1", {"mark": "D1", "words": "Single swing, hinged left", "width": "900", "height": "2100",
                                           "where": "Ground 2", "quantity": "2"})]
    assert set(sd.read_csv(tmp_path / "schedule.csv")["D1"]["guids"]) == {el.GlobalId for el, _ in made}
    assert [dc.title_fields(r)["sheet"] for r in (plan, table)] == ["1 of 2", "2 of 2"] and "scale" not in dc.title_fields(table)


@pytest.mark.parametrize("spec,doors", [({"views": ["plans"], "schedule": False}, TWO), ({"views": ["elevations"]}, TWO), ({"views": ["plans"]}, ())])
def test_no_schedule_when_it_is_off_or_there_is_nothing_to_list(tmp_path, spec, doors):
    ifc, _, _ = build(doors=doors)
    info = drawings.make(ifc, tmp_path, {**spec, "scale": 50}, "t-r1", "t.ifc")
    assert all(v["kind"] != "schedule" for v in info["views"]) and not (tmp_path / "schedule.csv").exists()


def test_a_schedule_cut_to_size_and_a_plan_note(tmp_path):
    ifc, _, _ = build(doors=TWO)
    info = drawings.make(ifc, tmp_path, {"views": ["plans"], "paper": "fit", "scale": 50}, "t-r1", "t.ifc")
    plan, table = sheets(tmp_path, info)
    assert dc.sheet_problems(table, None) == []
    said = [t.firstChild.data for t in plan.getElementsByTagName("text") if t.getAttribute("class") == "blender-mcp-note"]
    assert said == [drawings.PLAN_NOTE]


# ---- openings in slanting and curved walls

def angled_room(version="IFC4"):
    """A room with one corner cut off by a slanting wall with a window, and a curved wall with a door inside it."""
    from test_elements_ifc import model
    ifc, make = model(version)
    corners = [(0, 0), (6000, 0), (9000, 3000), (9000, 7000), (0, 7000)]
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1])):
        make("wall", f"w{i}", container="$g", start_mm=list(a), end_mm=list(b), thickness_mm=250, height_mm=2700, align="left")
    make("wall", "c", container="$g", start_mm=[250, 3000], through_mm=[2600, 3900], end_mm=[3600, 6750], thickness_mm=150, height_mm=2700)
    make("opening", host="$w1", offset_mm=1500, width_mm=1200, height_mm=1300, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    make("opening", host="$c", offset_mm=1800, width_mm=900, height_mm=2100, fill={"ifc_class": "IfcDoor"})
    return ifc


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_openings_in_slanting_and_curved_walls_are_dimensioned(tmp_path, version):
    info = draw(angled_room(version), tmp_path, views=("plans",))
    found = dc.dims(sheets(tmp_path, info)[0])
    beside = [d["mm"] for d in found if d["angled"]]
    assert all(note in sheets(tmp_path, info)[0].toxml().replace("&apos;", "'") for note in (drawings.ANGLED_NOTE, drawings.CURVED_NOTE))
    bent = [d["mm"] for d in found if d["curved"]]
    assert beside.count(1200) == 1 and len(beside) >= 5 and any(900 <= mm <= 906 for mm in bent)
    assert len(dc.radii(sheets(tmp_path, info)[0])) == 1
    assert dc.dim_problems([d for d in found if d["angled"]], info["scale"], {}) == []
