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


# ---- shapes that can't be built are refused before Blender starts

def shape_job(op, **f):
    base = {"wall": {"start_mm": [0, 0], "end_mm": [0, 4000], "height_mm": 2700, "thickness_mm": 200},
            "stair": {"start_mm": [0, 0], "width_mm": 1000, "height_mm": 3000},
            "roof": {"shape": "gable", "corner_mm": [0, 0], "size_mm": [10000, 6000], "base_mm": 2700, "pitch_deg": 35, "thickness_mm": 200}}
    return room({"op": op, "name": "X", "container": "$g", **base[op], **f}, turn=8)


WING = {"side": "+y", "offset_mm": 0, "width_mm": 4000, "length_mm": 3000}


@pytest.mark.parametrize("op,fields", [
    ("wall", {"through_mm": [2000, 2000]}), ("stair", {"landings": [{"after": {"param": "turn"}, "turn": "left"}]}),
    ("stair", {"landings": [{"after": 9, "turn": "half_left", "gap_mm": 200, "length_mm": 1200}]}), ("roof", {"wings": [WING]})])
def test_new_shapes_are_accepted(op, fields):
    assert check(shape_job(op, **fields)) == []


@pytest.mark.parametrize("op,fields,says", [
    ("wall", {"through_mm": [0, 2000]}, "straight line"),
    ("wall", {"through_mm": [2000, 2000], "end_mm": {"param": "turn"}}, "end_mm"),
    ("stair", {"landings": [{"after": 16, "turn": "left"}]}, "at least 2 risers"),
    ("stair", {"landings": [{"after": 8, "turn": "left", "length_mm": 1500}]}, "square"),
    ("stair", {"landings": [{"after": 8, "turn": "none", "gap_mm": 100}]}, "half turn"),
    ("stair", {"height_mm": 9000, "risers": 1}, "risers"),
    ("roof", {"wings": [{**WING, "side": "+x"}]}, "eaves"),
    ("roof", {"wings": [{**WING, "width_mm": 7000}]}, "wider"),
    ("roof", {"shape": "shed", "wings": [WING]}, "gable and hip"),
    ("roof", {"pitch_deg": 88}, "pitch")])
def test_shapes_that_cannot_be_built(op, fields, says):
    p = only(check(shape_job(op, **fields)))
    assert says in p and "eatures" in p


def test_wrong_wing_field_is_named():
    assert "width_mm" in only(check(shape_job("roof", wings=[{k: v for k, v in WING.items() if k != "width_mm"}])))


# ---- railings

STAIR = {"op": "stair", "name": "S", "container": "$g", "start_mm": [0, 0], "width_mm": 1000, "height_mm": 3000, "as": "s"}


@pytest.mark.parametrize("fields", [
    {"on": "$s", "side": "left"}, {"on": "$s", "side": "right", "height_mm": 900, "gap_mm": 90},
    {"container": "$g", "path_mm": [[0, 0], [3000, 0], [3000, 2000], [0, 2000]], "closed": True, "base_mm": 0}])
def test_railings_are_accepted(fields):
    assert check(room(STAIR, {"op": "railing", "name": "R", **fields})) == []


@pytest.mark.parametrize("fields,says", [
    ({}, "either `on`"), ({"on": "$s", "side": "left", "container": "$g", "path_mm": [[0, 0], [3000, 0]]}, "either `on`"),
    ({"on": "$s"}, "side"), ({"on": "$g", "side": "left"}, "stair or ramp feature"),
    ({"on": "$s", "side": "left", "base_mm": 10}, "base_mm"),
    ({"path_mm": [[0, 0], [3000, 0]]}, "container"), ({"container": "$g", "path_mm": [[0, 0], [3000, 0]], "side": "left"}, "side"),
    ({"container": "$g", "path_mm": [[0, 0], [40, 0]]}, "too short"), ({"on": "$s", "side": "left", "height_mm": 100}, "at least 300")])
def test_railings_that_cannot_be_built(fields, says):
    p = only(check(room(STAIR, {"op": "railing", "name": "R", **fields})))
    assert says in p and "features[" in p


# ---- columns and beams

