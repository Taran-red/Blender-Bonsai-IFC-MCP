import copy
import json

import pytest

from blender_mcp.schema import check
from blender_mcp.state import ROOT

EXAMPLES = sorted((ROOT / "jobs" / "examples").glob("*.json"))


def minimal():
    return {
        "schema_version": 1, "job_id": "t-wall-r1", "document_type": "ifc_new", "units": "mm",
        "parameters": {"h": 3000}, "dependencies": {},
        "features": [
            {"op": "new_project", "name": "T", "storeys": [{"name": "G", "elevation_mm": 0, "as": "g"}]},
            {"op": "api", "call": "root.create_entity", "args": {"ifc_class": "IfcWall", "name": "W"}, "as": "w"},
            {"op": "api", "call": "geometry.add_wall_representation", "args": {"context": "$body", "height": {"mm": {"param": "h"}}}, "as": "rep"},
            {"op": "api", "call": "geometry.assign_representation", "args": {"product": "$w", "representation": "$rep"}},
            {"op": "api", "call": "spatial.assign_container", "args": {"relating_structure": "$g", "products": ["$w"]}},
        ],
        "outputs": {"model": "t.ifc"},
        "validation": {"expect_counts": {"IfcWall": 1}},
    }


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_examples_are_valid(path):
    assert check(json.loads(path.read_text(encoding="utf-8"))) == []


def test_minimal_is_valid():
    assert check(minimal()) == []


def test_schema_errors_are_reported_with_location():
    job = minimal()
    job["units"] = "m"
    job["job_id"] = "Bad ID"
    problems = check(job)
    assert any("units" in p for p in problems) and any("job_id" in p for p in problems)


def test_alias_used_before_definition():
    job = minimal()
    job["features"][1], job["features"][3] = job["features"][3], job["features"][1]
    assert any("$w is used before it is defined" in p for p in check(job))


def test_alias_defined_twice():
    job = minimal()
    job["features"].append(copy.deepcopy(job["features"][1]))
    assert any("already defined" in p for p in check(job))


def test_undeclared_parameter():
    job = minimal()
    job["parameters"] = {}
    assert any("parameter 'h' is not declared" in p for p in check(job))


def test_document_type_must_match_first_feature():
    job = minimal()
    job["document_type"] = "ifc_edit"
    assert any("must start with an open_model" in p for p in check(job))


def test_dependency_kind_and_existence():
    job = minimal()
    job["document_type"] = "ifc_edit"
    job["features"][0] = {"op": "open_model", "dependency": "base"}
    job["features"][4]["args"]["relating_structure"] = {"query": "IfcBuildingStorey"}
    job["features"].append({"op": "insert_step", "dependency": "base", "ifc_class": "IfcBuildingElementProxy",
                            "name": "P", "container": {"query": "IfcBuildingStorey"}})
    problems = check(job)
    assert any("dependency 'base' is not declared" in p for p in problems)
    job["dependencies"] = {"base": {"kind": "ifc", "path": "C:/x.ifc"}}
    assert any("must be kind 'step'" in p for p in check(job))


def test_remove_needs_matching_allow_removed():
    job = minimal()
    job["document_type"] = "ifc_edit"
    job["dependencies"] = {"base": {"kind": "ifc", "path": "C:/x.ifc"}}
    job["features"] = [{"op": "open_model", "dependency": "base"}, {"op": "remove", "element": {"guid": "0" * 22}}]
    assert any("allow_removed is 0 but the job has 1" in p for p in check(job))
    job["validation"]["allow_removed"] = 1
    assert check(job) == []


def test_validation_alias_must_exist():
    job = minimal()
    job["validation"]["expect_props"] = [{"element": "$nope", "pset": "P", "prop": "x", "value": 1}]
    assert any("$nope is not defined" in p for p in check(job))


def test_dependency_needs_path_or_job():
    job = minimal()
    job["dependencies"] = {"x": {"kind": "ifc"}}
    assert check(job)


SAMPLES = sorted((ROOT / "jobs" / "samples").glob("*.json"))


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_sample_jobs_are_valid(path):
    assert check(json.loads(path.read_text(encoding="utf-8"))) == []


