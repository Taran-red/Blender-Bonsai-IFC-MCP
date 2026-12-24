"""Pipes on the plans of real IFC models, drawn with ifcopenshell.draw and read back with the verifier's code. Needs IfcOpenShell 0.9
like test_pipework_ifc.py; skipped otherwise."""
import json
from xml.dom import minidom

import numpy as np
import pytest

from test_pipework_ifc import Plant, fine  # noqa: I001  (skips without IfcOpenShell 0.9)

pytest.importorskip("ifcopenshell.draw")

import drawcheck as dc  # noqa: E402
import drawings  # noqa: E402
import elements  # noqa: E402
import pipeplancheck as pk  # noqa: E402
import pipeplan  # noqa: E402
import pipework  # noqa: E402
import ifcopenshell.api.root  # noqa: E402
from common import Resolver  # noqa: E402


def plant(version="IFC4", prefix="MILLI"):
    p = Plant(version, prefix)
    for level in "gu":
        for i, (a, b) in enumerate((((0, 0), (8000, 0)), ((8000, 0), (8000, 5000)), ((8000, 5000), (0, 5000)), ((0, 5000), (0, 0)))):
            elements.wall(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
                "name": f"W{level}{i}", "container": f"${level}", "start_mm": list(a), "end_mm": list(b), "height_mm": 2800, "thickness_mm": 200})
    p.pipe("low", **{"from": {"at_mm": [1000, 1500, 500], "facing": "-x"}, "to": {"at_mm": [5000, 1500, 500], "facing": "+x"}})
    p.pipe("high", size="DN50", valves=[{"name": "V-1", "kind": "ball", "near_mm": [2500, 3000, 2500]}], **{"from": {"at_mm": [1000, 3000, 2500], "facing": "-x"}, "via": [{"x_mm": 4000}],
                                   "to": {"at_mm": [6000, 4000, 2500], "facing": "+x"}})
    p.pipe("up", **{"from": {"at_mm": [6500, 1000, 300], "facing": "-z"}, "to": {"at_mm": [6500, 1000, 2600], "facing": "+z"}})
    pipework.finish(p.ifc)
    return p


def runs(p):
    return {p.aliases[a].GlobalId: {"text": f"{a.upper()} {size}", "meshes": [fine(e) for e in pipework.members(p.aliases[a])], "wanted": True}
            for a, size in (("low", "DN100"), ("high", "DN50"), ("up", "DN100"))}


def plans(p, folder, **spec):
    info = drawings.make(p.ifc, folder, {"views": ["plans"], "scale": 50, **spec}, "t-r1", "t.ifc")
    out = []
    for v in (v for v in info["views"] if v["kind"] == "plan"):
        root = minidom.parse(str(folder / v["file"])).documentElement
        view = next(g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "IfcBuildingStorey")
        plane, page = (np.array(json.loads(view.getAttribute(k))) for k in ("ifc:plane", "ifc:matrix3"))
        u, w, o = plane[:3, 0], plane[:3, 1], plane[:3, 3] * 1000
        scale = info["scale"]
        out.append((root, plane[2, 3] * 1000, lambda q, u=u, w=w, o=o, page=page: np.array([page[0][2] + (q - o) @ u / scale, page[1][2] - (q - o) @ w / scale])))
    return out


