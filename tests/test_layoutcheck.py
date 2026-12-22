"""The layout check's reasoning (blender/layoutcheck.py): pure numpy on boxes and contacts, so it runs without Blender."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import layoutcheck as lc  # noqa: E402


def item(id_, lo, hi, cls="IfcWall", storey="G", **kw):
    return {"id": id_, "name": id_, "class": cls, "lo": lo, "hi": hi, "storey": storey, **kw}


STOREYS = {"G": 0.0, "L1": 3000.0}
FLOOR = item("floor", [0, 0, -200], [8000, 6000, 0], "IfcSlab")
WALL = item("wall", [0, 0, 0], [8000, 250, 3000])


def kinds(items, contacts, **kw):
    return {(f["element"], f["problem"]) for f in lc.findings(items, contacts, STOREYS, **kw)}


def test_a_sound_model_has_no_findings():
    assert kinds([FLOOR, WALL], [("floor", "wall")]) == set()


def test_something_in_mid_air_is_floating():
    lamp = item("lamp", [3000, 3000, 1500], [3200, 3200, 1700], "IfcLightFixture")
    found = lc.findings([FLOOR, WALL, lamp], [("floor", "wall")], STOREYS)
    assert [(f["element"], f["problem"]) for f in found] == [("lamp", "floating")]
    assert found[0]["gap_below_mm"] == 1500


def test_things_that_hold_each_other_up_are_not_floating():
    shelf = item("shelf", [3000, 250, 1500], [3200, 450, 1700], "IfcFurniture")
    box = item("box", [3000, 250, 1700], [3100, 350, 1800], "IfcFurniture")
    assert kinds([FLOOR, WALL, shelf, box], [("floor", "wall"), ("wall", "shelf"), ("shelf", "box")]) == set()


def test_a_floating_group_is_reported_once():
    a = item("a", [3000, 3000, 1500], [3200, 3200, 1700], "IfcMember")
    b = item("b", [3000, 3000, 1700], [3200, 3200, 1900], "IfcMember")
    found = lc.findings([FLOOR, a, b], [("a", "b")], STOREYS)
    assert len(found) == 1 and found[0]["element"] == "a" and found[0]["with"] == ["b"]


def test_a_column_grid_without_a_slab_stands_on_the_ground():
    cols = [item(f"c{i}", [i * 6000, 0, 0], [i * 6000 + 200, 200, 3000], "IfcColumn") for i in range(3)]
    assert kinds(cols, []) == set()


def test_parts_of_one_assembly_hold_together():
    base = item("skid/base", [2000, 2000, 0], [3000, 3000, 100], "IfcPlate", group="skid")
    pipe = item("skid/pipe", [2000, 2000, 400], [3000, 2100, 500], "IfcPipeSegment", group="skid")
    assert kinds([FLOOR, base, pipe], [("floor", "skid/base")]) == set()


def test_wrong_storey_too_high_and_too_low():
    up = item("up", [0, 0, 3000], [8000, 250, 6000])
    low = item("low", [0, 0, 0], [8000, 250, 2200], storey="L1")
    assert kinds([FLOOR, WALL, up, low], [("floor", "wall"), ("wall", "up"), ("wall", "low")]) == {
        ("up", "above_its_storey"), ("low", "below_its_storey")}


def test_floor_slabs_and_roofs_belong_to_the_storey_they_are_in():
    upper = item("upper", [0, 0, 2800], [8000, 6000, 3000], "IfcSlab", storey="L1")
    ceiling = item("ceiling", [0, 0, 2800], [8000, 6000, 3000], "IfcSlab", storey="G")
    footing = item("footing", [0, 0, -1800], [500, 500, -1200], "IfcFooting")
    assert kinds([FLOOR, WALL, upper, ceiling, footing], [("floor", "wall"), ("wall", "upper"), ("wall", "ceiling")]) == set()


def test_outside_the_building():
    desk = item("desk", [9500, 0, 0], [10500, 800, 750], "IfcFurniture")
    found = lc.findings([FLOOR, WALL, desk], [("floor", "wall")], STOREYS)
    assert [(f["element"], f["problem"]) for f in found] == [("desk", "outside_building")]
    assert found[0]["distance_mm"] == 1500


def test_site_equipment_outside_is_fine_but_not_a_kilometre_away():
    tank = item("tank", [12000, 0, 0], [13000, 1000, 2000], "IfcTank", storey=None)
    lost = item("lost", [1_200_000, 0, 0], [1_201_000, 1000, 2000], "IfcTank", storey=None)
    assert kinds([FLOOR, WALL, tank, lost], [("floor", "wall")]) == {("lost", "far_away")}


def test_only_the_jobs_own_elements_are_reported():
    lamp = item("lamp", [3000, 3000, 1500], [3200, 3200, 1700], "IfcLightFixture")
    assert kinds([FLOOR, WALL, lamp], [("floor", "wall")], only={"wall"}) == set()


def test_floating_over_a_hole_says_so():
    # An open frame: its box reaches under the tank, but the clearance test found no contact.
    frame = item("frame", [2000, 2000, 0], [4000, 4000, 100], "IfcMember")
    tank = item("tank", [2500, 2500, 100], [3500, 3500, 1100], "IfcTank")
    found = lc.findings([FLOOR, frame, tank], [("floor", "frame")], STOREYS)
    assert [(f["element"], f["problem"]) for f in found] == [("tank", "floating")]
    assert found[0]["over_a_gap_in"] == "frame" and "gap_below_mm" not in found[0]