def placed(**extra):
    job = minimal()
    job["parameters"].update(x=1200, label="A")
    job["features"].append({"op": "place", "element": "$w", "location_mm": [{"param": "x"}, {"sum": [{"param": "x"}, -50]}, 0], **extra})
    return job


def test_positions_take_params_and_sums():
    assert check(placed()) == []
    assert check(placed(rotation_deg=[0, {"param": "x"}, 90])) == []


def test_rotation_forms_are_exclusive():
    assert any("not both" in p for p in check(placed(rotation_deg=[0, 0, 90], rotation_z_deg=90)))


def test_position_params_must_be_numbers():
    job = placed()
    job["features"][-1]["location_mm"][2] = {"param": "label"}
    assert any("'label' is used as a position" in p for p in check(job))
    job = placed()
    job["features"][-1]["location_mm"][2] = {"param": "nope"}
    assert any("'nope' is not declared" in p for p in check(job))


def test_storey_elevation_takes_a_param():
    job = minimal()
    job["features"][0]["storeys"][0]["elevation_mm"] = {"param": "h"}
    assert check(job) == []


def walls_job():
    job = minimal()
    job["parameters"] = {"w": 6000, "t": 250, "name": "x"}
    job["features"] = job["features"][:1] + [
        {"op": "wall", "name": "A", "container": "$g", "start_mm": [0, 0], "end_mm": [{"param": "w"}, 0],
         "height_mm": 3000, "thickness_mm": {"param": "t"}, "align": "left", "as": "a"},
        {"op": "slab", "name": "F", "container": "$g", "outline_mm": [[0, 0], [{"sum": [{"param": "w"}, {"neg": {"param": "t"}}]}, 0], [0, 4000]], "depth_mm": 200},
        {"op": "opening", "name": "D", "host": "$a", "offset_mm": 1000, "width_mm": 900, "height_mm": 2100,
         "fill": {"ifc_class": "IfcDoor"}, "as": "door"},
    ]
    return job


def test_element_ops_are_valid():
    assert check(walls_job()) == []


def test_feature_errors_name_the_field_not_the_whole_feature():
    job = walls_job()
    job["features"][1]["thickness_mm"] = "thick"
    job["features"][2]["op"] = "slabb"
    job["features"][3]["fill"]["ifc_class"] = "IfcCurtainWall"
    problems = check(job)
    assert any(p.startswith("schema: features/1/thickness_mm:") for p in problems)
    assert "schema: features/2: unknown op 'slabb', did you mean 'slab'?" in problems
    assert any(p.startswith("schema: features/3/fill/ifc_class:") for p in problems)


def test_element_sizes_need_numeric_params():
    job = walls_job()
    job["features"][1]["height_mm"] = {"param": "name"}
    assert any("'name' is used as a position" in p for p in check(job))


def test_drawings_output_errors_name_the_field():
    job = json.loads((ROOT / "jobs" / "samples" / "office-drawings-r1.json").read_text(encoding="utf-8"))
    assert check(job) == []
    job["outputs"]["drawings"] = {"views": ["plans", "roofs"]}
    problems = check(job)
    assert len(problems) == 1 and "'roofs' is not one of" in problems[0]
    job["outputs"]["drawings"] = True
    assert check(job) == []


def moving(*features, by=(1000, 0)):
    job = json.loads((ROOT / "jobs" / "samples" / "office-wider-r1.json").read_text(encoding="utf-8"))
    job["features"][1]["by_mm"] = list(by)
    job["features"][1:1] = features
    return job


def test_a_wall_move_is_valid():
    assert check(moving()) == []


def test_a_wall_move_comes_before_other_changes():
    slab = {"op": "column", "name": "C", "container": {"query": "IfcBuildingStorey, Name=\"Level 1\""}, "at_mm": [2000, 2000], "height_mm": 3000, "profile": {"shape": "rectangle", "width_mm": 300, "depth_mm": 300}}
    assert any("move_wall comes right after open_model, before column" in p for p in check(moving(slab))), check(moving(slab))


