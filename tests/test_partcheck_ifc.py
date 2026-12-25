"""The check of a wall that was moved in part, and of what went along: right ones pass, each planted fault is named.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402

from test_movecheck_ifc import push  # noqa: E402
from test_moves_ifc import house, named  # noqa: E402
from test_wallparts_ifc import POST, go  # noqa: E402
import movecheck as mc  # noqa: E402
import moves  # noqa: E402


def found(by, wall, part=None, take=(), spoil=None, make_first=None, claim=None, **options):
    more = {k: options.pop(k) for k in ("storeys_",) if k in options}
    ifc, make = house(**{"roof": None, **options})
    if make_first:
        make_first(make)
    old = mc.measure(ifc)
    step = {"walls": [named(ifc, wall).GlobalId], "by": by, "take": [named(ifc, n).GlobalId for n in take]}
    if part:
        step["part"] = {"room": named(ifc, part).GlobalId} if isinstance(part, str) else {"from": part[0], "to": part[1]}
    if more:
        step["storeys"] = more["storeys_"]
    go(ifc, by, wall, part, take, **({"storeys": more["storeys_"]} if more else {}))
    fresh = [w.GlobalId for w in ifc.by_type("IfcWall") if w.GlobalId not in old]
    if spoil:
        spoil(ifc)
    new = mc.measure(ifc)
    return mc.compare(old, new, [step], fresh=[g for g in fresh if g in new])["problems"]


@pytest.mark.parametrize("by,wall,part,options", [
    ([0, 1000], "gnorth", (1000, 3000), {}), ([0, -1000], "gnorth", (1000, 3000), {}), ([0, 1000], "gnorth", "living", {}), ([0, 1000], "gnorth", "left room", {}),
    ([0, -800], "gsouth", (4000, 7500), {}), ([0, -800], "gsouth", (1000, 3000), {}), ([-800, 0], "part", (3500, 5700), {"roof": "gable"}),
    ([700, 0], "part", (300, 1500), {}), ([0, 1000], "gnorth", (1000, 3000), {"storeys": 2}), ([0, 1000], "gsouth", "left room", {}),
    ([0, 1000], "gnorth", (1000, 3000), {"storeys": 2, "roof": "gable", "storeys_": "this"}), ([0, 1000], "gnorth", "living", {"between": True}),
    ([1000, 0], "geast", (1000, 5000), {}), ([-1000, 0], "geast", (1000, 5000), {}), ([-900, 0], "gwest", (3000, 6000), {}), ([0, 200], "gnorth", (1000, 3000), {}),
    ([0, 1000], "gnorth", (1000, 4000), {}), ([0, 1000], "gnorth", (2000, 6000), {}), ([0, -1000], "gnorth", (2000, 6000), {}),
])
def test_a_right_bay_or_recess_passes(by, wall, part, options):
    assert found(by, wall, part, **options) == []


def outline(name, points):
    """Give the element another outline (mm, in its own plane)."""
    def do(ifc):
        solid = next(r for r in named(ifc, name).Representation.Representations if r.RepresentationIdentifier == "Body").Items[0]
        ring = [ifc.createIfcCartesianPoint([float(c) for c in p]) for p in points]
        solid.SweptArea = ifc.createIfcArbitraryClosedProfileDef("AREA", None, ifc.createIfcPolyline([*ring, ring[0]]))
    return do


def drop(name):
    return lambda ifc: api.root.remove_product(ifc, product=named(ifc, name))


def rehost(ifc):
    hole = named(ifc, "window").FillsVoids[0].RelatingOpeningElement
    hole.VoidsElements[0].RelatingBuildingElement = named(ifc, "gnorth")


@pytest.mark.parametrize("by,wall,part,spoil,said", [
    ([0, 1000], "gnorth", (1000, 3000), push("gnorth", [0, 10, 0]), "gnorth isn't"),
    ([0, 1000], "gnorth", (1000, 3000), push("gnorth end 1", [20, 0, 0]), "end wall"),
    ([0, 1000], "gnorth", (1000, 3000), push("gnorth end 2", [0, 0, 50]), "end wall"),
    ([0, 1000], "gnorth", (1000, 3000), drop("gnorth end 2"), "end wall"),
    ([0, 1000], "gnorth", (1000, 3000), drop("gnorth part 3"), "rest of gnorth"),
    ([0, 1000], "gnorth", (1000, 3000), outline("gnorth end 1", [[0, -300], [900, -300], [900, 0], [0, 0]]), "end wall"),
    ([0, 1000], "gnorth", (1000, 3000), outline("left room", [[0, 0], [3650, 0], [3650, 5400], [0, 5400]]), "left room"),
    ([0, 1000], "gnorth", (1000, 3000), outline("gslab", [[0, 0], [8000, 0], [8000, 7000], [0, 7000]]), "gslab"),
    ([0, 1000], "gnorth", (1000, 3000), push("part", [0, 5, 0]), "part changed"),
    ([0, 1000], "gnorth", "living", push("geast", [0, 5, 0]), "geast"),
    ([0, -800], "gsouth", (4000, 7500), push("window", [0, 800, 0]), "window"),
    ([0, -800], "gsouth", (1000, 3000), rehost, "opening.*window|Opening window"),
])
def test_a_fault_is_named(by, wall, part, spoil, said):
    import re
    got = found(by, wall, part, spoil=spoil)
    assert any(re.search(said, p) for p in got), got


def frame(make):
    make("column", "post", container="$g", at_mm=[2000, 5600], height_mm=2800, profile=POST)
    make("column", "other", container="$g", at_mm=[2500, 5600], height_mm=2800, profile=POST)


def test_what_went_along_is_checked_too():
    assert found([0, 1000], "gnorth", (1000, 3000), take=["post"], make_first=frame) == []
    assert found([0, 1000], "gnorth", take=["post"], make_first=frame) == []
    assert any("post" in p for p in found([0, 1000], "gnorth", take=["post"], make_first=frame, spoil=push("post", [0, -1000, 0])))
    assert any("other" in p for p in found([0, 1000], "gnorth", take=["post"], make_first=frame, spoil=push("other", [0, 1000, 0])))


def test_a_new_wall_must_be_in_the_list(tmp_path):
    ifc, _ = house(roof=None)
    old, before = mc.measure(ifc), moves.snapshot(ifc)
    go(ifc, [0, 1000], "gnorth", (1000, 3000))
    moves.write_changes(ifc, before, tmp_path / "c.csv")
    new, rows = mc.measure(ifc), mc.read_csv(tmp_path / "c.csv")
    fresh = [g for g in new if g not in old and new[g]["kind"] == "IfcWall"]
    assert mc.list_problems(rows, old, new, fresh=fresh) == []
    gone = dict(rows)
    gone.pop(fresh[0])
    assert any("isn't in the list" in p for p in mc.list_problems(gone, old, new, fresh=fresh))
    rows[fresh[1]] = {**rows[fresh[1]], "Size_x_after_mm": "77"}
    assert any("77" in p for p in mc.list_problems(rows, old, new, fresh=fresh))
    assert any("never" in p for p in mc.list_problems(rows, old, new))


def test_what_ran_through_the_wall_before_may_still_do_so():
    """Foreign models often let walls run up through the floor above. That isn't new when such a wall is cut."""
    import partcheck
    ifc, make = house(roof=None)
    make("slab", "deck", container="$g", outline_mm=[[0, 0], [8000, 0], [8000, 6000], [0, 6000]], depth_mm=200, top_mm=2800)
    make("column", "beside", container="$g", at_mm=[2000, 5600], height_mm=2800, profile=POST)
    m = {e["name"]: e for e in mc.measure(ifc).values()}
    assert partcheck.overlapped(m["gnorth"], m["deck"])
    assert not partcheck.overlapped(m["gnorth"], m["beside"]) and not partcheck.overlapped(m["gnorth"], m["gslab"])
    fresh = {"p": ("w", "rest"), "e": ("w", "end")}
    model = {"w": m["gnorth"], "deck": m["deck"], "beside": m["beside"]}
    assert not partcheck.newly_into(("deck", "p"), model, fresh) and not partcheck.newly_into(("deck", "e"), model, fresh)
    assert partcheck.newly_into(("beside", "p"), model, fresh)
    assert partcheck.newly_into(("e", "x"), {**model, "x": {**m["beside"], "v": m["beside"]["v"] + [0, 200, 0]}}, fresh)  # an end wall may only do so with floors
