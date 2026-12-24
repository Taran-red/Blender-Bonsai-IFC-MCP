"""Beams, rafters and braces on the plans of real IFC models, drawn with ifcopenshell.draw and read back with the verifier's code. Needs
IfcOpenShell 0.9 like test_pipework_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_pipeplan_ifc import plans, plant  # noqa: I001  (skips without IfcOpenShell 0.9)
from test_pipework_ifc import Plant, fine

import drawings  # noqa: E402
import elements  # noqa: E402
import ifcopenshell.api.aggregate  # noqa: E402
import ifcopenshell.api.root  # noqa: E402
import pipeplan  # noqa: E402
import pipeplancheck as pk  # noqa: E402
from common import Resolver  # noqa: E402

BEAMS = {"level": {"start_mm": [0, 0], "end_mm": [6000, 0], "top_mm": 2900}, "rafter": {"start_mm": [0, 2000], "end_mm": [6000, 2000], "top_mm": 1800, "end_top_mm": 2900, "kind": "rafter"},
         "brace": {"start_mm": [0, 4000], "end_mm": [3000, 4000], "top_mm": 100, "end_top_mm": 2900, "kind": "brace"}, "low": {"start_mm": [0, 5000], "end_mm": [6000, 5000], "top_mm": 600}}


def frame(version="IFC4", prefix="MILLI", p=None):
    p = p or Plant(version, prefix)
    res = Resolver(p.ifc, {}, p.aliases)
    for i, at in enumerate(((0, 0), (6000, 0), (0, 5000), (6000, 5000))):
        elements.column(p.ifc, res, p.body, {"name": f"C{i}", "container": "$g", "at_mm": list(at), "height_mm": 2700, "profile": "HEA200"})
    for name, b in BEAMS.items():
        p.aliases[name] = elements.beam(p.ifc, res, p.body, {"name": name, "container": "$g", "profile": "IPE200", **b})
    return p


def wrong(plan, el, top=3000):
    root, cut, place = plan
    return pk.outline_problems(pk.beams(root).get(el.GlobalId), [fine(el)], cut, top, place, cap=None)


@pytest.mark.parametrize("version,prefix", [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def test_what_stands_above_the_cut_is_dashed(tmp_path, version, prefix):
    p = frame(version, prefix)
    ground, *others = plans(p, tmp_path)
    assert set(pk.beams(ground[0])) == {p.aliases[n].GlobalId for n in ("level", "rafter", "brace")}, "the low beam is drawn already"
    for name in BEAMS:
        assert wrong(ground, p.aliases[name]) == [], name
    assert others == [], "nothing stands on the upper floor, so it has no plan"


def test_the_check_finds_a_missing_and_a_moved_beam(tmp_path):
    p = frame()
    root, cut, place = plans(p, tmp_path)[0]
    el = p.aliases["rafter"]
    rings = pk.beams(root)[el.GlobalId]
    assert "isn't drawn" in pk.outline_problems(None, [fine(el)], cut, 3000, place, cap=None)[0]
    assert pk.outline_problems([r + np.array([0, 0.6]) for r in rings], [fine(el)], cut, 3000, place, cap=None)


def test_the_members_of_a_curtain_wall_are_left_to_the_wall(tmp_path):
    p = frame()
    wall = ifcopenshell.api.root.create_entity(p.ifc, ifc_class="IfcCurtainWall", name="Glass")
    ifcopenshell.api.aggregate.assign_object(p.ifc, products=[p.aliases["level"]], relating_object=wall)
    assert p.aliases["level"].GlobalId not in pk.beams(plans(p, tmp_path)[0][0])


def test_the_plan_says_what_dashed_means(tmp_path):
    note = lambda p: next(t.firstChild.data for t in plans(p, tmp_path)[0][0].getElementsByTagName("text") if t.getAttribute("class") == "blender-mcp-note")  # noqa: E731
    assert note(frame()).endswith("Dashed: beams above the plan's cut.")
    assert note(frame(p=plant())).endswith("Dashed: beams and pipes above the plan's cut. " + pipeplan.HEIGHTS_NOTE)
    assert drawings.PLAN_NOTE in note(plant())