def with_part(part, **more):
    job = moving()
    next(f for f in job["features"] if f["op"] == "move_wall").update(part=part, **more)
    return job


def test_part_of_a_wall_can_move_and_take_things_along():
    assert check(with_part({"from_mm": 1000, "to_mm": {"sum": [1000, 2000]}}, take=[{"guid": "0" * 22}])) == []
    assert check(with_part({"room": {"guid": "0" * 22}})) == []


def test_a_part_is_a_stretch_or_a_room_of_one_wall():
    assert check(with_part({"from_mm": 1000})) and check(with_part({"from_mm": 1, "to_mm": 9, "room": {"guid": "0" * 22}}))
    assert any("from_mm and to_mm are the same" in p for p in check(with_part({"from_mm": 1000, "to_mm": 1000})))
    assert any("one wall" in p for p in check(with_part({"from_mm": 1000, "to_mm": 3000}, walls=[{"guid": "0" * 22}, {"guid": "1" * 22}])))


def test_moving_a_part_is_the_last_move():
    job = with_part({"from_mm": 1000, "to_mm": 3000})
    job["features"].append({"op": "move_wall", "walls": [{"guid": "1" * 22}], "by_mm": [500, 0]})
    assert any("last move_wall" in p for p in check(job)), check(job)


def to_size(size, **more):
    job = moving()
    f = next(f for f in job["features"] if f["op"] == "move_wall")
    del f["by_mm"]
    f.update(size=size, **more)
    return job


def test_a_wall_moves_by_a_distance_or_to_a_size():
    room, wall = {"guid": "0" * 22}, {"query": "IfcWall, Name=\"W\""}
    assert check(to_size({"clear_mm": 4500, "room": room})) == [] and check(to_size({"clear_mm": {"sum": [4000, 500]}, "wall": wall})) == []
    assert check(to_size({"clear_mm": 4500})) and check(to_size({"clear_mm": 4500, "room": room, "wall": wall}))
    both, none = to_size({"clear_mm": 4500, "room": room}, by_mm=[500, 0]), moving()
    del next(f for f in none["features"] if f["op"] == "move_wall")["by_mm"]
    assert any("by_mm or size" in p for p in check(both)) and any("by_mm or size" in p for p in check(none))


def test_a_wall_move_needs_a_finished_building_and_a_distance():
    assert any("by_mm is zero" in p for p in check(moving(by=(0, 0))))
    job = minimal()
    job["features"].append({"op": "move_wall", "walls": ["$w"], "by_mm": [500, 0]})
    assert any("move_wall changes a finished building" in p for p in check(job))


def test_a_bay_can_get_a_roof():
    roof = {"pitch_deg": 15, "thickness_mm": 150, "overhang_mm": 200}
    f = lambda job: next(f for f in job["features"] if f["op"] == "move_wall")  # noqa: E731
    job = moving()
    f(job).update(part={"from_mm": 1000, "to_mm": 3000}, roof=roof)
    assert check(job) == []
    f(job)["roof"] = {**roof, "pitch_deg": 75}
    assert any("roof.pitch_deg is 0 to 60" in p for p in check(job)), check(job)
    whole = moving()
    f(whole)["roof"] = roof
    assert any("roof is for a bay" in p for p in check(whole)), check(whole)


def test_a_bay_under_a_pitched_roof_can_get_a_gable():
    f = lambda job: next(f for f in job["features"] if f["op"] == "move_wall")  # noqa: E731
    job = moving()
    f(job).update(part={"from_mm": 1000, "to_mm": 3000}, roof={"shape": "gable"})
    assert check(job) == []
    f(job)["roof"]["pitch_deg"] = 30
    assert any("takes its pitch, thickness and overhang from the roof" in p for p in check(job)), check(job)
    f(job)["roof"] = {"shape": "hip"}
    assert check(job)
    f(job)["roof"] = {"overhang_mm": 100}
    assert check(job)


def another(**more):
    job = moving()
    job["features"] = [f for f in job["features"] if f["op"] != "move_wall"] + [{"op": "add_storey", "name": "Second", **more}]
    return job


