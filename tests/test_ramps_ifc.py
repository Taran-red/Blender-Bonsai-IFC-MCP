"""Ramps as real IFC, measured from their geometry with the verifier's code, and their arrows on the plans. Needs IfcOpenShell 0.9
(Bonsai's version) like test_shapes_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_pipeplan_ifc import plans  # noqa: I001  (skips without IfcOpenShell 0.9)
from test_pipework_ifc import Plant
from test_shapes_ifc import KINDS, model, mesh, turned_back, whole

import elements  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402
import rampcheck as rc  # noqa: E402
from common import Resolver  # noqa: E402

TURNS = {"straight": ([], "STRAIGHT_RUN_RAMP"), "straight on": ([{"turn": "none"}], "TWO_STRAIGHT_RUN_RAMP"), "left": ([{"turn": "left"}], "QUARTER_TURN_RAMP"),
         "back": ([{"turn": "half_right", "gap_mm": 100}], "HALF_TURN_RAMP"), "round": ([{"turn": "left"}, {"turn": "left"}], "TWO_QUARTER_TURN_RAMP"),
         "zigzag": ([{"turn": "left"}, {"turn": "right"}], "NOTDEFINED")}


def said(landings, **more):
    return {"height": 600, "width": 1200, "slope": 12, "landings": [{k.removesuffix("_mm"): x for k, x in p.items()} for p in landings], **more}


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("name", TURNS)
def test_a_ramp(version, prefix, name):
    landings, kind = TURNS[name]
    ifc, make = model(version, prefix)
    el = make("ramp", "r", container="$u", start_mm=[1000, 2000], base_mm=-600, direction_deg=30, height_mm=600, width_mm=1200, landings=landings, top_landing_mm=1525, align="left")
    v, t = whole(el)
    v = turned_back(v, (1000, 2000), 2400, 30) - [0, 600, 0]  # align left: the ramp lies left of its line
    assert rc.walk(v, t, **said(landings, top=1525))["problems"] == []
    parts = ue.get_parts(el)
    assert el.is_a("IfcRamp") and ue.get_container(el).Name == "Upper" and (el.ShapeType if version == "IFC2X3" else el.PredefinedType) == kind
    assert len([p for p in parts if p.is_a("IfcRampFlight")]) == len(landings) + 1
    assert [p.PredefinedType for p in parts if p.is_a("IfcSlab")] == ["LANDING"] * (len(landings) + 1)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert not log.statements, log.statements[:2]


@pytest.mark.parametrize("name", TURNS)
def test_a_ramp_can_be_placed_by_where_it_arrives(name):
    landings, _ = TURNS[name]
    _, make = model()
    el = make("ramp", "r", container="$g", end_mm=[5000, -300], direction_deg=90, height_mm=600, width_mm=1200, landings=landings, top_landing_mm=1525, thickness_mm=150)
    v, t = whole(el)
    asked = said(landings, top=1525, thickness=150)
    end, way = rc.path(**asked)[2:]
    foot = complex(5000, -300) - 1j * end
    assert rc.walk(turned_back(v, (foot.real, foot.imag), 0, 90), t, **asked)["problems"] == []
    edge = complex(5000, -300) + 1j * way * complex(-3, 200)  # just on the ramp's last edge, and just past it
    assert any(abs(z - 600) < 1 for z in rc.vertical_hits(v, t, edge.real, edge.imag))
    edge += 1j * way * 6
    assert not any(abs(z - 600) < 1 for z in rc.vertical_hits(v, t, edge.real, edge.imag))


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("side", ["left", "right"])
def test_a_railing_on_a_ramp(version, prefix, side):
    _, make = model(version, prefix)
    make("ramp", "p", container="$g", start_mm=[1000, 2000], direction_deg=30, height_mm=600, width_mm=1200, landings=TURNS["back"][0], top_landing_mm=1525)
    el = make("railing", "r", on="$p", side=side, height_mm=900)
    v, t = mesh(el)
    m = rc.railing(turned_back(v, (1000, 2000), 0, 30), t, side, 900, 100, **said(TURNS["back"][0], top=1525))
    assert m["problems"] == [] and m["height_mm"] == pytest.approx(900, abs=1)


def ramped(version="IFC4", prefix="MILLI", **more):
    p = Plant(version, prefix)
    res = Resolver(p.ifc, {}, p.aliases)
    elements.column(p.ifc, res, p.body, {"name": "C", "container": "$g", "at_mm": [-3000, 0], "height_mm": 2700, "profile": "HEA200"})  # gives the storey a plan
    p.aliases["ramp"] = elements.ramp(p.ifc, res, p.body, {"name": "Ramp", "container": "$g", "start_mm": [0, 0], "height_mm": 600, "width_mm": 1200, "direction_deg": 20,
                                                          "landings": [{"turn": "left"}], "top_landing_mm": 1525, **more})
    return p


def flights(p):
    return {f.GlobalId: (f.Name, mesh(f)) for f in p.ifc.by_type("IfcRampFlight")}


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_plan_says_which_way_a_ramp_goes_up_and_how_steep(tmp_path, version, prefix):
    p = ramped(version, prefix)
    root, cut, place = plans(p, tmp_path)[0]
    arrows = rc.arrows(root)
    assert len(arrows) == 2 and {a["says"] for a in arrows.values()} == {"UP 1:12"}
    assert rc.arrow_problems(arrows, flights(p), place, cut) == []


def test_the_check_finds_a_missing_a_backward_and_a_mislabelled_arrow(tmp_path):
    p = ramped()
    root, cut, place = plans(p, tmp_path)[0]
    arrows, made = rc.arrows(root), flights(p)
    first = next(iter(arrows))
    changes = [({}, "no arrow"), ({"line": arrows[first]["line"][::-1]}, "down"), ({"says": "UP 1:15"}, "1:15"), ({"line": arrows[first]["line"] + 30}, "off")]
    for change, words in changes:
        other = {**arrows, first: {**arrows[first], **change}} if change else {g: a for g, a in arrows.items() if g != first}
        assert any(words in q for q in rc.arrow_problems(other, made, place, cut)), (words, rc.arrow_problems(other, made, place, cut))
    assert any("no ramp" in q for q in rc.arrow_problems({**arrows, "x": arrows[first]}, made, place, cut))


def test_a_ramp_that_climbs_past_the_cut_has_its_arrow_on_what_is_drawn(tmp_path):
    p = ramped(height_mm=2800, landings=[], top_landing_mm=0)
    root, cut, place = plans(p, tmp_path)[0]
    arrows = rc.arrows(root)
    assert rc.arrow_problems(arrows, flights(p), place, cut) == []
    (arrow,) = arrows.values()
    assert np.linalg.norm(arrow["line"][1] - arrow["line"][0]) < np.linalg.norm(place(np.array([2800.0 * 12, 0, 0])) - place(np.zeros(3))) * cut / 2800


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_runs_sizes_are_taken_along_its_slope(version, prefix):
    ifc, make = model(version, prefix)
    el = make("ramp", "r", container="$g", start_mm=[0, 0], height_mm=600, width_mm=1200, landings=[], thickness_mm=150)
    (flight,) = (p for p in ue.get_parts(el) if p.is_a("IfcRampFlight"))
    long = np.hypot(7.2, 0.6)
    q = elements.ramp_quantities(ifc, flight)
    assert (q["Length"], q["Width"], q["GrossArea"]) == pytest.approx((long, 1.2, long * 1.2))
    m = rc.sizes(*mesh(flight))
    assert (m["Length"], m["Width"], m["GrossArea"]) == pytest.approx((long, 1.2, long * 1.2), rel=1e-4)
    assert q["GrossVolume"] == pytest.approx(m["GrossVolume"], rel=1e-4) and 0 < q["GrossVolume"] < 7.2 * 1.2 * 0.15 + 1e-9


@pytest.mark.parametrize("over", [100, -10, -400])
def test_a_run_that_starts_at_the_cut_needs_an_arrow_only_where_its_top_shows(tmp_path, over):
    cut = plans(ramped(), tmp_path)[0][1]
    up = cut + over  # the second run's top starts this far above the cut, its underside 200 mm lower
    p = ramped(height_mm=up + 700, landings=[{"turn": "left", "up_mm": up}], thickness_mm=200, top_landing_mm=0)
    root, cut, place = plans(p, tmp_path)[0]
    arrows = rc.arrows(root)
    assert len(arrows) == (2 if over < -100 else 1) and rc.arrow_problems(arrows, flights(p), place, cut) == []
    if over < -100:
        one = dict([next(iter(arrows.items()))])
        assert any("no arrow" in q for q in rc.arrow_problems(one, flights(p), place, cut))


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_long_ramp_outside_leaves_the_sections_in_the_building(tmp_path, version, prefix):
    import json

    import drawcheck as dc
    from xml.dom import minidom
    p = Plant(version, prefix)
    res = Resolver(p.ifc, {}, p.aliases)
    for i, (a, b) in enumerate((([0, 0], [6000, 0]), ([6000, 0], [6000, 4000]), ([6000, 4000], [0, 4000]), ([0, 4000], [0, 0]))):
        elements.wall(p.ifc, res, p.body, {"name": f"W{i}", "container": "$g", "start_mm": a, "end_mm": b, "thickness_mm": 200, "height_mm": 2700, "align": "left"})
    elements.ramp(p.ifc, res, p.body, {"name": "R", "container": "$g", "end_mm": [3000, 0], "direction_deg": 90, "height_mm": 700, "base_mm": -700, "width_mm": 1200, "landings": []})
    import drawings
    info = drawings.make(p.ifc, tmp_path, {"views": ["sections", "elevations"], "scale": 50}, "t-r1", "t.ifc")
    walls = [mesh(w)[0] for w in p.ifc.by_type("IfcWall")]
    lo, hi = np.min([w.min(0) for w in walls], 0), np.max([w.max(0) for w in walls], 0)
    cuts = {v["name"]: v for v in info["views"] if v["kind"] == "section"}
    assert set(cuts) == {"Section East West", "Section North South"} and len(info["views"]) == 6
    for name, axis in (("Section East West", 1), ("Section North South", 0)):
        root = minidom.parse(str(tmp_path / cuts[name]["file"])).documentElement
        group = next(g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "section")
        plane = np.array(json.loads(group.getAttribute("ifc:plane")))
        assert dc.through(plane, lo, hi) and lo[axis] + 500 < plane[axis, 3] * 1000 < hi[axis] - 500, (name, plane)
        assert sum(g.getAttribute("class").startswith("IfcWall") and g.getElementsByTagName("path").length > 0 for g in group.getElementsByTagName("g")) >= 2
    ramp_low = np.min([mesh(f)[0].min(0) for f in p.ifc.by_type("IfcRampFlight")], 0)
    deep = {"East elevation": hi[1] - ramp_low[1], "West elevation": hi[1] - ramp_low[1], "Section North South": hi[1] - ramp_low[1],
            "South elevation": hi[0] - lo[0], "North elevation": hi[0] - lo[0], "Section East West": hi[0] - lo[0]}
    for v in info["views"]:  # nothing of what balanced the model is left on a sheet
        root = minidom.parse(str(tmp_path / v["file"])).documentElement
        group = next(g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "section")
        x = [q[0] for path in group.getElementsByTagName("path") for q in dc.path_vertices(path.getAttribute("d"))]
        assert (max(x) - min(x)) * info["scale"] == pytest.approx(deep[v["name"]], abs=5), v["name"]
    plane[:3, 3] = [-3, -3, 0]
    assert not dc.through(plane, lo, hi)
