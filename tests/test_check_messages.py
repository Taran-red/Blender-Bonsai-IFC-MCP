"""check_job's refusals should say what to write instead, and catch openings that overlap in one wall."""
import copy

import pytest

from blender_mcp import loops
from blender_mcp.schema import check


def room(*openings, **parameters):
    return {
        "schema_version": 1, "job_id": "t-room-r1", "document_type": "ifc_new", "units": "mm",
        "parameters": parameters, "dependencies": {},
        "features": [
            {"op": "new_project", "name": "T", "storeys": [{"name": "G", "elevation_mm": 0, "as": "g"}]},
            {"op": "wall", "name": "W1", "container": "$g", "start_mm": [0, 0], "end_mm": [8000, 0],
             "height_mm": 3000, "thickness_mm": 200, "as": "w1"},
            {"op": "wall", "name": "W2", "container": "$g", "start_mm": [0, 5000], "end_mm": [8000, 5000],
             "height_mm": 3000, "thickness_mm": 200, "as": "w2"},
            *copy.deepcopy(openings)],
        "outputs": {"model": "t.ifc"}, "validation": {"expect_counts": {"IfcWall": 2}}}


def hole(name, offset, width, sill=0, height=2100, host="$w1", cls="IfcDoor"):
    return {"op": "opening", "name": name, "host": host, "offset_mm": offset, "sill_mm": sill, "width_mm": width,
            "height_mm": height, "fill": {"ifc_class": cls}}


def only(problems):
    assert len(problems) == 1, problems
    return problems[0]


def test_wrong_field_names_the_right_one():
    bad = hole("D", 1000, 900)
    bad["wall"] = bad.pop("host")
    p = only(check(room(bad)))
    assert "features/3" in p and "'wall'" in p and "did you mean 'host'" in p


def test_wrong_field_for_the_storey():
    job = room()
    job["features"][1]["storey"] = job["features"][1].pop("container")
    assert "did you mean 'container'" in only(check(job))


def test_misspelt_field_is_suggested():
    job = room()
    job["features"][1]["thicknes_mm"] = job["features"][1].pop("thickness_mm")
    assert "did you mean 'thickness_mm'" in only(check(job))


def test_unknown_field_with_no_likely_match_lists_the_fields():
    job = room()
    job["features"][1]["colour"] = "red"
    p = only(check(job))
    assert "'colour'" in p and "did you mean" not in p and "height_mm" in p and "base_mm" in p


def test_missing_fields_are_one_problem():
    job = room()
    del job["features"][1]["height_mm"], job["features"][1]["thickness_mm"]
    p = only(check(job))
    assert "height_mm" in p and "thickness_mm" in p and "wall needs" in p


def test_unknown_op_suggests_the_closest():
    job = room()
    job["features"][1]["op"] = "walls"
    p = only(check(job))
    assert "unknown op 'walls'" in p and "did you mean 'wall'" in p


def test_overlapping_door_and_window_are_refused():
    p = only(check(room(hole("D1", 1000, 1000), hole("N1", 1700, 1500, sill=900, height=1200, cls="IfcWindow"))))
    assert "features[4]" in p and "N1" in p and "D1" in p and "300 mm" in p


def test_overlap_uses_parameters():
    job = room(hole("D1", {"param": "at"}, 1000), hole("D2", 2500, 900), at=2000)
    assert "overlaps" in only(check(job))
    job["parameters"]["at"] = 1500
    assert check(job) == []


@pytest.mark.parametrize("second", [
    hole("D2", 2000, 900),                                             # side by side, touching
    hole("N1", 1000, 1000, sill=2100, height=500, cls="IfcWindow"),    # a fanlight right above the door
    hole("D2", 1000, 1000, host="$w2"),                                # same place in another wall
])
def test_openings_that_only_touch_are_fine(second):
    assert check(room(hole("D1", 1000, 1000), second)) == []


def test_plain_voids_may_overlap():
    a, b = hole("V1", 1000, 1000), hole("V2", 1500, 1000)
    del a["fill"], b["fill"]
    assert check(room(a, b)) == []


def test_circle_functions_work_in_degrees():
    assert loops.evaluate("1000*cos(60)", {}) == pytest.approx(500)
    assert loops.evaluate("1000*sin(90)", {}) == 1000
    assert loops.evaluate("1000*cos(90)", {}) == 0
    assert loops.evaluate("sqrt(9) + tan(45)", {}) == 4
    with pytest.raises(loops.ExprError, match="sqrt"):
        loops.evaluate("sqrt(0-1)", {})
    with pytest.raises(loops.ExprError, match="tan"):
        loops.evaluate("tan(90)", {})