def test_a_finished_building_can_get_another_storey():
    assert check(another()) == [] and check(another(like={"guid": "0" * 22}, **{"as": "second"})) == []
    twice, late, mixed, fresh = another(), another(), another(), minimal()
    twice["features"].append({"op": "add_storey", "name": "Third"})
    late["features"].insert(-1, {"op": "slab", "name": "s", "container": {"guid": "0" * 22}, "outline_mm": [[0, 0], [1, 0], [1, 1]], "depth_mm": 100})
    mixed["features"].append({"op": "move_wall", "walls": [{"guid": "1" * 22}], "by_mm": [500, 0]})
    fresh["features"].append({"op": "add_storey", "name": "Second"})
    for job, words in ((twice, "one storey per job"), (late, "right after open_model"), (mixed, "job of its own"), (fresh, "finished building")):
        assert any(words in p for p in check(job)), check(job)


def opened(**more):
    job = moving()
    job["features"] = [f for f in job["features"] if f["op"] != "move_wall"] + [{"op": "remove_wall", "walls": [{"guid": "1" * 22}], **more}]
    return job


def test_a_wall_can_be_taken_out_of_a_finished_building():
    assert check(opened()) == [] and check(opened(keep={"guid": "0" * 22}, name="Living and dining")) == []
    twice, late, mixed, fresh = opened(), opened(), opened(), minimal()
    twice["features"].append({"op": "remove_wall", "walls": [{"guid": "2" * 22}]})
    late["features"].insert(-1, {"op": "slab", "name": "s", "container": {"guid": "0" * 22}, "outline_mm": [[0, 0], [1, 0], [1, 1]], "depth_mm": 100})
    mixed["features"].append({"op": "move_wall", "walls": [{"guid": "1" * 22}], "by_mm": [500, 0]})
    fresh["features"].append({"op": "remove_wall", "walls": [{"guid": "1" * 22}]})
    for job, words in ((twice, "under `walls`"), (late, "right after open_model"), (mixed, "job of its own"), (fresh, "finished building")):
        assert any(words in p for p in check(job)), check(job)


def split(**more):
    job = opened()
    job["features"][-1] = {"op": "split_room", "name": "Study wall", "room": {"guid": "0" * 22}, "from": {"guid": "1" * 22}, "new_room": "Study", **more}
    return job


def test_a_wall_can_be_put_into_a_finished_building_and_get_a_door():
    door = {"op": "opening", "name": "Study door", "host": "$study", "offset_mm": 500, "width_mm": 900, "height_mm": 2100, "fill": {"ifc_class": "IfcDoor"}}
    good = split(size_mm=3000, **{"as": "study"})
    good["features"].append(door)
    assert check(good) == [] and check(split()) == [] and check(split(thickness_mm=100)) == []
    twice, late, mixed, fresh = split(), split(), split(), minimal()
    twice["features"].append(dict(split()["features"][-1]))
    late["features"].insert(-1, {"op": "slab", "name": "s", "container": {"guid": "0" * 22}, "outline_mm": [[0, 0], [1, 0], [1, 1]], "depth_mm": 100})
    mixed["features"].append({"op": "remove_wall", "walls": [{"guid": "1" * 22}]})
    fresh["features"].append(split()["features"][-1])
    for job, words in ((twice, "one split_room per job"), (late, "right after open_model"), (mixed, "job of its own"), (fresh, "finished building"),
                       (split(thickness_mm=100, like={"guid": "2" * 22}), "like or thickness_mm")):
        assert any(words in p for p in check(job)), check(job)


def changed(*steps):
    job = opened()
    job["features"][-1:] = [{"op": "change_opening", "element": {"guid": f"{i}" * 22}, **s} for i, s in enumerate(steps)]
    return job


