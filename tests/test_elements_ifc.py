"""Stairs, roofs and slab openings as real IFC, in millimetre and metre models and in IFC2X3, measured from their
geometry with the verifier's code; and what the drawings do with a building of two storeys.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_drawings_ifc.py; skipped otherwise.
"""
import importlib
import math
import sys
from pathlib import Path
from xml.dom import minidom

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402
import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.geom  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402

for _m in ("project", "unit", "context", "root", "aggregate", "spatial", "geometry", "type", "feature", "pset", "owner"):
    importlib.import_module(f"ifcopenshell.api.{_m}")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import elementcheck as ec  # noqa: E402
import elements  # noqa: E402
from common import Resolver, matrix_mm  # noqa: E402


def model(version="IFC4", prefix="MILLI"):
    ifc = api.project.create_file(version=version)
    if version == "IFC2X3":  # real files have a user and an application; the API needs them for every new element
        person, org = api.owner.add_person(ifc), api.owner.add_organisation(ifc)
        api.owner.add_person_and_organisation(ifc, person=person, organisation=org)
        api.owner.add_application(ifc)
    project = api.root.create_entity(ifc, ifc_class="IfcProject", name="t")
    api.unit.assign_unit(ifc, units=[api.unit.add_si_unit(ifc, unit_type="LENGTHUNIT", **({"prefix": prefix} if prefix else {})),
                                     api.unit.add_si_unit(ifc, unit_type="AREAUNIT"), api.unit.add_si_unit(ifc, unit_type="VOLUMEUNIT")])
    ctx = api.context.add_context(ifc, context_type="Model")
    body = api.context.add_context(ifc, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
    building = api.root.create_entity(ifc, ifc_class="IfcBuilding")
    site = api.root.create_entity(ifc, ifc_class="IfcSite")
    api.aggregate.assign_object(ifc, relating_object=project, products=[site])
    api.aggregate.assign_object(ifc, relating_object=site, products=[building])
    aliases = {}
    for alias, name, z in (("g", "Ground", 0), ("u", "Upper", 3000)):
        st = api.root.create_entity(ifc, ifc_class="IfcBuildingStorey", name=name)
        api.geometry.edit_object_placement(ifc, product=st, matrix=matrix_mm([0, 0, z]), is_si=True)
        st.Elevation = elements.model_units(ifc, float(z))
        api.aggregate.assign_object(ifc, relating_object=building, products=[st])
        aliases[alias] = st

    def make(op, alias=None, **f):
        el = (getattr(elements, op, None) or getattr(importlib.import_module("dormerparts"), op))(ifc, Resolver(ifc, {}, aliases), body, {"name": alias or op, **f})
        if alias:
            aliases[alias] = el
        return el
    return ifc, make


def mesh(el):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    g = ifcopenshell.geom.create_shape(s, el).geometry
    return np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)


def whole(el):
    vs, fs, n = [], [], 0
    for p in ue.get_parts(el):
        v, f = mesh(p)
        vs.append(v)
        fs.append(f + n)
        n += len(v)
    return np.vstack(vs), np.vstack(fs)


def local(verts, at, turn_deg):
    a = np.radians(turn_deg)
    return (verts - at) @ np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])


