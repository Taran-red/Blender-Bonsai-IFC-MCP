"""Stairs with landings, roofs with wings and curved walls as real IFC, measured from their geometry with the verifier's
code. Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise."""
import sys
from pathlib import Path

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.placement as up  # noqa: E402
import ifcopenshell.validate  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_elements_ifc import mesh, model, whole  # noqa: E402
import elementcheck as ec  # noqa: E402
import elements  # noqa: E402
import railcheck as rc  # noqa: E402

KINDS = [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")]
ARC = {"start_mm": [4000, 0], "through_mm": [2828.427, 2828.427], "end_mm": [0, 4000]}


def turned_back(verts, at, z, deg):
    a = np.radians(deg)
    return (verts - [*at, z]) @ np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("landings,kind", [
    ([{"after": 8, "turn": "left"}], "QUARTER_TURN_STAIR"),
    ([{"after": 9, "turn": "half_right", "gap_mm": 200, "length_mm": 1100}], "HALF_TURN_STAIR"),
    ([{"after": 9, "turn": "none"}], "TWO_STRAIGHT_RUN_STAIR"),
    ([{"after": 6, "turn": "left"}, {"after": 12, "turn": "left"}], "TWO_QUARTER_TURN_STAIR")])
def test_a_stair_with_landings(version, prefix, landings, kind):
    ifc, make = model(version, prefix)
    el = make("stair", "s", container="$g", start_mm=[1000, 2000], direction_deg=30, height_mm=3000, width_mm=1000, landings=landings)
    v, t = whole(el)
    plain = [{k.removesuffix("_mm"): x for k, x in p.items()} for p in landings]
    assert ec.stair_walk(turned_back(v, (1000, 2000), 0, 30), t, 17, 3000, 280, 1000, plain)["problems"] == []
    parts = ue.get_parts(el)
    flights, slabs = [p for p in parts if p.is_a("IfcStairFlight")], [p for p in parts if p.is_a("IfcSlab")]
    assert len(flights) == len(landings) + 1 and [s.PredefinedType for s in slabs] == ["LANDING"] * len(landings)
    risers = "NumberOfRisers" if hasattr(flights[0], "NumberOfRisers") else "NumberOfRiser"
    assert sum(getattr(f, risers) for f in flights) == 17
    assert (el.ShapeType if version == "IFC2X3" else el.PredefinedType) == kind


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("shape", ["gable", "hip"])
def test_an_l_shaped_roof(version, prefix, shape):
    wings = [{"side": "+y", "offset_mm": 0, "width_mm": 4000, "length_mm": 3000}]
    ifc, make = model(version, prefix)
    el = make("roof", "r", container="$u", shape=shape, corner_mm=[500, 700], size_mm=[10000, 6000], base_mm=2700,
              pitch_deg=35, thickness_mm=200, overhang_mm=400, rotation_z_deg=20, wings=wings,
              **({"gable_wall_mm": 200} if shape == "gable" else {}))
    v, t = whole(el)
    m = ec.roof(turned_back(v, (500, 700), 5700, 20), t, shape, 10000, 6000, 35, 200, 400,
                wings=[{k.removesuffix("_mm"): x for k, x in w.items()} for w in wings])
    assert m["problems"] == []
    assert [w.Name for w in ifc.by_type("IfcWall")] == ([] if shape == "hip" else ["r Gable -x", "r Gable +x", "r Gable Wing 1"])


def test_a_wing_gable_stands_inside_its_outline():
    _, make = model()
    make("roof", "r", container="$g", shape="gable", corner_mm=[0, 0], size_mm=[10000, 6000], base_mm=0, pitch_deg=45,
         thickness_mm=200, gable_wall_mm=250, wings=[{"side": "+y", "offset_mm": 1000, "width_mm": 4000, "length_mm": 3000}])
    ifc = _
    v, _ = mesh(next(w for w in ifc.by_type("IfcWall") if w.Name.endswith("Wing 1")))
    assert v.min(0) == pytest.approx([1000, 8750, 0], abs=0.5) and v.max(0) == pytest.approx([5000, 9000, 2000], abs=0.5)


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("align", ["left", "right", "center"])
def test_a_curved_wall(version, prefix, align):
    ifc, make = model(version, prefix)
    el = make("wall", "w", container="$u", thickness_mm=250, height_mm=2700, align=align, **ARC)
    v, _ = mesh(el)
    m = ec.curved_wall(v - [0, 0, 3000], ARC["start_mm"], ARC["through_mm"], ARC["end_mm"], 250, 2700, align)
    assert m["problems"] == []


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("back", [False, True])
def test_openings_follow_the_curve(version, prefix, back):
    ifc, make = model(version, prefix)
    a = {**ARC, "start_mm": ARC["end_mm"], "end_mm": ARC["start_mm"]} if back else ARC
    make("wall", "w", container="$g", thickness_mm=250, height_mm=2700, **a)
    make("opening", "n", host="$w", offset_mm=2000, width_mm=1200, sill_mm=900, height_mm=1200, fill={"ifc_class": "IfcWindow"})
    door = make("opening", "d", host="$w", offset_mm=4500, width_mm=900, height_mm=2100,
                fill={"ifc_class": "IfcDoor", "operation_type": "SINGLE_SWING_LEFT", "opens_to": "right"})
    v, t = mesh(ifc.by_type("IfcWall")[0])
    asked = [{"name": "n", "offset": 2000, "width": 1200, "sill": 900, "height": 1200},
             {"name": "d", "offset": 4500, "width": 900, "sill": 0, "height": 2100}]
    where = (a["start_mm"], a["through_mm"], a["end_mm"], 250, 2700, "center")
    assert ec.curved_openings(v, t, *where, asked) == []
    assert ec.curved_openings(v, t, *where, [{**asked[0], "offset": 2100}, asked[1]])
    at = np.array(up.get_local_placement(door.ObjectPlacement), float)
    middle = mesh(door)[0]
    assert np.hypot(*((middle.min(0) + middle.max(0)) / 2)[:2]) == pytest.approx(4000, abs=60)
    out = at[:2, 1] @ (at[:2, 3] / np.linalg.norm(at[:2, 3]))  # this wall's right is the outside, unless walked back
    assert out == pytest.approx(-1 if back else 1, abs=0.02)


def test_an_opening_past_the_end_of_a_curved_wall():
    _, make = model()
    make("wall", "w", container="$g", thickness_mm=250, height_mm=2700, **ARC)
    with pytest.raises(ValueError, match="6283 mm long"):  # a quarter of a 4 m circle
        make("opening", "n", host="$w", offset_mm=5600, width_mm=1200, height_mm=1200)


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_the_new_shapes_are_valid_ifc(version):
    ifc, make = model(version)
    make("wall", "w", container="$g", thickness_mm=250, height_mm=2700, **ARC)
    make("opening", "n", host="$w", offset_mm=2000, width_mm=1200, sill_mm=900, height_mm=1200, fill={"ifc_class": "IfcWindow"})
    make("stair", "s", container="$g", start_mm=[0, 0], height_mm=3000, width_mm=1000, landings=[{"after": 9, "turn": "half_left"}])
    make("roof", "r", container="$u", shape="hip", corner_mm=[0, 0], size_mm=[10000, 6000], base_mm=0, pitch_deg=30, thickness_mm=200,
         wings=[{"side": "-x", "offset_mm": 0, "width_mm": 4000, "length_mm": 3000}])
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    # IFC2X3 wants an owner history on everything; the worker fills those in at the end of a job.
    assert [s["message"] for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_curved_wall_quantities():
    ifc, make = model()
    el = make("wall", "w", container="$g", thickness_mm=250, height_mm=2700, **ARC)
    q = elements.curved_quantities(ifc, el)
    assert q == {"length": pytest.approx(6.2832, abs=1e-3), "thickness": pytest.approx(0.25), "height": pytest.approx(2.7)}
    assert elements.curved_quantities(ifc, make("wall", "v", container="$g", start_mm=[0, 0], end_mm=[1, 3000],
                                                thickness_mm=250, height_mm=2700)) is None


# ---- railings

L_STAIR = {"start_mm": [1000, 2000], "direction_deg": 30, "height_mm": 3000, "width_mm": 1000, "align": "left",
           "landings": [{"after": 8, "turn": "left"}]}


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("side", ["left", "right"])
def test_a_railing_on_a_stair(version, prefix, side):
    ifc, make = model(version, prefix)
    make("stair", "s", container="$u", **L_STAIR)
    el = make("railing", "r", on="$s", side=side, height_mm=900)
    assert el.is_a("IfcRailing") and el.PredefinedType == "GUARDRAIL" and ue.get_container(el).Name == "Upper"
    v, t = mesh(el)
    v = turned_back(v, (1000, 2000), 3000, 30) - [0, 500, 0]  # align left: the stair lies left of its line
    m = rc.on_stair(v, t, 17, 3000, 280, 1000, [{"after": 8, "turn": "left"}], side, 900, 100)
    assert m["problems"] == [] and m["height_mm"] == pytest.approx(900, abs=1)


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_railing_along_a_path(version, prefix):
    ifc, make = model(version, prefix)
    path = [[1000, 1000], [5000, 1000], [5000, 2500]]
    v, t = mesh(make("railing", "r", container="$u", path_mm=path, height_mm=1100, gap_mm=80, base_mm=50))
    assert rc.along_path(v - [0, 0, 3050], t, path, False, 1100, 80)["problems"] == []


def test_a_railing_needs_a_stair_this_job_made():
    ifc, make = model()
    make("slab", "f", container="$g", outline_mm=[[0, 0], [1000, 0], [1000, 1000]], depth_mm=100)
    with pytest.raises(ValueError, match="stair or ramp feature"):
        make("railing", "r", on="$f", side="left")


@pytest.mark.parametrize("version", ["IFC4", "IFC2X3"])
def test_railings_are_valid_ifc(version):
    ifc, make = model(version)
    make("stair", "s", container="$g", **L_STAIR)
    make("railing", "a", on="$s", side="left")
    make("railing", "b", container="$u", path_mm=[[0, 0], [3000, 0], [3000, 2000], [0, 2000]], closed=True)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert [s["message"] for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_a_railings_length_follows_its_slope():
    ifc, make = model("IFC4", None)
    make("stair", "s", container="$g", start_mm=[0, 0], height_mm=3000, width_mm=1000)
    assert elements.railing_length(make("railing", "a", on="$s", side="left")) == pytest.approx(16 * np.hypot(.28, 3 / 17), abs=1e-4)
    assert elements.railing_length(make("railing", "b", container="$u", path_mm=[[0, 0], [3000, 0]])) == pytest.approx(3)