@pytest.mark.parametrize("version,prefix", [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def test_overhead_pipes_are_dashed_and_every_line_has_its_name(tmp_path, version, prefix):
    p = plant(version, prefix)
    ground, upper = plans(p, tmp_path)
    (root, cut, place), all_runs = ground, runs(p)
    outlines, found = pk.read(root)
    for alias in ("low", "high", "up"):
        guid = p.aliases[alias].GlobalId
        assert pk.outline_problems(outlines.get(guid), all_runs[guid]["meshes"], cut, 3000, place) == [], alias
    assert p.aliases["high"].GlobalId in outlines and p.aliases["low"].GlobalId not in outlines
    words = [d["box"] for d in dc.dims(root)]
    assert len(found) == 3 and words
    assert pk.label_problems(found, all_runs, 0, 3000, place, words, [(d["a"], d["b"]) for d in dc.dims(root)]) == []
    assert pk.read(upper[0]) == ({}, []), "nothing of the ground floor on the plan above"


def test_the_plan_says_what_dashed_means(tmp_path):
    ground, upper = plans(plant(), tmp_path)
    note = lambda r: [t.firstChild.data for t in r.getElementsByTagName("text") if t.getAttribute("class") == "blender-mcp-note"]  # noqa: E731
    assert note(ground[0]) == [drawings.PLAN_NOTE + " Dashed: pipes above the plan's cut. " + pipeplan.HEIGHTS_NOTE] and note(upper[0]) == [drawings.PLAN_NOTE]


def test_dimension_lines_stay_visible_beside_overhead_pipes(tmp_path):
    for root, _, _ in plans(plant(), tmp_path):
        view = next(g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "IfcBuildingStorey")
        assert dc.hidden_dims(dc.dims(root), dc.drawn_lines(view)) == []


@pytest.mark.parametrize("kind", ["gate", "globe", "ball", "check"])
def test_a_valve_s_outline_has_no_spikes(kind):
    p = Plant()
    run = p.pipe("p", size="DN50", valves=[{"name": "V-1", "kind": kind, "near_mm": [600, 2500, 2600]}],
                 **{"from": {"at_mm": [-200, 2500, 2600], "facing": "-x"}, "to": {"at_mm": [1200, 2500, 2600], "facing": "+x"}})
    meshes = [fine(e) for e in pipework.members(run)]
    shape = pipeplan.union([pipeplan.piece(*m, 1200, np.inf) for m in meshes])
    place = lambda q: np.array([q[0], -q[1]]) / 50  # noqa: E731
    rings = [np.array(r.coords)[:-1] * (1, -1) / 50 for r in (shape.exterior, *shape.interiors)]
    short = [round(float(d) * 50, 2) for r in rings for d in np.linalg.norm(np.roll(r, -1, 0) - r, axis=1) if d * 50 < 0.5]
    assert short == []
    assert pk.outline_problems(rings, meshes, 1200, np.inf, place) == []


def test_an_empty_storey_gets_no_plan_from_the_pipes_below_it(tmp_path):
    p = plant()
    for w in [w for w in p.ifc.by_type("IfcWall") if w.Name.startswith("Wu")]:
        ifcopenshell.api.root.remove_product(p.ifc, product=w)
    assert len(plans(p, tmp_path)) == 1


def names(root, kind="pipe"):
    return sorted(t["text"] for t in pk.labels(root, kind))


def views(p, folder, *wanted):
    info = drawings.make(p.ifc, folder, {"views": list(wanted), "scale": 50}, "t-r1", "t.ifc")
    return {v["name"]: minidom.parse(str(folder / v["file"])).documentElement for v in info["views"] if v["kind"] in ("plan", "elevation", "section")}


@pytest.mark.parametrize("version,prefix", [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def test_plans_and_sections_name_the_valves(tmp_path, version, prefix):
    drawn = views(plant(version, prefix), tmp_path, "plans", "sections")
    assert names(drawn["Plan Ground"], "valve") == ["V-1"] and names(drawn["Plan Upper"], "valve") == []
    (east_west,) = [r for n, r in drawn.items() if "East" in n]
    # looking north from y = 2500: "high" and its valve stand behind the cut, "low" and "up" in front of it
    assert names(east_west) == ["HIGH DN50"] and names(east_west, "valve") == ["V-1"]


def test_elevations_name_only_the_pipes_that_show(tmp_path):
    p = plant()
    p.pipe("out", size="DN50", **{"from": {"at_mm": [-600, 2500, 2600], "facing": "-x"}, "to": {"at_mm": [600, 2500, 2600], "facing": "+x"}})
    pipework.finish(p.ifc)
    drawn = views(p, tmp_path, "elevations")
    assert {n: names(r) for n, r in drawn.items()} == {"South elevation": ["OUT DN50"], "North elevation": ["OUT DN50"], "West elevation": ["OUT DN50"], "East elevation": []}
    assert all(names(r, "valve") == [] for r in drawn.values()), "the only valve is behind the walls"


def test_the_names_of_valves_on_a_riser_point_at_the_valves_not_down_their_bore(tmp_path):
    p = plant()
    p.pipe("riser", valves=[{"name": "V-2", "kind": "check", "near_mm": [2500, 4200, 1000]}, {"name": "V-3", "kind": "gate", "near_mm": [2500, 4200, 1800]}],
           **{"from": {"at_mm": [2500, 4200, 300], "facing": "-z"}, "to": {"at_mm": [2500, 4200, 2700], "facing": "+z"}})
    pipework.finish(p.ifc)
    root, _, place = plans(p, tmp_path)[0]
    valves = {e.GlobalId: {"text": e.Name, "meshes": [fine(e)], "wanted": True} for e in p.ifc.by_type("IfcValve")}
    assert len(valves) == 3 and pk.label_problems(pk.labels(root, "valve"), valves, 0, 3000, place, []) == []