MODELS = [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI"), ("IFC2X3", None)]


@pytest.mark.parametrize("version,prefix", MODELS)
def test_a_turned_stair_measures_right(version, prefix):
    ifc, make = model(version, prefix)
    el = make("stair", container="$u", start_mm=[2000, 1000], direction_deg=30, align="left", width_mm=900, height_mm=2900,
              going_mm=270, base_mm=50)
    v, f = whole(el)
    m = ec.stair(local(v, [2000, 1000, 3050], 30) - [0, 450, 0], f, 17, 2900, 270, 900)
    assert m["problems"] == []
    flight = ue.get_parts(el)[0]
    assert flight.RiserHeight == pytest.approx(elements.model_units(ifc, 2900 / 17))
    assert flight.NumberOfTreads == 16 and ue.get_container(el).Name == "Upper"


@pytest.mark.parametrize("version,prefix", MODELS)
@pytest.mark.parametrize("shape,kw", [("gable", {}), ("gable", {"ridge": "y"}), ("hip", {}), ("shed", {"low_side": "+x"})])
def test_a_turned_roof_measures_right(version, prefix, shape, kw):
    ifc, make = model(version, prefix)
    extra = {} if shape == "hip" else {"gable_wall_mm": 200}
    el = make("roof", container="$u", shape=shape, corner_mm=[500, 700], size_mm=[8000, 6000], rotation_z_deg=20,
              base_mm=2500, pitch_deg=30, thickness_mm=180, overhang_mm=400, **kw, **extra)
    v, f = whole(el)
    m = ec.roof(local(v, [500, 700, 5500], 20), f, shape, 8000, 6000, 30, 180, 400, **kw)
    assert m["problems"] == [], m
    walls = ifc.by_type("IfcWall")
    assert len(walls) == {"gable": 2, "hip": 0, "shed": 3}[shape]
    roof_mesh = (local(v, [500, 700, 5500], 20), f)
    for w in walls:  # each closes the gap: level foot on the wall tops, never above the roof's underside
        wv = local(mesh(w)[0], [500, 700, 5500], 20)
        assert wv[:, 2].min() == pytest.approx(0, abs=0.1) and wv[:, 0].min() > -0.1 and wv[:, 0].max() < 8000.1
        inner = wv + (np.array([4000, 3000, 0]) - wv) * [1e-4, 1e-4, 0]
        for x, y, z in inner[wv[:, 2] > 1]:
            assert z <= ec.vertical_hits(*roof_mesh, x, y)[0] + 1


@pytest.mark.parametrize("version,prefix", MODELS)
def test_a_slab_opening_goes_right_through(version, prefix):
    ifc, make = model(version, prefix)
    slab = make("slab", "s", container="$u", outline_mm=[[0, 0], [8000, 0], [8000, 6000], [0, 6000]], depth_mm=200)
    make("slab_opening", host="$s", outline_mm=[[1000, 1000], [4000, 1000], [4000, 2000], [1000, 2000]])
    m = mesh(slab)
    assert len(ec.vertical_hits(*m, 2500, 1500)) == 0 and list(ec.vertical_hits(*m, 5000, 1500)) == pytest.approx([2800, 3000])
    with pytest.raises(ValueError, match="outside its host"):
        make("slab_opening", host="$s", outline_mm=[[7000, 1000], [9000, 1000], [9000, 2000]])


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_the_new_elements_are_valid_ifc(version):
    ifc, make = model(version)
    make("slab", "s", container="$u", outline_mm=[[0, 0], [8000, 0], [8000, 6000], [0, 6000]], depth_mm=200)
    make("slab_opening", host="$s", outline_mm=[[1000, 1000], [4000, 1000], [4000, 2000]])
    make("stair", container="$g", start_mm=[1000, 1500], width_mm=900, height_mm=3000)
    make("roof", container="$u", shape="gable", corner_mm=[0, 0], size_mm=[8000, 6000], base_mm=2500, pitch_deg=30,
         thickness_mm=180, gable_wall_mm=200)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    # IFC2X3 wants an owner history on everything; the worker fills those in at the end of a job.
    assert [s["message"] for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_a_sloping_slab_is_measured_along_its_slope():
    ifc, make = model()
    el = make("roof", container="$u", shape="gable", corner_mm=[0, 0], size_mm=[8000, 6000], base_mm=2500, pitch_deg=60,
              thickness_mm=200)
    q = elements.sloped_quantities(ifc, ue.get_parts(el)[0])  # 8 m x 3 m on plan; twice that on the slope
    assert q["area"] == pytest.approx(48) and q["thickness"] == pytest.approx(0.2)
    assert (q["length"], q["width"], q["perimeter"]) == pytest.approx((8, 6, 28))


def test_an_upper_plan_leaves_out_the_door_below(tmp_path):
    pytest.importorskip("ifcopenshell.draw")
    import drawings
    ifc, make = model()
    for st, tag in (("$g", "g"), ("$u", "u")):
        for i, (a, b) in enumerate((([0, 0], [6000, 0]), ([6000, 0], [6000, 4000]), ([6000, 4000], [0, 4000]), ([0, 4000], [0, 0]))):
            make("wall", f"{tag}{i}", container=st, start_mm=a, end_mm=b, thickness_mm=200, height_mm=2700, align="left")
    for host, name in (("$g0", "Below"), ("$u2", "Above")):
        make("opening", name, host=host, offset_mm=1000, width_mm=900, height_mm=2100,
             fill={"ifc_class": "IfcDoor", "operation_type": "SINGLE_SWING_LEFT"})
    out = drawings.make(ifc, tmp_path, {"views": ["plans"], "scale": 50}, "t-r1", "t.ifc")
    drawn = {v["name"]: {g.getAttribute("ifc:name") for g in minidom.parse(str(tmp_path / v["file"])).getElementsByTagName("g")
                         if g.getAttribute("class") == "IfcDoor"} for v in out["views"] if v["kind"] == "plan"}
    assert drawn == {"Plan Ground": {"Below"}, "Plan Upper": {"Above"}}


# ---- columns and beams

@pytest.mark.parametrize("version,prefix", MODELS)
def test_columns_and_beams_measure_right(version, prefix):
    import framecheck as fc
    ifc, make = model(version, prefix)
    c = make("column", container="$u", at_mm=[1000, 2000], base_mm=100, height_mm=2600, rotation_z_deg=30, profile="HEA 200", material="S355")
    v, f = mesh(c)
    assert fc.member(local(v, [1000, 2000, 3100], 30), f, "HEA200", 2600)["problems"] == []
    b = make("beam", container="$u", start_mm=[0, 0], end_mm=[3000, 4000], top_mm=2800, profile={"shape": "rectangle", "width_mm": 200, "depth_mm": 400})
    v, f = mesh(b)
    own = (v - [0, 0, 3000 + 2800 - 200]) @ np.array([[-0.8, 0, 0.6], [0.6, 0, 0.8], [0, 1, 0]])
    assert fc.member(own, f, {"shape": "rectangle", "width": 200, "depth": 400}, 5000)["problems"] == []
    assert (c.is_a(), b.is_a()) == ("IfcColumn", "IfcBeam") and ue.get_container(b).Name == "Upper"
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


def sloped(v, start, end, depth):
    """World corners in a sloping beam's own axes, from its two top points: x to its left, y up from its middle, z along it."""
    a, b = np.array(start, float), np.array(end, float)
    z = (b - a) / np.linalg.norm(b - a)
    x = np.cross([0, 0, 1], z) / np.linalg.norm(np.cross([0, 0, 1], z))
    return (v - a) @ np.array([x, np.cross(z, x), z]).T + [0, depth / 2, 0]


@pytest.mark.parametrize("version,prefix", MODELS)
@pytest.mark.parametrize("rise", [1500, -2500])
@pytest.mark.parametrize("cut", ["square", "plumb"])
def test_a_sloping_beam_measures_right(version, prefix, rise, cut):
    import framecheck as fc
    ifc, make = model(version, prefix)
    b = make("beam", container="$u", start_mm=[1000, 0], end_mm=[4000, 4000], top_mm=2800, end_top_mm=2800 + rise, cut=cut, profile="IPE200", material="S355")
    v, f = mesh(b)
    long, lean = math.hypot(5000, rise), rise / 5000
    own = sloped(v, (1000, 0, 5800), (4000, 4000, 5800 + rise), 200)
    assert fc.member(own, f, "IPE200", long, lean if cut == "plumb" else 0.0)["problems"] == []
    assert fc.member(own, f, "IPE200", long, 0.0 if cut == "plumb" else lean)["problems"] != [], "and the other cut is told from it"
    flat = (v[:, :2] - [1000, 0]) @ [0.6, 0.8]
    if cut == "plumb":
        assert abs(flat.min()) < 0.5 and abs(flat.max() - 5000) < 0.5
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


@pytest.mark.parametrize("profile", [{"shape": "pipe", "diameter_mm": 88.9, "wall_mm": 5}, {"shape": "circle", "diameter_mm": 60},
                                     {"shape": "box", "width_mm": 100, "depth_mm": 150, "wall_mm": 6}, {"shape": "rectangle", "width_mm": 45, "depth_mm": 220}])
def test_other_sections_with_plumb_ends(profile):
    import framecheck as fc
    ifc, make = model()
    b = make("beam", kind="brace", cut="plumb", container="$g", start_mm=[0, 0], end_mm=[0, 3000], top_mm=300, end_top_mm=3300, profile=profile)
    said = {k.removesuffix("_mm"): v for k, v in profile.items()}
    v, f = mesh(b)
    assert fc.member(sloped(v, (0, 0, 300), (0, 3000, 3300), fc.expected(said)[1]), f, said, 3000 * math.sqrt(2), 1.0)["problems"] == []


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_rafters_and_braces_are_members_and_rafters_meet_at_the_ridge(version):
    ifc, make = model(version)
    ends = {"container": "$g", "top_mm": 3000, "end_top_mm": 5000, "profile": {"shape": "rectangle", "width_mm": 80, "depth_mm": 200}}
    left, right = make("beam", kind="rafter", start_mm=[0, 0], end_mm=[4000, 0], **ends), make("beam", kind="rafter", start_mm=[8000, 0], end_mm=[4000, 0], **ends)
    brace, plain = make("beam", kind="brace", start_mm=[0, 3000], end_mm=[4000, 3000], **ends), make("beam", start_mm=[0, 6000], end_mm=[4000, 6000], **ends)
    assert [e.is_a() for e in (left, brace, plain)] == ["IfcMember", "IfcMember", "IfcBeam"]
    assert [ue.get_predefined_type(ue.get_type(e)) for e in (left, brace, plain)] == ["RAFTER", "BRACE", "BEAM"]
    assert ue.get_type(left) == ue.get_type(right) != ue.get_type(brace)
    assert abs(mesh(left)[0][:, 0].max() - 4000) < 0.5 and abs(mesh(right)[0][:, 0].min() - 4000) < 0.5, "they touch, and don't run into each other"
    assert mesh(brace)[0][:, 0].max() > 4050, "square ends reach past the point their top ends at"


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_a_plan_says_what_its_dimensions_run_between(version, tmp_path):
    pytest.importorskip("ifcopenshell.draw")
    import drawings
    ifc, make = model(version)
    for i in range(2):
        make("column", container="$g", at_mm=[5000 * i, 0], height_mm=3000, profile="HEA200")
    make("wall", container="$u", start_mm=[0, 0], end_mm=[5000, 0], thickness_mm=200, height_mm=2700)
    said = {}
    for v in drawings.make(ifc, tmp_path, {"views": ["plans"]}, "t-r1", "t.ifc")["views"]:
        said[v["name"]] = [t.firstChild.data for t in minidom.parse(str(tmp_path / v["file"])).getElementsByTagName("text")
                           if t.getAttribute("class") == "blender-mcp-note"]
    assert said == {"Plan Ground": [drawings.COLUMNS_NOTE], "Plan Upper": [drawings.PLAN_NOTE]}


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_the_same_member_shares_one_type(version):
    ifc, make = model(version)
    same = [make("column", container="$g", at_mm=[1000 * i, 0], height_mm=3000 + i, profile="HEA200", material="S355") for i in range(3)]
    other = make("column", container="$g", at_mm=[9000, 0], height_mm=3000, profile="HEA200", material="S235")
    bare = make("beam", container="$g", start_mm=[0, 0], end_mm=[3000, 0], top_mm=3000, profile="HEA200")
    types = [ue.get_type(e) for e in (*same, other, bare)]
    assert len(set(types[:3])) == 1 and len(set(types)) == 3 and types[0].Name == "HEA200"
    assert [m.Name for m in ue.get_materials(same[1])] == ["S355"] and not any(ue.get_materials(bare))  # none given, none made up
    if version == "IFC4":
        assert ue.get_material(same[0], should_skip_usage=True).is_a("IfcMaterialProfileSet")
