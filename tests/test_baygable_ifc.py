"""A bay under the low side of a pitched roof: it gets a gable of its own that runs into the roof along two valleys, and a check.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import math

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.util.element as ue  # noqa: E402
import numpy as np  # noqa: E402

from test_elements_ifc import mesh  # noqa: E402
from test_movecheck_ifc import push  # noqa: E402
from test_moves_ifc import house, named  # noqa: E402
from test_wallparts_ifc import valid  # noqa: E402
import movecheck as mc  # noqa: E402
import moves  # noqa: E402
from common import Resolver  # noqa: E402

GABLE = {"shape": "gable"}
TAN = math.tan(math.radians(30))  # the test house: 8 x 6 m, ridge along x, 30 degrees, 200 mm thick, 400 mm overhang, walls 2800 high
UP = 200 / math.cos(math.radians(30))


def cover(ifc, by=(0, 1000), wall="gnorth", part=(1000, 3000), roof=GABLE, **more):
    made = {}
    f = {"walls": ["$w"], "by_mm": list(by), "part": {"from_mm": part[0], "to_mm": part[1]}, **({"roof": roof} if roof else {}), **more}
    changed = moves.move_wall(ifc, Resolver(ifc, {}, {"w": named(ifc, wall)}), None, f, made)
    return changed, made


def span(el):
    v = mesh(el)[0]
    return [round(float(x)) for x in (*v.min(0), *v.max(0))]


def test_a_bay_gets_a_gable_that_runs_into_the_roof():
    ifc, _ = house()
    changed, made = cover(ifc)
    low, top = round(2800 - 400 * TAN), round(2800 + 1000 * TAN + UP)
    assert sorted(span(s) for s in made["slabs"]) == [[600, 5000, low, 2000, 7400, top], [2000, 5000, low, 3400, 7400, top]]
    main = named(ifc, "roof +y")
    assert made["main"] == main and all(e in changed for e in (main, made["gable"], *made["slabs"]))
    for s in made["slabs"]:
        assert s.is_a("IfcSlab") and s.PredefinedType == "ROOF" and ue.get_aggregate(s) == ue.get_aggregate(main) == made["roof"]
    assert span(made["gable"]) == [1000, 6700, 2800, 3000, 7000, round(2800 + 1000 * TAN)] and made["gable"].is_a("IfcWall")
    assert ue.get_container(made["gable"]) == ue.get_container(named(ifc, "gnorth"))
    assert not valid(ifc)


def test_the_main_roof_is_cut_and_keeps_the_rest():
    ifc, _ = house()
    before = mesh(named(ifc, "roof +y"))[0]
    cover(ifc)
    after = mesh(named(ifc, "roof +y"))[0]
    kept = [p for p in before if np.linalg.norm(after - p, axis=1).min() < 0.1]
    assert len(kept) == len(before)
    fresh = sorted({(round(float(p[0])), round(float(p[1]))) for p in after if np.linalg.norm(before - p, axis=1).min() > 0.1})
    assert fresh == [(600, 6400), (2000, 5000), (3400, 6400)]


@pytest.mark.parametrize("by,wall,part,want", [
    ((0, -1000), "gsouth", (1000, 3000), (600, -1400, 3400, 1000)), ((0, 1500), "gnorth", (0, 3000), (-400, 4500, 3400, 7900)),
    ((0, 600), "gnorth", (4000, 8000), (3600, 4000, 8400, 7000))])
def test_other_sides_and_corners(by, wall, part, want):
    ifc, _ = house()
    made = cover(ifc, by, wall, part)[1]
    b = np.array([span(s) for s in made["slabs"]])
    assert (*b[:, :2].min(0), *b[:, 3:5].max(0)) == want


def test_under_a_ridge_the_other_way():
    ifc, _ = house(ridge="y")
    made = cover(ifc, (900, 0), "geast", (1600, 3600))[1]
    b = np.array([span(s) for s in made["slabs"]])
    assert (*b[:, :2].min(0), *b[:, 3:5].max(0)) == (7000, 1200, 9300, 4000)


def test_a_bay_over_two_storeys():
    ifc, _ = house(storeys=2)
    changed, made = cover(ifc)
    assert named(ifc, "gnorth") in changed and named(ifc, "unorth") in changed
    top = span(named(ifc, "unorth"))[5]
    assert span(made["gable"])[2] == top and span(made["gable"])[5] == round(top + 1000 * TAN)


@pytest.mark.parametrize("version,prefix", [("IFC2X3", "MILLI"), ("IFC4", None), ("IFC4X3", "MILLI")])
def test_other_versions_and_metres(version, prefix):
    ifc, _ = house(version=version, prefix=prefix)
    made = cover(ifc)[1]
    assert span(made["gable"])[:2] == [1000, 6700] and sorted(span(s)[0] for s in made["slabs"]) == [600, 2000]


@pytest.mark.parametrize("options,change,said", [
    ({}, dict(by=(0, -1000)), "stands out"), ({}, dict(wall="geast", by=(1000, 0), part=(1000, 3000)), "gable end"),
    ({}, dict(part=(1000, 7500)), r"at most 5800 mm"), (dict(roof="shed"), dict(), "doesn't slope down|high side"),
    (dict(roof=None), dict(), "no sloping roof"), (dict(wings=[{"side": "+y", "offset_mm": 3400, "width_mm": 2000, "length_mm": 1000}]), dict(), "too close"),
    (dict(storeys=2), dict(storeys="this"), "no sloping roof")])
def test_what_cannot_be_done_is_said(options, change, said):
    ifc, _ = house(**options)
    with pytest.raises(ValueError, match=said):
        cover(ifc, **change)


def test_without_it_the_refusal_says_how():
    ifc, _ = house()
    with pytest.raises(ValueError, match='"shape": "gable"'):
        cover(ifc, roof=None)


# ---- the check

def found(spoil=None, house_options=None, claim=None, **more):
    ifc, make = house(**(house_options or {}))
    old = mc.measure(ifc)
    made = cover(ifc, **more)[1]
    if spoil:
        spoil(ifc, make, made)
    new, part = mc.measure(ifc), more.get("part", (1000, 3000))
    step = {"walls": [named(ifc, more.get("wall", "gnorth")).GlobalId], "by": list(more.get("by", (0, 1000))), "part": {"from": part[0], "to": part[1]},
            "roof": {"shape": "gable", "slabs": [s.GlobalId for s in made["slabs"]], "gable": made["gable"].GlobalId, **(claim or {})}}
    fresh = [w.GlobalId for w in ifc.by_type("IfcWall") if w.GlobalId not in old and w != made["gable"]]
    return mc.compare(old, new, [step], fresh=fresh)


@pytest.mark.parametrize("more", [
    {}, {"house_options": {"storeys": 2}}, {"house_options": {"roof": "hip"}, "part": (0, 2000)}, {"house_options": {"roof": "hip"}, "part": (3000, 5000)}, {"by": (0, -700), "wall": "gsouth", "part": (4200, 6900)}, {"part": (0, 3000)}, {"part": (4000, 8000)},
    {"house_options": {"ridge": "y"}, "by": (900, 0), "wall": "geast", "part": (1600, 3600)}])
def test_a_right_gable_passes(more):
    got = found(**more)
    assert got["problems"] == [] and got["roofs"] and "30 degrees" in got["roofs"][0]


def shove(which, by):
    def spoil(ifc, make, made):
        push((made[which][0] if which == "slabs" else made[which]).Name, by)(ifc)
    return spoil


@pytest.mark.parametrize("spoil,options,said", [
    (shove("slabs", (0, 0, 15)), {}, "old roof's pitch"), (shove("slabs", (0, 25, 0)), {}, "outline"), (shove("slabs", (30, 0, 0)), {}, "lie over each other"),
    (shove("gable", (0, 20, 0)), {}, "doesn't close"), (shove("gable", (0, 0, -20)), {}, "doesn't close"), (shove("main", (0, 0, 12)), {}, "roof"),
    (None, {"claim": {"gable": None}}, "no wall in it"), (None, {"claim": {"slabs": []}}, "not 2"),
    (lambda ifc, make, made: push("roof -y", (0, 0, 14))(ifc), {}, "roof")])
def test_a_fault_is_named(spoil, options, said):
    problems = found(spoil, **options)["problems"]
    assert any(said in p for p in problems), problems


def test_a_roof_that_was_not_cut_is_named():
    def fill(ifc, make, made):
        old = house()[0]
        ring = moves.solids(old, named(old, "roof +y"))[0]
        s = moves.solids(ifc, made["main"])[0]
        s.points, s.shift, s.meets = ring.points, ring.shift, ring.meets
        s.write()
    problems = found(fill)["problems"]
    assert any("lie over each other" in p for p in problems), problems


def test_the_cut_roof_is_in_the_list_of_changes(tmp_path):
    ifc, _ = house()
    old, before = mc.measure(ifc), moves.snapshot(ifc)
    made = cover(ifc)[1]
    said = moves.write_changes(ifc, before, tmp_path / "c.csv")
    assert "roof +y: cut to a new shape" in said, said
    rows, new = mc.read_csv(tmp_path / "c.csv"), mc.measure(ifc)
    fresh = [g for g in new if g not in old and new[g]["kind"] != "opening"]
    assert made["slabs"][0].GlobalId in fresh and mc.list_problems(rows, old, new, fresh=fresh) == []
