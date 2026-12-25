"""The check of moved walls: it works out from the old model where every corner should be, and names what isn't there.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_moves_ifc.py; skipped otherwise.
"""
import math

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402
import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.placement as up  # noqa: E402

from test_elements_ifc import model  # noqa: E402
from test_moves_ifc import LEN, T, WID, house, move, named  # noqa: E402
import movecheck as mc  # noqa: E402


def moved(by, *walls, roof="gable", storeys=1, spoil=None, make_first=None, **options):
    """What the check says about a move, after `spoil` has changed the finished model behind its back."""
    ifc, make = house(roof=roof, storeys=storeys, **options)
    if make_first:
        make_first(make)
    old = mc.measure(ifc)
    guids = [named(ifc, w).GlobalId for w in walls]
    move(ifc, by, *walls)
    if spoil:
        spoil(ifc)
    return mc.compare(old, mc.measure(ifc), [{"walls": guids, "by": by}])["problems"]


def push(name, by):
    def do(ifc):
        e = named(ifc, name)
        m = np.array(up.get_local_placement(e.ObjectPlacement))
        m[:3, 3] += by
        api.geometry.edit_object_placement(ifc, product=e, matrix=m, is_si=False)
    return do


def stretch(name, k, by):
    """Move the corners of an element's outline that are furthest along its own axis k."""
    def do(ifc):
        solid = named(ifc, name).Representation.Representations[0].Items[0]
        pts = solid.SweptArea.OuterCurve.Points
        co = [list(p.Coordinates) for p in pts]
        far = max(c[k] for c in co)
        solid.SweptArea.OuterCurve = ifc.createIfcPolyline([ifc.createIfcCartesianPoint([v + (by if i == k and abs(c[k] - far) < 1 else 0) for i, v in enumerate(c)]) for c in co])
    return do


@pytest.mark.parametrize("by,wall,options", [
    ([1000, 0], "geast", {}), ([1000, 0], "geast", {"storeys": 2}), ([-1000, 0], "gwest", {}), ([0, 1000], "gnorth", {}), ([0, -700], "gsouth", {"storeys": 2}),
    ([-800, 0], "part", {}), ([1000, 0], "geast", {"roof": "hip"}), ([0, 900], "gnorth", {"roof": "hip"}), ([1000, 0], "geast", {"roof": None}), ([-600, 0], "geast", {}),
])
def test_a_right_move_passes(by, wall, options):
    assert moved(by, wall, **options) == []


@pytest.mark.parametrize("by,wall,spoil,said", [
    ([1000, 0], "geast", push("geast", [10, 0, 0]), "geast"),
    ([1000, 0], "geast", push("eastwin", [-1000, 0, 0]), "eastwin"),
    ([1000, 0], "geast", push("Opening eastwin", [-1000, 0, 0]), "eastwin"),
    ([1000, 0], "geast", stretch("gsouth", 0, -100), "gsouth"),
    ([1000, 0], "geast", stretch("gslab", 0, -1000), "gslab"),
    ([1000, 0], "geast", stretch("living", 0, -1000), "living"),
    ([1000, 0], "geast", push("part", [30, 0, 0]), "part"),
    ([1000, 0], "geast", push("window", [5, 0, 0]), "window"),
    ([1000, 0], "geast", push("roof Gable +x", [-50, 0, 0]), "Gable"),
    ([0, 1000], "gnorth", push("roof +y", [0, 0, 40]), "roof"),
    ([0, 1000], "gnorth", push("roof -y", [0, -60, 0]), "roof"),
])
def test_a_fault_is_found_and_named(by, wall, spoil, said):
    found = moved(by, wall, spoil=spoil)
    assert found and any(said in p for p in found), found


def test_a_wall_above_that_stayed_is_named():
    def back(ifc):
        push("ueast", [-1000, 0, 0])(ifc)
    assert any("ueast" in p for p in moved([1000, 0], "geast", storeys=2, spoil=back))


def test_a_gable_that_no_longer_reaches_the_roof_is_named():
    def low(ifc):
        solid = named(ifc, "roof Gable +x").Representation.Representations[0].Items[0]
        co = [list(p.Coordinates) for p in solid.SweptArea.OuterCurve.Points]
        top = max(c[1] for c in co)
        solid.SweptArea.OuterCurve = ifc.createIfcPolyline([ifc.createIfcCartesianPoint((c[0], c[1] - (150.0 if c[1] == top else 0))) for c in co])
    assert any("Gable +x" in p and "roof" in p for p in moved([0, 1000], "gnorth", spoil=low))


def test_something_gone_is_named():
    assert any("window" in p for p in moved([1000, 0], "geast", spoil=lambda ifc: api.root.remove_product(ifc, product=named(ifc, "window"))))


