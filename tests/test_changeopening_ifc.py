"""Changing a door or window of a finished building: along its wall, up or down, wider or higher, always together with its hole.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import numpy as np
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.placement as up  # noqa: E402
import ifcopenshell.util.unit as uu  # noqa: E402

from test_elements_ifc import model  # noqa: E402
from test_moves_ifc import LEN, T, WID, boxes, house, named  # noqa: E402
from test_takeout_ifc import valid  # noqa: E402
import changeopening  # noqa: E402
import changeopeningcheck as cc  # noqa: E402
import moves  # noqa: E402
import movecheck as mc  # noqa: E402
from common import Resolver  # noqa: E402


def change(ifc, what, **more):
    f = {"op": "change_opening", "element": "$it", **more}
    aliases = {"it": named(ifc, what)}
    return changeopening.change_opening(ifc, Resolver(ifc, {}, aliases), f)


def push(el, k, by):
    """by: metres."""
    m = np.array(up.get_local_placement(el.ObjectPlacement), float)
    m[:3, 3] *= uu.calculate_unit_scale(el.file)
    m[k, 3] += by
    api.geometry.edit_object_placement(el.file, product=el, matrix=m, is_si=True)


def body(ifc):
    return next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")


def swinging(ifc, make, **fill):
    make("opening", "swing", host="$part", offset_mm=3600, width_mm=900, height_mm=2100,
         fill={"ifc_class": "IfcDoor", "operation_type": "SINGLE_SWING_LEFT", **fill})


def span(box):
    """(from, to) in x, y, z, rounded."""
    return [(round(box[k]), round(box[k + 3])) for k in range(3)]


# ---- the step

@pytest.mark.parametrize("version, prefix", [("IFC4", "MILLI"), ("IFC2X3", None)])
def test_a_window_moves_along_its_wall_with_its_hole(version, prefix):
    ifc, _ = house(version=version, prefix=prefix)
    old, before = boxes(ifc), len(valid(ifc))
    change(ifc, "window", by_mm=[-500, 0])
    new = boxes(ifc)
    for n in ("window", "Opening window"):
        assert np.allclose(np.array(new.pop(n)) - old.pop(n), [-500, 0, 0, -500, 0, 0], atol=0.01)
    assert new == old and len(valid(ifc)) <= before


def test_a_window_gets_another_sill_and_height():
    ifc, _ = house()
    change(ifc, "window", sill_mm=300, height_mm=1800)
    new = boxes(ifc)
    assert span(new["window"])[2] == span(new["Opening window"])[2] == (300, 2100)
    assert span(new["window"])[0] == (5000, 6500)
    w = named(ifc, "window")
    assert (w.OverallWidth, w.OverallHeight) == (1500, 1800)


@pytest.mark.parametrize("keep, at", [(None, (4850, 6650)), ("middle", (4850, 6650)), ("west", (5000, 6800)), ("east", (4700, 6500))])
def test_a_wider_window_grows_on_both_sides_or_away_from_the_side_that_stays(keep, at):
    ifc, _ = house()
    old = boxes(ifc)
    change(ifc, "window", width_mm=1800, **({"keep": keep} if keep else {}))
    new = boxes(ifc)
    assert span(new["window"])[0] == span(new["Opening window"])[0] == at
    assert span(new["window"])[1:] == span(old["window"])[1:] and span(new["Opening window"])[1:] == span(old["Opening window"])[1:]
    assert named(ifc, "window").OverallWidth == 1800


def test_everything_in_one_step_in_a_file_in_metres():
    ifc, _ = house(prefix=None)
    change(ifc, "eastwin", by_mm=[0, 400], width_mm=1000, keep="south", sill_mm=1000, height_mm=900)
    new = boxes(ifc)
    assert span(new["eastwin"])[1:] == span(new["Opening eastwin"])[1:] == [(2400, 3400), (1000, 1900)]
    assert named(ifc, "eastwin").OverallWidth == pytest.approx(1.0) and named(ifc, "eastwin").OverallHeight == pytest.approx(0.9)


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("prefix", ["MILLI", None])
def test_a_door_with_a_leaf_is_made_again_at_the_new_size(side, prefix):
    """Frame and leaf as thick as before, hung on the same side, opening the same way."""
    ifc, make = house(prefix=prefix)
    swinging(ifc, make, opens_to=side)
    change(ifc, "swing", width_mm=1000, keep="south", height_mm=2200)
    twin, make = house(prefix=prefix)
    make("opening", "swing", host="$part", offset_mm=3600, width_mm=1000, height_mm=2200,
         fill={"ifc_class": "IfcDoor", "operation_type": "SINGLE_SWING_LEFT", "opens_to": side})
    a, b = (mc.measure(m)[named(m, "swing").GlobalId] for m in (ifc, twin))
    assert a["v"].shape == b["v"].shape and np.abs(np.sort(a["v"], axis=0) - np.sort(b["v"], axis=0)).max() < 0.01
    assert named(ifc, "swing").OperationType == "SINGLE_SWING_LEFT" and ue.get_type(named(ifc, "swing")).Name == "Door SINGLE_SWING_LEFT"


def test_a_hole_without_a_door_can_be_changed_too():
    ifc, make = house()
    make("opening", "hatch", host="$part", offset_mm=3600, width_mm=900, height_mm=1000, sill_mm=1000)
    change(ifc, "Opening hatch", width_mm=1200)
    assert span(boxes(ifc)["Opening hatch"])[1] == (T + 3450, T + 4650)


def test_the_glass_keeps_its_gap_to_the_hole():  # other programs draw the window smaller than its hole
    ifc, _ = house()
    w = named(ifc, "window")
    rep = api.geometry.add_wall_representation(ifc, context=body(ifc), length=1.46, height=1.16, thickness=0.06)
    w.Representation.Representations = [rep]
    push(w, 0, .02)
    push(w, 2, .02)
    old = boxes(ifc)["window"]
    assert span(old)[0] == (5020, 6480)
    change(ifc, "window", width_mm=1000, height_mm=1000, by_mm=[-500, 0])
    new = boxes(ifc)
    assert span(new["Opening window"])[0] == (4750, 5750) and span(new["window"])[0] == (4770, 5730) and span(new["window"])[2] == (920, 1880)


def test_stored_quantities_of_window_and_wall_follow():
    import ifc5d.qto as qto
    from common import quantify
    ifc, _ = house()
    els = {named(ifc, "window"), named(ifc, "gsouth")}
    qto.edit_qtos(ifc, quantify(ifc, els, qto.rules["IFC4QtoBaseQuantities"]))
    old = ue.get_pset(named(ifc, "gsouth"), "Qto_WallBaseQuantities")["NetSideArea"]
    made = change(ifc, "window", width_mm=2500)
    assert moves.requantify(ifc, [made["wall"], *made["fills"]]) == []
    assert ue.get_pset(named(ifc, "window"), "Qto_WindowBaseQuantities")["Width"] == pytest.approx(2500)
    assert old - ue.get_pset(named(ifc, "gsouth"), "Qto_WallBaseQuantities")["NetSideArea"] == pytest.approx(1.2)


# ---- refused, by name and with what fits

@pytest.mark.parametrize("what, more, words", [
    ("window", {"by_mm": [2000, 0]}, r"(?s)window.*geast.*1200 mm"),  # its hole would come out in the corner; 1200 mm is as far as it goes
    ("window", {"by_mm": [0, 500]}, "only go along 'gsouth', which runs east-west"),
    ("window", {"by_mm": [-2000, 0]}, r"part.*950 mm"),  # the inside wall ends there
    ("window", {"width_mm": 5000}, r"part"),
    ("window", {"sill_mm": 2000}, r"higher than gsouth|gsouth.*2800"),
    ("window", {"sill_mm": -50}, r"below|under"),
    ("window", {"width_mm": 0}, "wide"),
    ("window", {"width_mm": 1600, "keep": "north"}, "north.*(east|west)"),
    ("gsouth", {"by_mm": [100, 0]}, "door, a window or an opening"),
    ("window", {"by_mm": [0, 0]}, "nothing"),
])
def test_refusals_say_what_is_in_the_way(what, more, words):
    ifc, _ = house()
    old = boxes(ifc)
    with pytest.raises(ValueError, match=words):
        change(ifc, what, **more)
    assert boxes(ifc) == old


def test_two_windows_dont_share_a_place():
    ifc, make = house()
    make("opening", "second", host="$gsouth", offset_mm=1500, width_mm=800, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    with pytest.raises(ValueError, match=r"second.*up to 2700 mm"):
        change(ifc, "window", by_mm=[-3600, 0])


def test_a_window_doesnt_come_out_behind_a_column_or_through_the_gable():
    ifc, make = house(roof=None)
    make("column", "post", container="$g", at_mm=[4600, 370], height_mm=2800, profile="HEA120")
    with pytest.raises(ValueError, match="post"):
        change(ifc, "window", by_mm=[-600, 0])


def test_a_window_in_a_gable_stays_under_its_slopes():
    ifc, make = house()
    gable = next(e for e in ifc.by_type("IfcWall") if e.Name not in ("gsouth", "geast", "gnorth", "gwest", "part"))
    from elements import host_extent
    b = boxes(ifc)[gable.Name]
    axis = 0 if b[3] - b[0] > b[4] - b[1] else 1
    aliases = {"g": gable}
    import elements
    lo, hi = host_extent(gable)
    mid = (lo[0] + hi[0]) * 500
    elements.opening(ifc, Resolver(ifc, {}, aliases), body(ifc), {"op": "opening", "name": "attic", "host": "$g", "offset_mm": mid - 300, "width_mm": 600,
                                                                 "height_mm": 600, "sill_mm": lo[2] * 1000 + 300, "fill": {"ifc_class": "IfcWindow"}})
    by = [0, 0]
    by[axis] = 2000
    with pytest.raises(ValueError, match="slop|roof"):
        change(ifc, "attic", by_mm=by)
    by[axis] = 200
    change(ifc, "attic", by_mm=by)


def test_a_curved_wall_is_refused():
    ifc, make = model("IFC4", "MILLI")
    make("wall", "bow", container="$g", start_mm=[0, 0], end_mm=[6000, 0], through_mm=[3000, 1500], height_mm=2800, thickness_mm=200)
    make("opening", "w", host="$bow", offset_mm=2000, width_mm=900, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    with pytest.raises(ValueError, match="curved"):
        change(ifc, "w", by_mm=[100, 0])


def test_a_window_with_a_shape_of_its_own_moves_but_isnt_stretched():
    ifc, _ = house()
    w = named(ifc, "window")
    items = [i for x in (0, 1.4) for i in api.geometry.add_wall_representation(ifc, context=body(ifc), length=0.1 + x, height=1.2, thickness=0.06).Items]
    w.Representation.Representations[0].Items = items
    change(ifc, "window", by_mm=[-300, 0])
    with pytest.raises(ValueError, match="window.*shape"):
        change(ifc, "window", width_mm=1000)


def test_in_a_wall_of_two_leaves_both_holes_change():
    ifc, make = house(roof=None)
    make("wall", "brick", container="$g", start_mm=[0, -100], end_mm=[LEN, -100], height_mm=2800, thickness_mm=100, align="left")
    make("opening", "outer", host="$brick", offset_mm=5000, width_mm=1500, height_mm=1200, sill_mm=900)
    made = change(ifc, "window", by_mm=[-300, 0], width_mm=1800, keep="west")
    assert span(boxes(ifc)["Opening outer"])[0] == span(boxes(ifc)["Opening window"])[0] == (4700, 6500) and len(made["leaves"]) == 2


# ---- the check

def checked(ifc, what, spoil=None, tmp=None, list_too=None, **more):
    before, was = moves.snapshot(ifc), cc.read(ifc)
    made = change(ifc, what, **more)
    if spoil:
        spoil(ifc)
    moves.write_changes(ifc, before, tmp / "changes.csv")
    rows = mc.read_csv(tmp / "changes.csv")
    if list_too:
        list_too(rows)
    step = {"opening": made["opening"], "by": more.get("by_mm", [0, 0]), "width": more.get("width_mm"), "height": more.get("height_mm"),
            "sill": more.get("sill_mm"), "keep": more.get("keep", "middle")}
    return cc.compare(was, cc.read(ifc), [step], rows)


GOOD = [("window", {"by_mm": [-500, 0]}), ("window", {"width_mm": 1800, "keep": "west"}), ("window", {"width_mm": 1000, "keep": "east", "by_mm": [200, 0]}),
        ("eastwin", {"sill_mm": 500, "height_mm": 1600}), ("eastwin", {"width_mm": 800, "keep": "north"}), ("door", {"by_mm": [0, 300], "width_mm": 1000})]


@pytest.mark.parametrize("what, more", GOOD)
@pytest.mark.parametrize("prefix", ["MILLI", None])
def test_the_check_passes_what_was_asked_for(what, more, prefix, tmp_path):
    ifc, _ = house(prefix=prefix)
    found = checked(ifc, what, tmp=tmp_path, **more)
    assert found["problems"] == [] and found["warnings"] == []


@pytest.mark.parametrize("side", ["left", "right"])
def test_the_check_passes_a_door_with_a_leaf(side, tmp_path):
    ifc, make = house()
    swinging(ifc, make, opens_to=side)
    assert checked(ifc, "swing", tmp=tmp_path, width_mm=800, keep="north")["problems"] == []


def test_the_check_says_what_changed(tmp_path):
    ifc, _ = house()
    found = checked(ifc, "window", tmp=tmp_path, by_mm=[-500, 0], width_mm=1000)
    assert found["changed"] == ["window: 1500 x 1200 mm -> 1000 x 1200 mm, moved 500 mm along gsouth, sill 900 mm; in living"]


@pytest.mark.parametrize("spoil, words", [
    (lambda i: push(named(i, "Opening window"), 0, .015), "hole of window.*15 mm"),
    (lambda i: push(named(i, "window"), 0, .015), "window.*15 mm"),
    (lambda i: push(named(i, "window"), 1, .3), "window.*(across|through|300 mm)"),
    (lambda i: push(named(i, "Opening window"), 1, .2), "window.*(right through|through gsouth)"),
    (lambda i: push(named(i, "gnorth"), 0, .012), "gnorth changed"),
    (lambda i: setattr(named(i, "window"), "OverallWidth", 1234), "window.*1234"),
    (lambda i: api.root.remove_product(i, product=named(i, "eastwin")), "eastwin is gone"),
])
def test_the_check_names_each_fault(spoil, words, tmp_path):
    import re
    ifc, _ = house()
    found = checked(ifc, "window", spoil=spoil, tmp=tmp_path, by_mm=[-500, 0], width_mm=1000)
    assert any(re.search(words, p) for p in found["problems"]), found["problems"]


def test_the_check_wants_the_list_to_be_right(tmp_path):
    ifc, _ = house()
    found = checked(ifc, "window", tmp=tmp_path, by_mm=[-500, 0], list_too=lambda rows: rows.clear())
    assert any("window" in p and "list" in p for p in found["problems"])


def test_a_door_that_now_hangs_on_the_other_side_is_a_problem(tmp_path):
    ifc, make = house()
    swinging(ifc, make)

    def turn(i):
        named(i, "swing").OperationType = "SINGLE_SWING_RIGHT"
    assert any("swing" in p and "opens" in p for p in checked(ifc, "swing", spoil=turn, tmp=tmp_path, width_mm=800)["problems"])


def test_a_window_that_ends_up_in_another_room_is_a_warning(tmp_path):
    ifc, _ = house()
    found = checked(ifc, "window", tmp=tmp_path, by_mm=[-4300, 0])
    assert found["problems"] == [] and found["warnings"] == ["window is in left room now, before in living"]


# ---- every door and window in its hole, whatever the job did

def test_a_window_moved_without_its_hole_is_found():
    ifc, _ = house()
    old = cc.out_of_place(ifc)
    push(named(ifc, "window"), 0, .5)
    assert old == {} and list(cc.out_of_place(ifc).values()) == ["window stands 500 mm beside its hole"]


def test_a_window_a_bit_larger_than_its_hole_is_fine():  # frames that lap over the wall
    ifc, _ = house()
    w = named(ifc, "window")
    rep = api.geometry.add_wall_representation(ifc, context=body(ifc), length=1.6, height=1.3, thickness=0.06)
    w.Representation.Representations = [rep]
    push(w, 0, -.05)
    push(w, 2, -.05)
    assert cc.out_of_place(ifc) == {}


def test_only_what_is_needed_is_measured_for_that():
    ifc, _ = house()
    w = named(ifc, "window")
    assert set(mc.measure(ifc, [w])) == {w.GlobalId}


@pytest.mark.parametrize("turn", [30, -50, 120])
def test_in_a_wall_at_an_angle_it_goes_along_the_wall(turn, tmp_path):
    ifc, make = model("IFC4", "MILLI")
    way = np.array([np.cos(np.radians(turn)), np.sin(np.radians(turn))])
    make("wall", "aslant", container="$g", start_mm=[0, 0], end_mm=(way * 6000).tolist(), height_mm=2800, thickness_mm=200)
    make("opening", "w", host="$aslant", offset_mm=2000, width_mm=1000, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    side = {30: "east", -50: "south", 120: "north"}[turn]  # its far end
    old = mc.measure(ifc)[named(ifc, "w").GlobalId]["v"][:, :2] @ way
    assert checked(ifc, "w", tmp=tmp_path, by_mm=(way * 700).round(1).tolist(), width_mm=1400, keep=side)["problems"] == []
    new = mc.measure(ifc)[named(ifc, "w").GlobalId]["v"][:, :2] @ way
    assert new.max() - old.max() == pytest.approx(700, abs=0.2) and new.max() - new.min() == pytest.approx(1400, abs=0.01)
