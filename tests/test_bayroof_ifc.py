"""A roof over a bay: a lean-to (or a flat one) against the wall above, with side walls up to it, and its own check.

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

LEAN = {"pitch_deg": 15, "thickness_mm": 150, "overhang_mm": 200}
RISE = 1000 * math.tan(math.radians(15))
UP = 150 / math.cos(math.radians(15))  # the slab's thickness straight up


def cover(ifc, by=(0, 1000), wall="gnorth", part=(1000, 3000), roof=LEAN, **more):
    made = {}
    f = {"walls": ["$w"], "by_mm": list(by), "storeys": "this", "part": {"from_mm": part[0], "to_mm": part[1]}, "roof": roof, **more}
    changed = moves.move_wall(ifc, Resolver(ifc, {}, {"w": named(ifc, wall)}), None, f, made)
    return changed, made


def span(el):
    v = mesh(el)[0]
    return [round(float(x)) for x in (*v.min(0), *v.max(0))]


def base(ifc):
    return span(named(ifc, "uslab"))[5]


def test_a_lean_to_over_a_bay():
    ifc, _ = house(storeys=2)
    changed, made = cover(ifc)
    z, slab = base(ifc), made["slab"]
    assert slab.is_a("IfcSlab") and slab.PredefinedType == "ROOF" and slab in changed
    whole = ue.get_aggregate(slab)
    assert whole.is_a("IfcRoof") and whole.PredefinedType == "SHED_ROOF" and ue.get_container(whole) == ue.get_container(named(ifc, "unorth"))
    low = z - 200 * math.tan(math.radians(15))
    assert span(slab) == [800, 6000, round(low), 3200, 7200, round(z + RISE + UP)]
    v = mesh(slab)[0]
    assert v[v[:, 1] < 6001][:, 2].min() == pytest.approx(z + RISE, abs=0.1)  # its underside at the wall above
    assert sorted(span(c) for c in made["cheeks"]) == [[1000, 6000, z, 1300, 7000, round(z + RISE)], [2700, 6000, z, 3000, 7000, round(z + RISE)]]
    assert all(c.is_a("IfcWall") and c in changed and ue.get_container(c) == ue.get_container(whole) for c in made["cheeks"])
    assert not valid(ifc)


def test_a_flat_one_needs_no_side_walls():
    ifc, _ = house(storeys=2)
    _, made = cover(ifc, roof={"pitch_deg": 0, "thickness_mm": 150, "overhang_mm": 100})
    z = base(ifc)
    assert span(made["slab"]) == [900, 6000, z, 3100, 7100, z + 150] and made["cheeks"] == []
    assert ue.get_aggregate(made["slab"]).PredefinedType == "FLAT_ROOF"


@pytest.mark.parametrize("by,wall,part,want", [
    ((1000, 0), "geast", (1000, 5000), (8000, 800, 9200, 5200)), ((-1000, 0), "gwest", (1000, 5000), (-1200, 800, 0, 5200)),
    ((0, -1000), "gsouth", (1000, 3000), (800, -1200, 3200, 0))])
def test_on_every_side(by, wall, part, want):
    ifc, _ = house(storeys=2)
    slab = cover(ifc, by, wall, part)[1]["slab"]
    b = span(slab)
    assert (b[0], b[1], b[3], b[4]) == want
    v, out = mesh(slab)[0], np.array([*by, 0.0]) / 1000
    assert v[np.argmax(v[:, 2])] @ out < v[np.argmin(v[:, 2])] @ out - 1000  # it slopes away from the house


@pytest.mark.parametrize("version,prefix", [("IFC2X3", "MILLI"), ("IFC4", None), ("IFC4X3", "MILLI")])
def test_other_versions_and_metres(version, prefix):
    ifc, _ = house(storeys=2, version=version, prefix=prefix)
    made = cover(ifc)[1]
    assert span(made["slab"])[:2] == [800, 6000] and span(made["slab"])[3:5] == [3200, 7200] and len(made["cheeks"]) == 2


def upper_window(make, sill, offset=5500):
    """In the upper north wall, which runs from x = 8000 to 0: over the bay at 1000-3000."""
    make("opening", "upwin", host="$unorth", offset_mm=offset, width_mm=1000, height_mm=1000, sill_mm=sill, fill={"ifc_class": "IfcWindow"})


@pytest.mark.parametrize("change,said", [
    (dict(by=(0, -1000)), "stands out"), (dict(roof={**LEAN, "pitch_deg": 70}), "0 to 60"), (dict(roof={**LEAN, "thickness_mm": 0}), "thickness"),
    (dict(roof={**LEAN, "overhang_mm": -5}), "overhang"), (dict(storeys="all"), "no wall above")])
def test_what_cannot_be_done_is_said(change, said):
    ifc, _ = house(storeys=2, roof=None)
    with pytest.raises(ValueError, match=said):
        cover(ifc, **change)


def test_it_stays_under_the_windows_above():
    ifc, make = house(storeys=2)
    upper_window(make, 300)
    with pytest.raises(ValueError, match=r"'upwin'.*at most 8 degrees"):  # 1000 * tan(8) + 150 / cos(8) = 292
        cover(ifc)
    ifc, make = house(storeys=2)
    upper_window(make, 300)
    assert cover(ifc, roof={**LEAN, "pitch_deg": 8})[1]["slab"]
    ifc, make = house(storeys=2)
    upper_window(make, 300, offset=500)  # beside the bay
    assert cover(ifc)[1]["slab"]


def test_only_with_a_part():
    ifc, _ = house(storeys=2)
    with pytest.raises(ValueError, match="part"):
        moves.move_wall(ifc, Resolver(ifc, {}, {"w": named(ifc, "gnorth")}), None, {"walls": ["$w"], "by_mm": [0, 1000], "roof": LEAN}, {})


# ---- the check

def found(spoil=None, roof=LEAN, make_first=None, asked=None, claim=None, **more):
    ifc, make = house(storeys=2)
    old = mc.measure(ifc)
    made = cover(ifc, roof=roof, **more)[1]
    if spoil:
        spoil(ifc, make, made)
    new = mc.measure(ifc)
    roof = asked or roof
    part = more.get("part", (1000, 3000))
    cheeks = [c.GlobalId for c in made["cheeks"]]
    step = {"walls": [named(ifc, more.get("wall", "gnorth")).GlobalId], "by": list(more.get("by", (0, 1000))), "storeys": "this", "part": {"from": part[0], "to": part[1]},
            "roof": {**{k.split("_")[0]: v for k, v in roof.items()}, "slab": made["slab"].GlobalId, "cheeks": cheeks, **(claim or {})}}
    fresh = [w.GlobalId for w in ifc.by_type("IfcWall") if w.GlobalId not in old and w.GlobalId not in cheeks]
    return mc.compare(old, new, [step], fresh=fresh)


@pytest.mark.parametrize("more", [
    {}, {"roof": {**LEAN, "pitch_deg": 0}}, {"roof": {**LEAN, "pitch_deg": 30, "overhang_mm": 0}}, {"by": (1000, 0), "wall": "geast", "part": (1000, 5000)},
    {"by": (-700, 0), "wall": "gwest", "part": (3000, 6000)}, {"by": (0, -900), "wall": "gsouth", "part": (0, 4000)}])
def test_a_right_roof_passes(more):
    got = found(**more)
    assert got["problems"] == [] and got["roofs"]


def shove(which, by):
    def spoil(ifc, make, made):
        push((made["slab"] if which == "slab" else made["cheeks"][0]).Name, by)(ifc)
    return spoil


@pytest.mark.parametrize("spoil,options,said", [
    (shove("slab", (0, 20, 0)), {}, "wall above"), (shove("slab", (0, 0, 15)), {}, "underside"), (shove("slab", (40, 0, 0)), {}, "overhang"),
    (shove("cheek", (30, 0, 0)), {}, "side wall"), (shove("cheek", (0, 0, -30)), {}, "side wall"),
    (None, {"asked": {**LEAN, "pitch_deg": 20}}, "underside"), (None, {"asked": {**LEAN, "thickness_mm": 180}}, "thick"),
    (None, {"asked": {**LEAN, "overhang_mm": 300}}, "overhang"), (None, {"claim": {"slab": None}}, "no roof"), (None, {"claim": {"cheeks": []}}, "side wall"),
    (lambda ifc, make, made: upper_window(make, 300), {}, "upwin")])
def test_a_fault_is_named(spoil, options, said):
    problems = found(spoil, **options)["problems"]
    assert any(said in p for p in problems), problems


def test_the_roof_is_in_the_list_of_changes(tmp_path):
    ifc, _ = house(storeys=2)
    old, before = mc.measure(ifc), moves.snapshot(ifc)
    made = cover(ifc)[1]
    said = moves.write_changes(ifc, before, tmp_path / "c.csv")
    assert any("new roof" in s for s in said) and sum("new wall" in s for s in said) == 6, said
    rows, new = mc.read_csv(tmp_path / "c.csv"), mc.measure(ifc)
    fresh = [g for g in new if g not in old]
    assert made["slab"].GlobalId in fresh and mc.list_problems(rows, old, new, fresh=fresh) == []
