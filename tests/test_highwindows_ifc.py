"""Windows above a plan's cut, on the plans of real IFC models drawn with ifcopenshell.draw and read back with the verifier's code
(blender/highcheck.py). Needs IfcOpenShell 0.9 like test_pipework_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_pipeplan_ifc import plans  # noqa: I001  (skips without IfcOpenShell 0.9)
from test_pipework_ifc import Plant, fine

import elements  # noqa: E402
import highcheck as hc  # noqa: E402
from common import Resolver  # noqa: E402

WINDOWS = {"high": ("$south", 1000, 1500, 600), "usual": ("$south", 3000, 900, 1200), "turned": ("$slant", 800, 1600, 500), "bent": ("$round", 1200, 1700, 700),
           "over": ("$south", 5000, 1300, 1000)}  # wall, along, sill, height


def house(version="IFC4", prefix="MILLI"):
    p = Plant(version, prefix)
    res = Resolver(p.ifc, {}, p.aliases)
    for name, a, b in (("south", (0, 0), (8000, 0)), ("slant", (8000, 0), (11000, 4000)), ("back", (11000, 4000), (0, 4000))):
        p.aliases[name] = elements.wall(p.ifc, res, p.body, {"name": name, "container": "$g", "start_mm": list(a), "end_mm": list(b), "height_mm": 2800, "thickness_mm": 200})
    p.aliases["round"] = elements.curved_wall(p.ifc, res, p.body, {"name": "round", "container": "$g", "start_mm": [0, 4000], "through_mm": [-1200, 2000], "end_mm": [0, 0],
                                                                   "height_mm": 2800, "thickness_mm": 200})
    for name, (wall, along, sill, high) in WINDOWS.items():
        p.aliases[name] = elements.opening(p.ifc, res, p.body, {"name": name, "host": wall, "offset_mm": along, "sill_mm": sill, "width_mm": 900, "height_mm": high,
                                                                "fill": {"ifc_class": "IfcWindow"}})
    return p


HIGH = ("high", "turned", "bent", "over")


def openings(p, names=HIGH):
    host = lambda el: el.FillsVoids[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement  # noqa: E731
    return {p.aliases[n].GlobalId: {"name": n, "window": fine(p.aliases[n]), "wall": fine(host(p.aliases[n]))} for n in names}


def wrong(p, plan, change=lambda drawn: None):
    root, cut, place = plan
    drawn = hc.read(root)
    change(drawn)
    return " | ".join(hc.problems(drawn, openings(p), cut, 3000, place))


@pytest.mark.parametrize("version,prefix", [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def test_windows_above_the_cut_are_dashed_in_their_wall(tmp_path, version, prefix):
    p = house(version, prefix)
    (ground,) = plans(p, tmp_path)
    assert set(hc.read(ground[0])) == {p.aliases[n].GlobalId for n in HIGH}, "a window the plan cuts is drawn already"
    assert wrong(p, ground) == ""


def test_the_gap_goes_through_the_wall_and_no_further(tmp_path):
    p = house()
    root, cut, place = plans(p, tmp_path)[0]
    gap = np.concatenate(hc.read(root)[p.aliases["high"].GlobalId]["gap"])
    low, top = fine(p.aliases["south"])[0][:, 1].min(), fine(p.aliases["south"])[0][:, 1].max()
    want = np.array([place(np.array(q)) for q in ((1000, low, 0), (1900, top, 0))])
    assert np.allclose(np.sort(want, 0), [gap.min(0), gap.max(0)], atol=0.02)


@pytest.mark.parametrize("change,said", [
    (lambda d, g: d.pop(g), "isn't drawn"),
    (lambda d, g: d[g].update(gap=[r + [1.0, 0] for r in d[g]["gap"]]), "gap"),
    (lambda d, g: d[g].update(gap=[(r - r.mean(0)) * [1, 0.7] + r.mean(0) for r in d[g]["gap"]]), "gap"),
    (lambda d, g: d[g].update(gap=[]), "gap"),
    (lambda d, g: d[g].update(frame=[r + [0, 0.6] for r in d[g]["frame"]]), "outline"),
    (lambda d, g: d.update(stranger=d[g]), "no window above"),
])
def test_the_check_finds_what_is_wrong(tmp_path, change, said):
    p = house()
    assert said in wrong(p, plans(p, tmp_path)[0], lambda drawn: change(drawn, p.aliases["high"].GlobalId))


def test_the_plan_says_what_the_dashes_mean(tmp_path):
    root = plans(house(), tmp_path)[0][0]
    note = next(t.firstChild.data for t in root.getElementsByTagName("text") if t.getAttribute("class") == "blender-mcp-note")
    assert note.endswith("Dashed: windows above the plan's cut.")


def test_an_upper_floor_s_window_isn_t_drawn_below(tmp_path):
    p = house()
    res = Resolver(p.ifc, {}, p.aliases)
    p.aliases["top"] = elements.wall(p.ifc, res, p.body, {"name": "top", "container": "$u", "start_mm": [0, 0], "end_mm": [8000, 0], "height_mm": 2800, "thickness_mm": 200})
    el = elements.opening(p.ifc, res, p.body, {"name": "loft", "host": "$top", "offset_mm": 2000, "sill_mm": 1500, "width_mm": 900, "height_mm": 600, "fill": {"ifc_class": "IfcWindow"}})
    ground, upper = plans(p, tmp_path)
    assert el.GlobalId not in hc.read(ground[0]) and set(hc.read(upper[0])) == {el.GlobalId}
