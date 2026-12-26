"""Dormers and roof windows as real IFC, measured with the verifier's code (dormercheck.py), and that code against faults put in by hand.
Needs IfcOpenShell 0.9 (Bonsai's version) like test_shapes_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_shapes_ifc import KINDS, mesh, model  # noqa: I001  (skips without IfcOpenShell 0.9)

import dormercheck as dc  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402

ASK = {"at_mm": [4000, 1200], "width_mm": 2000, "window_width_mm": 1200, "window_height_mm": 1000}
SAID = {"at": (4000, 1200), "width": 2000, "glass": (1200, 1000), "sill": 150, "head": 100, "wall": 150, "overhang": 150}


def house(version="IFC4", prefix="MILLI", **roof):
    ifc, make = model(version, prefix)
    make("roof", "r", container="$u", **{"shape": "gable", "corner_mm": [0, 0], "size_mm": [12000, 11000], "base_mm": 2700, "pitch_deg": 40, "thickness_mm": 200, "overhang_mm": 400, **roof})
    return ifc, make


def measured(ifc, name="d", **said):
    named = {e.Name: e for e in ifc.by_type("IfcElement")}
    slabs = {s.Name: mesh(s) for s in ifc.by_type("IfcSlab")}
    main = next(s.Name for s in ifc.by_type("IfcSlab") if any(r.RelatedOpeningElement.Name == f"Opening {name}" for r in s.HasOpenings))
    walls = {"front": mesh(named[f"{name} front"]), "left": mesh(named[f"{name} left side"]), "right": mesh(named[f"{name} right side"])}
    return slabs[main], slabs, walls, mesh(named[f"{name} window"]), {**SAID, "shape": "gable", **said}


def valid(ifc):
    if ifc.schema == "IFC2X3":  # the worker does this at the end of every job
        for rel in ifc.by_type("IfcRelFillsElement"):
            rel.OwnerHistory = ifc.by_type("IfcOwnerHistory")[0]
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert not log.statements, log.statements[:2]


def problems(ifc, name="d", **said):
    main, slabs, walls, window, asked = measured(ifc, name, **said)
    return dc.dormer(main, slabs, walls, window, **asked)[1]


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("shape,pitch", [("gable", None), ("gable", 25), ("shed", None), ("shed", 0)])
def test_a_dormer(version, prefix, shape, pitch):
    ifc, make = house(version, prefix)
    front = make("dormer", "d", host="$r", shape=shape, **ASK, **({} if pitch is None else {"pitch_deg": pitch}))
    assert problems(ifc, shape=shape, pitch=pitch) == []
    assert front.is_a("IfcWall") and front.Name == "d front"
    roof = ifc.by_type("IfcRoof")[0]
    assert len(ue.get_parts(roof)) == 2 + (2 if shape == "gable" else 1)
    assert ue.get_container(front).Name == ue.get_container(ifc.by_type("IfcWindow")[0]).Name == "Upper"
    valid(ifc)


@pytest.mark.parametrize("turn", [0, 33, 90, 200])
def test_it_stands_in_the_slope_under_the_point_whichever_way_that_faces(turn):
    ifc, make = house(rotation_z_deg=turn, shape="hip")
    r = np.radians(turn)
    for name, p in (("south", (5000, 1200)), ("north", (6000, 9800)), ("east", (10800, 5500))):
        at = [p[0] * np.cos(r) - p[1] * np.sin(r), p[0] * np.sin(r) + p[1] * np.cos(r)]
        make("dormer", name, host="$r", shape="gable", at_mm=at, width_mm=1300, window_width_mm=800, window_height_mm=700, wall_mm=120)
        assert problems(ifc, name, at=at, width=1300, glass=(800, 700), wall=120) == []


def test_no_overhang():
    ifc, make = house()
    make("dormer", "d", host="$r", shape="gable", **ASK, overhang_mm=0)
    assert problems(ifc, overhang=0) == []


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_roof_window(version, prefix):
    ifc, make = house(version, prefix)
    w = make("roof_window", "w", host="$r", at_mm=[2500, 2200], width_mm=780, height_mm=1180)
    main = next(s for s in ifc.by_type("IfcSlab") if s.HasOpenings)
    assert dc.roof_window(mesh(main), mesh(w), (2500, 2200), 780, 1180)[1] == []
    assert w.is_a("IfcWindow") and ue.get_container(w).Name == "Upper" and (version == "IFC2X3" or w.PredefinedType == "SKYLIGHT")
    valid(ifc)


@pytest.mark.parametrize("change,said", [({"at_mm": [20000, 1200]}, "no sloping"), ({"at_mm": [4000, 5300]}, "ridge"), ({"at_mm": [600, 1200]}, "end")])
def test_a_refusal_names_the_dormer(change, said):
    _, make = house()
    with pytest.raises(ValueError, match=f"dormer 'd'.*{said}"):
        make("dormer", "d", host="$r", shape="gable", **{**ASK, **change})


def test_two_dormers_keep_apart():
    ifc, make = house()
    make("dormer", "d", host="$r", shape="gable", **ASK)
    with pytest.raises(ValueError, match="too close to d"):
        make("roof_window", "w", host="$r", at_mm=[5250, 1800], width_mm=300, height_mm=600)
    make("dormer", "e", host="$r", shape="gable", **{**ASK, "at_mm": [6600, 1200]})
    assert problems(ifc) == [] and problems(ifc, "e", at=(6600, 1200)) == []


def moved(m, by):
    return m[0] + by, m[1]


@pytest.mark.parametrize("what,by,said", [
    ("roof", (0, 0, 20), "underside"), ("roof", (15, 0, 0), "underside"), ("front", (0, 20, 0), "front wall"), ("left", (0, 0, 15), "left wall"),
    ("right", (12, 0, 0), "right wall"), ("window", (0, 0, 25), "window"), ("window", (10, 0, 0), "window")])
def test_the_check_names_a_part_out_of_place(what, by, said):
    ifc, make = house()
    make("dormer", "d", host="$r", shape="gable", **ASK)
    main, slabs, walls, window, asked = measured(ifc)
    if what == "roof":
        slabs = {k: moved(v, by) if k.startswith("d ") else v for k, v in slabs.items()}
    elif what == "window":
        window = moved(window, by)
    else:
        walls[what] = moved(walls[what], by)
    assert any(said in p for p in dc.dormer(main, slabs, walls, window, **asked)[1])


def test_the_check_sees_a_hole_that_was_never_cut_and_one_that_is_too_large():
    ifc, make = house()
    whole = {s.Name: mesh(s) for s in ifc.by_type("IfcSlab")}
    make("dormer", "d", host="$r", shape="gable", **ASK)
    main, slabs, walls, window, asked = measured(ifc)
    uncut = {**slabs, **whole}
    assert any("too many" in p for p in dc.dormer(main, uncut, walls, window, **asked)[1])
    bare = {k: v for k, v in slabs.items() if k != "d roof left"}
    assert any("too few" in p for p in dc.dormer(main, bare, walls, window, **asked)[1])


def test_the_check_sees_a_roof_window_beside_its_hole():
    ifc, make = house()
    w = mesh(make("roof_window", "w", host="$r", at_mm=[2500, 2200], width_mm=780, height_mm=1180))
    main = mesh(next(s for s in ifc.by_type("IfcSlab") if s.HasOpenings))
    assert dc.roof_window(main, moved(w, (20, 0, 0)), (2500, 2200), 780, 1180)[1]
    assert dc.roof_window(main, w, (2530, 2200), 780, 1180)[1]
    assert "the roof isn't open under it" in dc.roof_window(main, w, (2500, 2200), 900, 1180)[1]


@pytest.mark.parametrize("parts_first", [False, True])
def test_another_storey_lifts_the_roof_with_everything_in_it(monkeypatch, parts_first):
    """Placements hang on each other, and a set comes in any order: a hole lifted before its slab went up twice."""
    import storeys
    import storeycheck
    from common import Resolver
    from test_moves_ifc import house as whole_house
    ifc, make = whole_house(storeys=2)
    roof = ifc.by_type("IfcRoof")[0]
    said = {"width_mm": 1200, "window_width_mm": 700, "window_height_mm": 400, "host": {"guid": roof.GlobalId}}
    spots = {s.Name: mesh(s)[0].mean(0)[:2] for s in ue.get_parts(roof)}
    one, two = list(spots.values())[:2]
    make("roof_window", "w", host=said["host"], at_mm=[float(c) for c in one], width_mm=500, height_mm=600)
    out = (two - one) / np.linalg.norm(two - one)
    make("dormer", "d", at_mm=[float(c) for c in two + out * 900], **said)
    real = ue.get_decomposition
    monkeypatch.setattr(storeys.ue, "get_decomposition", lambda e, **k: sorted(real(e, **k), key=lambda x: x.id(), reverse=parts_first))
    old = storeycheck.read(ifc)
    made = {}
    storeys.add_storey(ifc, Resolver(ifc, {}, {}), None, {"name": "Second"}, made)
    found = storeycheck.compare(old, storeycheck.read(ifc), {"storey": made["storey"].GlobalId, "copies": made["pairs"], "left": []})
    assert found["problems"] == []
    assert {ue.get_container(e).Name for e in ifc.by_type("IfcWindow") if e.Name in ("w", "d window")} == {"Second"}
    window = next(e for e in ifc.by_type("IfcWindow") if e.Name == "w")
    import ifcopenshell.api.spatial
    ifcopenshell.api.spatial.assign_container(ifc, relating_structure=next(s for s in ifc.by_type("IfcBuildingStorey") if s.Name == "Upper"), products=[window])
    found = storeycheck.compare(old, storeycheck.read(ifc), {"storey": made["storey"].GlobalId, "copies": made["pairs"], "left": []})
    assert len(found["problems"]) == 1 and "belongs to 'Upper'" in found["problems"][0], found["problems"]


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_slope_is_measured_along_it_with_and_without_its_holes(version, prefix):
    import moves
    from common import quantify
    import ifc5d.qto as qto
    import ifcopenshell.util.unit as uu
    ifc, make = house(version, prefix)
    make("roof_window", "w", host="$r", at_mm=[6000, 2500], width_mm=780, height_mm=1180)
    slabs, m2 = ifc.by_type("IfcSlab"), uu.calculate_unit_scale(ifc, "AREAUNIT")
    found = quantify(ifc, set(slabs), qto.rules["IFC4QtoBaseQuantities"])
    for s in slabs:
        sizes = found[s]["Qto_SlabBaseQuantities"]
        moves.along_slope(ifc, s, sizes)
        gross = 12.8 * 5.9 / np.cos(np.radians(40))
        assert sizes["GrossArea"] * m2 == pytest.approx(gross, rel=1e-4)
        assert sizes["NetArea"] * m2 == pytest.approx(gross - (0.78 * 1.18 if s.HasOpenings else 0), rel=1e-3)