def test_the_list_says_what_changed_and_the_check_measures_it_again(tmp_path):
    ifc, _ = house()
    old = mc.measure(ifc)
    import moves
    before = moves.snapshot(ifc)
    move(ifc, [1000, 0], "geast")
    said = moves.write_changes(ifc, before, tmp_path / "changes.csv")
    new = mc.measure(ifc)
    rows = mc.read_csv(tmp_path / "changes.csv")
    names = {r["Name"] for r in rows.values()}
    assert {"geast", "gsouth", "gnorth", "gslab", "living", "eastwin", "roof -y", "roof Gable +x"} <= names and not {"gwest", "part", "left room", "window"} & names
    living = next(r for r in rows.values() if r["Name"] == "living")
    assert (living["Size_x_before_mm"], living["Size_x_after_mm"]) == ("3650", "4650") and living["Area_after_m2"] == f"{4.65 * 5.4:.2f}"
    assert any("living" in s and "3650 x 5400" in s and "4650 x 5400" in s for s in said)
    assert mc.list_problems(rows, old, new) == []
    g = named(ifc, "gslab").GlobalId
    assert any("gslab" in p for p in mc.list_problems({k: r for k, r in rows.items() if k != g}, old, new))
    assert any("gslab" in p and "Size_x_after_mm" in p for p in mc.list_problems({**rows, g: {**rows[g], "Size_x_after_mm": "8900"}}, old, new))
    p = named(ifc, "part").GlobalId
    assert any("part" in x for x in mc.list_problems({**rows, p: {**rows[g], "Name": "part"}}, old, new))


@pytest.mark.parametrize("by,wall", [([1000, 0], "geast"), ([0, 600], "gnorth"), ([0, -600], "gsouth"), ([-500, 0], "gwest")])
def test_walls_that_only_meet_at_the_corner_are_followed(by, wall):
    """The usual way to build a corner: the south and north walls run through, the east and west walls stand between them."""
    ifc, _ = house(roof=None, between=True)
    old = mc.measure(ifc)
    guid = named(ifc, wall).GlobalId
    move(ifc, by, wall)
    assert mc.compare(old, mc.measure(ifc), [{"walls": [guid], "by": by}])["problems"] == []


def test_two_moves_one_after_the_other():
    ifc, _ = house(between=True)
    old = mc.measure(ifc)
    steps = [{"walls": [named(ifc, w).GlobalId], "by": by} for w, by in (("geast", [1000, 0]), ("gnorth", [0, 600]))]
    for w, by in (("geast", [1000, 0]), ("gnorth", [0, 600])):
        move(ifc, by, w)
    assert mc.compare(old, mc.measure(ifc), steps)["problems"] == []


POST = {"shape": "rectangle", "width_mm": 200, "depth_mm": 200}


def with_frame(make):
    make("column", "post against", container="$g", at_mm=[LEN - T - 100, 1500], height_mm=2800, profile=POST)
    make("column", "post in", container="$g", at_mm=[LEN - T / 2, 5000], height_mm=2800, profile=POST)
    make("beam", "joist", container="$g", start_mm=[4000, 3000], end_mm=[LEN - T, 3000], top_mm=2700, profile=POST)
    make("beam", "bearing", container="$g", start_mm=[4000, 4500], end_mm=[LEN - 50, 4500], top_mm=2700, profile=POST)
    make("beam", "lintel", container="$g", start_mm=[LEN - T / 2, 2000], end_mm=[LEN - T / 2, 3500], top_mm=2700, profile=POST)
    make("beam", "other", container="$g", start_mm=[4000, 1000], end_mm=[6000, 1000], top_mm=2700, profile=POST)


def test_columns_and_beams_at_the_moved_wall():
    """In the wall: goes along. A beam that ends on it: longer. Only standing against it: stays."""
    ifc, make = house(roof=None)
    with_frame(make)
    old = mc.measure(ifc)
    guid = named(ifc, "geast").GlobalId
    move(ifc, [1000, 0], "geast")
    new = mc.measure(ifc)
    grown = {n: [round(float(new[g]["v"][:, 0].min() - old[g]["v"][:, 0].min())), round(float(new[g]["v"][:, 0].max() - old[g]["v"][:, 0].max()))]
             for n in ("post against", "post in", "joist", "bearing", "lintel", "other") for g in [named(ifc, n).GlobalId]}
    assert grown == {"post against": [0, 0], "post in": [1000, 1000], "joist": [0, 1000], "bearing": [0, 1000], "lintel": [1000, 1000], "other": [0, 0]}
    assert mc.compare(old, new, [{"walls": [guid], "by": [1000, 0]}])["problems"] == []


@pytest.mark.parametrize("name,by", [("joist", [-1000, 0, 0]), ("post in", [-1000, 0, 0]), ("post against", [1000, 0, 0]), ("lintel", [-1000, 0, 0])])
def test_a_column_or_beam_in_the_wrong_place_is_named(name, by):
    found = moved([1000, 0], "geast", roof=None, make_first=with_frame, spoil=push(name, by))
    assert any(name in p for p in found), found


@pytest.mark.parametrize("turn", [0, 30, 90, 117])
def test_the_length_of_a_wall_is_measured_along_it(turn):
    ifc, make = model()
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    for name, long in (("short", 1000), ("long", 4000)):
        make("wall", name, container="$g", start_mm=[0, 0], end_mm=[long * c, long * s], height_mm=2800, thickness_mm=300)
        assert mc.long_side(mc.measure(ifc)[named(ifc, name).GlobalId]) == pytest.approx(long, abs=0.5)


def test_a_curved_wall_has_no_long_side():
    ifc, make = model()
    make("wall", "bow", container="$g", start_mm=[0, 0], through_mm=[2000, 1500], end_mm=[4000, 0], height_mm=2800, thickness_mm=300)
    assert mc.long_side(mc.measure(ifc)[named(ifc, "bow").GlobalId]) is None