def test_doors_and_windows_of_a_finished_building_can_be_changed():
    assert check(changed({"by_mm": [500, 0]}, {"width_mm": 1000, "keep": "west"}, {"sill_mm": 300, "height_mm": 1800})) == []
    twice, mixed, fresh = changed({"by_mm": [500, 0]}, {"width_mm": 900}), changed({"by_mm": [500, 0]}), minimal()
    twice["features"][-1]["element"] = twice["features"][-2]["element"]
    mixed["features"].append({"op": "remove_wall", "walls": [{"guid": "1" * 22}]})
    fresh["features"].append(changed({"width_mm": 900})["features"][-1])
    late = changed({"width_mm": 900})
    late["features"].insert(-1, {"op": "slab", "name": "s", "container": {"guid": "0" * 22}, "outline_mm": [[0, 0], [1, 0], [1, 1]], "depth_mm": 100})
    for job, words in ((twice, "in one step"), (mixed, "job of its own"), (fresh, "finished building"), (late, "right after open_model"),
                       (changed({}), "by_mm, sill_mm, width_mm or height_mm"), (changed({"by_mm": [1, 0], "keep": "west"}), "keep")):
        assert any(words in p for p in check(job)), check(job)


def ramped(**more):
    job = walls_job()
    job["features"].append({"op": "ramp", "name": "R", "container": "$g", "start_mm": [0, 0], "width_mm": 1200, "height_mm": 600, "as": "ramp", **more})
    job["features"][-1] = {k: v for k, v in job["features"][-1].items() if v is not None}
    return job


def test_a_ramp_is_valid_and_what_is_wrong_with_one_is_said():
    assert check(ramped()) == []
    assert check(ramped(start_mm=None, end_mm=[0, 0], slope_1_in=15, thickness_mm=150, top_landing_mm=1525, landings=[{"turn": "left", "up_mm": 300}])) == []
    assert check(ramped(landings=[])) == []
    railed = ramped()
    railed["features"] += [{"op": "railing", "name": s, "on": "$ramp", "side": s} for s in ("left", "right")]
    assert check(railed) == []
    for more, words in ((dict(end_mm=[0, 0]), "start_mm or end_mm"), (dict(start_mm=None), "start_mm or end_mm"), (dict(start_mm=None, end_mm=[0, 0], align="left"), "align"),
                        (dict(slope_1_in=2), "1 in 2"), (dict(slope=12), "slope_1_in"), (dict(landings=[{"turn": "none", "gap_mm": 100}]), "half turn"),
                        (dict(landings=[{"turn": "left", "length_mm": 900}]), "1200")):
        assert any(words in p for p in check(ramped(**more))), (more, check(ramped(**more)))
    narrow = ramped(landings=[{"turn": "left", "length_mm": 1260}])
    narrow["features"].append({"op": "railing", "name": "r", "on": "$ramp", "side": "left"})
    assert any("1350" in p for p in check(narrow))
    beside_the_door = {"op": "railing", "name": "r", "on": "$ramp", "side": "left", "leave_top_landing_open": True}
    for ramp, ok in ((ramped(top_landing_mm=1525), True), (ramped(), False)):
        ramp["features"].append(beside_the_door)
        assert (check(ramp) == []) is ok, check(ramp)
    assert any("top_landing_mm" in p for p in check(ramp))


def test_dormers_and_roof_windows():
    job = json.loads((ROOT / "jobs" / "examples" / "demo-cottage-r1.json").read_text(encoding="utf-8"))
    host = next(f["as"] for f in job["features"] if f["op"] == "roof" and "as" in f)
    dormer = {"op": "dormer", "name": "Dormer 1", "host": f"${host}", "at_mm": [3000, 1000], "width_mm": 1800, "window_width_mm": 1100, "window_height_mm": 1000, "as": "d1"}
    window = {"op": "roof_window", "name": "Roof window 1", "host": f"${host}", "at_mm": [6000, 2000], "width_mm": 780, "height_mm": 1180}
    job["features"] += [dormer, window]
    assert check(job) == []
    dormer["pitch_deg"] = 75
    assert any("pitch_deg is 0 to 60" in p for p in check(job)), check(job)
    dormer.update(pitch_deg=30, window_width_mm=1700)
    assert any("too wide" in p for p in check(job)), check(job)
    dormer.update(pitch_deg=0, window_width_mm=1100)
    assert any("shed" in p for p in check(job)), check(job)
    dormer["shape"] = "shed"
    assert check(job) == []
    window["height_mm"] = 0
    assert any("more than 0" in p for p in check(job)), check(job)