COLUMN = {"op": "column", "name": "C", "container": "$g", "at_mm": [1000, 1000], "height_mm": 2700, "profile": "HEA200"}
BEAM = {"op": "beam", "name": "B", "container": "$g", "start_mm": [0, 1000], "end_mm": [5000, 1000], "top_mm": 3000, "profile": "IPE300"}


@pytest.mark.parametrize("feature", [
    COLUMN, {**COLUMN, "rotation_z_deg": 90, "base_mm": 50, "material": "S355", "as": "c"}, BEAM, {**BEAM, "material": "S355", "as": "b"},
    {**BEAM, "end_top_mm": 4500}, {**BEAM, "end_top_mm": 4500, "kind": "rafter", "cut": "square"}, {**BEAM, "kind": "brace", "end_top_mm": {"param": "w"}},
    {**COLUMN, "profile": {"shape": "rectangle", "width_mm": {"param": "w"}, "depth_mm": 400}}, {**BEAM, "profile": {"shape": "pipe", "diameter_mm": 168.3, "wall_mm": 7.1}}])
def test_columns_and_beams_are_accepted(feature):
    assert check(room(feature, w=300)) == []


@pytest.mark.parametrize("feature,says", [
    ({**COLUMN, "profile": "HEA210"}, "HEA200, HEA220"), ({**COLUMN, "height_mm": 0}, "height"), ({**BEAM, "end_mm": [0, 1000]}, "same place"),
    ({**BEAM, "profile": {"shape": "box", "width_mm": 100, "depth_mm": 100, "wall_mm": 50}}, "no hollow"),
    ({**BEAM, "profile": {"shape": "rectangle", "width_mm": 100}}, "depth_mm"),
    ({**BEAM, "end_mm": [0, 1000], "end_top_mm": 6000}, "use a column"), ({**BEAM, "end_mm": [300, 1000], "end_top_mm": 6000, "cut": "plumb"}, "too steep"),
    ({**BEAM, "kind": "purlin"}, "rafter"),
    ({k: v for k, v in BEAM.items() if k != "top_mm"}, "top_mm")])
def test_columns_and_beams_that_cannot_be_built(feature, says):
    assert says in only(check(room(feature)))


# ---- pipes

FREE = {"at_mm": [0, 0, 1000], "facing": "-x"}
MAIN = {"op": "pipe", "name": "P-1", "container": "$g", "size": "DN100", "from": FREE, "to": {"at_mm": [4000, 0, 1000], "facing": "+x"}, "as": "p1"}


def run(**fields):
    return {**{k: v for k, v in MAIN.items() if k != "as"}, "name": "P-2", **fields}


@pytest.mark.parametrize("fields", [
    {},
    {"via": [{"x_mm": 1000}, {"z_mm": {"sum": [2000, 400]}}, {"at_mm": [3000, 0, 2400]}, {"z_mm": 1000}]},
    {"size": "DN50", "from": {"on": "$p1", "near_mm": [2000, 0, 1000], "facing": "+z"}, "to": {"at_mm": [2000, 0, 3000], "facing": "+z"}},
    {"valves": [{"name": "V-1", "kind": "gate", "near_mm": [1000, 0, 1000]}, {"name": "V-2", "kind": "check", "near_mm": [3000, 0, 1000], "height_mm": 300}]},
    {"hole_margin_mm": 25},
    {"supports": {}},
    {"supports": {"spacing_mm": 2500, "from": "wall"}},
    {"via": [{"x_mm": 1000}, {"y_mm": 200, "diagonal": True}, {"x_mm": 3000}, {"y_mm": 0, "diagonal": True}]},
    {"wall_mm": 6.3, "material": "S235", "from": {**FREE, "flange": "PN16", "out_mm": 500}},
])
def test_pipes_that_can_be_built(fields):
    assert check(room(MAIN, run(**fields))) == []


