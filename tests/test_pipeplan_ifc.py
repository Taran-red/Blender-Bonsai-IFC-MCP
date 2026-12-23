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
import pipework  # noqa: E402
from common import Resolver  # noqa: E402


def plant(version="IFC4", prefix="MILLI"):
    p = Plant(version, prefix)
    for level in "gu":
        for i, (a, b) in enumerate((((0, 0), (8000, 0)), ((8000, 0), (8000, 5000)), ((8000, 5000), (0, 5000)), ((0, 5000), (0, 0)))):
            elements.wall(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
                "name": f"W{level}{i}", "container": f"${level}", "start_mm": list(a), "end_mm": list(b), "height_mm": 2800, "thickness_mm": 200})
    p.pipe("low", **{"from": {"at_mm": [1000, 1500, 500], "facing": "-x"}, "to": {"at_mm": [5000, 1500, 500], "facing": "+x"}})
    p.pipe("high", size="DN50", **{"from": {"at_mm": [1000, 3000, 2500], "facing": "-x"}, "via": [{"x_mm": 4000}],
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
    for v in info["views"]:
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
    assert note(ground[0]) == [drawings.PLAN_NOTE + " Dashed: pipes above the plan's cut."] and note(upper[0]) == [drawings.PLAN_NOTE]


def test_dimension_lines_stay_visible_beside_overhead_pipes(tmp_path):
    for root, _, _ in plans(plant(), tmp_path):
        view = next(g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "IfcBuildingStorey")
        assert dc.hidden_dims(dc.dims(root), dc.drawn_lines(view)) == []
