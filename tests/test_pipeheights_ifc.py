"""The heights of level pipes on plans, elevations and sections of real IFC models, read back with the verifier's code. Needs IfcOpenShell
0.9 like test_pipework_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_pipeplan_ifc import names, plans, plant, views  # noqa: I001  (skips without IfcOpenShell 0.9)
from test_pipework_ifc import fine

import pipecheck as pc  # noqa: E402
import pipeplancheck as pk  # noqa: E402
import pipework  # noqa: E402


def stepped(version="IFC4", prefix="MILLI"):
    """The usual plant, and a line that runs at 400, climbs to 2200, runs on with a valve in it and comes down to 400 again."""
    p = plant(version, prefix)
    p.pipe("steps", size="DN50", valves=[{"name": "V-9", "kind": "gate", "near_mm": [4000, 4300, 2200]}],
           **{"from": {"at_mm": [800, 4300, 400], "facing": "-x"}, "via": [{"x_mm": 1800}, {"z_mm": 2200}, {"x_mm": 5500}, {"z_mm": 400}], "to": {"at_mm": [7400, 4300, 400], "facing": "+x"}})
    pipework.finish(p.ifc)
    return p


def stretches(p, *aliases, floor=0):
    out = {}
    for a in aliases:
        els = pipework.members(p.aliases[a])
        meshes = {e.id(): fine(e) for e in els}
        found = pk.levels({e.id(): (pc.mouths(*meshes[e.id()]), e.is_a("IfcPipeSegment") or e.is_a("IfcFlowSegment")) for e in els})
        for n, (z, keys) in enumerate(found):
            out[a, n] = {"text": f"CL {round(z - floor)}", "meshes": [meshes[k] for k in keys], "wanted": True}
    return out


@pytest.mark.parametrize("version,prefix", [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def test_every_level_stretch_has_its_height_once_on_the_plan(tmp_path, version, prefix):
    p = stepped(version, prefix)
    ground, *others = plans(p, tmp_path)
    root, _, place = ground
    assert names(root, "height") == ["CL 2200", "CL 2500", "CL 400", "CL 400", "CL 500"], "a riser has none, a valve doesn't part a stretch"
    assert all(names(r, "height") == [] for r, *_ in others)
    want = stretches(p, "low", "high", "up", "steps")
    assert sorted(w["text"] for w in want.values()) == names(root, "height")
    assert pk.label_problems(pk.labels(root, "height"), want, 0, 3000, place, [t["box"] for k in ("pipe", "valve") for t in pk.labels(root, k)]) == []


def test_heights_are_above_the_floor_a_pipe_is_on(tmp_path):
    p = plant()
    p.pipe("top", container="$u", **{"from": {"at_mm": [1000, 1500, 700], "facing": "-x"}, "to": {"at_mm": [6000, 1500, 700], "facing": "+x"}})
    pipework.finish(p.ifc)
    drawn = views(p, tmp_path, "plans", "sections")
    assert names(drawn["Plan Upper"], "height") == ["CL 700"]
    assert "CL 700" not in names(drawn["Plan Ground"], "height")


def test_sections_give_the_heights_that_show(tmp_path):
    drawn = views(plant(), tmp_path, "sections")
    (east_west,) = [r for n, r in drawn.items() if "East" in n]
    assert names(east_west, "height") == ["CL 2500"], "the low line is in front of the cut"


def test_the_sheet_says_what_the_heights_are(tmp_path):
    for name, root in views(plant(), tmp_path, "plans", "sections").items():
        notes = " ".join(t.firstChild.data for t in root.getElementsByTagName("text") if t.getAttribute("class") == "blender-mcp-note")
        assert ("CL: height of a pipe's centre" in notes) == bool(names(root, "height")), name


@pytest.mark.parametrize("fault,said", [
    (lambda t: t[0].update(text="CL 510"), "stands beside"),
    (lambda t: t.pop(0), "no label at"),
    (lambda t: t.append({**t[0], "box": (t[0]["box"][0] + 0.5, *t[0]["box"][1:])}), "twice"),
    (lambda t: t[0].update(box=(np.array([5.0, 5.0]), *t[0]["box"][1:]), points_at=None), "beside nothing"),
])
def test_the_check_finds_a_wrong_missing_or_misplaced_height(tmp_path, fault, said):
    p = plant()
    root, _, place = plans(p, tmp_path)[0]
    found = pk.labels(root, "height")
    fault(found)
    assert said in " | ".join(pk.label_problems(found, stretches(p, "low", "high", "up"), 0, 3000, place, []))