@pytest.mark.parametrize("fields,says", [
    ({"size": "DN90"}, "unknown pipe size 'DN90'"),
    ({"wall_mm": 80}, "doesn't fit DN100"),
    ({"from": {"at_mm": [0, 0, 1000]}}, "from: an open end needs at_mm and facing"),
    ({"from": {"on": "$p1", "facing": "+z"}}, "from: a branch from another pipe needs near_mm"),
    ({"from": {"on": "$p1", "near_mm": [2000, 0, 1000], "facing": "+z", "flange": "PN16"}}, "from: a branch is welded into a tee"),
    ({"from": {"on": "$p1", "at_mm": [2000, 0, 1000], "facing": "+z"}}, "from: at_mm is for an open end"),
    ({"from": {**FREE, "reducer": "concentric"}}, "from: a reducer goes on a nozzle"),
    ({"from": {"on": "$p1", "near_mm": [2000, 0, 1000], "facing": "+z", "reducer": "concentric"}}, "from: a tee already"),
    ({"from": {"on": "$w1", "facing": "+x", "reducer": "excentric"}}, "eccentric_flat_top"),
    ({"from": {"on": "$g"}}, "from: `on` must be"),
    ({"size": "DN150", "from": {"on": "$p1", "near_mm": [2000, 0, 1000], "facing": "+z"}}, "larger than the pipe it leaves"),
    ({"via": [{"x_mm": 2000}, {"y_mm": 100}, {"x_mm": 3000}]}, "the leg from [2000, 0, 1000]"),
    ({"via": [{"x_mm": 2000, "y_mm": 100}]}, "via/0"),
    ({"via": [{"at_mm": [2000, 0, 1000], "diagonal": True}]}, "via/0"),
    ({"via": [{"diagonal": True}]}, "via/0"),
    ({"supports": {"spacing_mm": 20}}, "spacing_mm must be 300 to 12000"),
    ({"supports": {"from": "ceiling"}}, "supports/from"),
    ({"via": [{"x_mm": 1000}, {"x_mm": 2000, "diagonal": True}]}, "already runs along X"),
    ({"valves": [{"name": "V-1", "kind": "gate", "near_mm": [50, 0, 1000]}]}, "V-1: a DN100 gate valve"),
    ({"valves": [{"name": "V-1", "kind": "gate", "near_mm": [2000, 0, 1000], "stem": "+x"}]}, "square"),
    ({"valves": [{"name": "V-1", "kind": "gate", "near_mm": [1000, 0, 1000]}, {"name": "V-1", "kind": "ball", "near_mm": [3000, 0, 1000]}]}, "V-1 twice"),
    ({"valves": [{"name": "V-1", "kind": "butterfly", "near_mm": [2000, 0, 1000]}]}, "'gate'"),
    ({"size": "DN125", "valves": [{"name": "V-1", "kind": "ball", "near_mm": [2000, 0, 1000], "flange": "CLASS150"}]}, "length_mm"),
    ({"hole_margin_mm": -5}, "hole_margin_mm must be 0 to 300"),
    ({"hole_margin_mm": 2500}, "hole_margin_mm must be 0 to 300"),
])
def test_a_pipe_that_cannot_be_built_says_why(fields, says):
    problems = check(room(MAIN, run(**fields)))
    assert any(says in p for p in problems), problems


def test_a_pipe_is_not_moved_or_removed():
    p = check(room(MAIN, {"op": "place", "element": "$p1", "location_mm": [0, 0, 0]}))
    assert len(p) == 1 and "follows its ends" in p[0]


def test_what_people_call_a_pipe_s_fields():
    p = " ".join(check(room({**{k: v for k, v in MAIN.items() if k not in ("size", "as")}, "dn": "DN100", "route": [{"x_mm": 1000}]})))
    assert "did you mean 'size'" in p and "did you mean 'via'" in p


@pytest.mark.parametrize("item,says", [
    ({"around": "$w1", "sides": ["+x"], "distance_mm": 800}, None),
    ({"around": "$w1", "sides": ["+x", "-y"], "distance_mm": 800, "height_mm": 2100, "ignore": "IfcDoor"}, None),
    ({"around": "$w1", "sides": [], "distance_mm": 800}, "sides"), ({"around": "$w1", "sides": ["+z"], "distance_mm": 800}, "+z"),
    ({"around": "$nope", "sides": ["+x"], "distance_mm": 800}, "$nope"), ({"around": "$w1", "sides": ["+x"], "distance_mm": 0}, "0")])
def test_room_to_work_around_something(item, says):
    job = room()
    job["validation"]["clearance"] = [item]
    problems = check(job)
    assert problems == [] if says is None else says in only(problems)
