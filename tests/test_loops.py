"""Loops in jobs (repeat, grid): the safe expression parser, expansion before validation, and error messages."""
import copy
import json
import re

import pytest

from blender_mcp import loops, schema
from blender_mcp.loops import ExprError, evaluate, interpolate
from blender_mcp.state import ROOT
from test_schema import minimal


# ---------------------------------------------------------------- expressions

@pytest.mark.parametrize("text,env,value", [
    ("i*6000", {"i": 3}, 18000),
    ("1 + 2 * 3", {}, 7),
    ("(1 + 2) * 3", {}, 9),
    ("-i + 10", {"i": 4}, 6),
    ("- -2", {}, 2),
    ("7 // 2", {}, 3),
    ("7 % 3", {}, 1),
    ("7 / 2", {}, 3.5),
    ("1500 / 2", {}, 750),          # whole results come back as int
    ("i * 0.5", {"i": 3}, 1.5),
    ("min(3, i, 9)", {"i": 5}, 3),
    ("max(i, j)", {"i": 1, "j": 2}, 2),
    ("abs(-4)", {}, 4),
    ("round(2.5)", {}, 3),
    ("floor(2.7) + ceil(2.1)", {}, 5),
    ("pick(i, 0, 6000, 13500)", {"i": 2}, 13500),
    ("letter(0)", {}, "A"),
    ("letter(25)", {}, "Z"),
    ("letter(26)", {}, "AA"),
    ("bay_x * (i + 1)", {"bay_x": 6000, "i": 1}, 12000),
])
def test_expressions(text, env, value):
    got = evaluate(text, env)
    assert got == value and type(got) is type(value)


@pytest.mark.parametrize("text,match", [
    ("__import__('os').system('x')", "unexpected"),   # never eval: quotes, attributes and dunders don't parse
    ("i.real", "unexpected"),
    ("open(1)", "unknown function open"),
    ("k * 2", "unknown name 'k'"),
    ("I * 2", "lowercase"),
    ("1 / 0", "division by zero"),
    ("5 % 0", "division by zero"),
    ("2 ** 3", "expected a number"),
    ("(1 + 2", "expected ')'"),
    ("1 2", "unexpected 2"),
    ("", "empty"),
    ("min()", "expected a number"),
    ("abs(1, 2)", "takes 1 argument"),
    ("pick(5, 1, 2)", "outside 0..1"),
    ("letter(1.5)", "whole number"),
    ("letter(0) + 1", "needs a number"),
    ("1" + "+1" * 150, "longer than"),
    ("(" * 40 + "1" + ")" * 40, "nested too deeply"),
    ("1000000 * 1000000 * 10", "larger than"),
])
def test_bad_expressions(text, match):
    with pytest.raises(ExprError, match=re.escape(match)):
        evaluate(text, {"i": 1})


@pytest.mark.parametrize("text,b", [
    ("floor(b*10)", 1e308), ("b/3", 10 ** 400), ("b*1.5", 10 ** 400), ("round(b)", float("inf")), ("b*10", 1e308)])
def test_huge_parameters_are_a_problem_not_a_crash(text, b):
    with pytest.raises(ExprError):
        evaluate(text, {"b": b})


def test_huge_grid_spacing_is_refused():
    job = loop_job({"op": "grid", "x": {"count": 2, "spacing_mm": {"param": "bay"}}, "features": column()},
                   parameters={"h": 3000, "bay": 1e308})
    assert "must be a number up to" in schema.check(job)[0]


def test_interpolation():
    env = {"i": 2, "j": 0}
    assert interpolate("C-{letter(j)}{i+1}", env) == "C-A3"
    assert interpolate("$col_{i}_{j}", env) == "$col_2_0"
    assert interpolate("Name=/A{{2}}/ {i}", env) == "Name=/A{2}/ 2"
    assert interpolate("no braces", env) == "no braces"
    with pytest.raises(ExprError, match="without a closing"):
        interpolate("C{i", env)
    with pytest.raises(ExprError, match="without an opening"):
        interpolate("C}i", env)


# ---------------------------------------------------------------- jobs

def wall(**over):
    f = {"op": "wall", "name": "W{i}", "container": "$g", "start_mm": [{"expr": "i*6000"}, 0],
         "end_mm": [{"expr": "i*6000 + 5000"}, 0], "height_mm": {"param": "h"}, "thickness_mm": 200, "as": "w_{i}"}
    f.update(over)
    return f


def loop_job(*features, validation=None, parameters=None):
    job = minimal()
    job["parameters"] = parameters or {"h": 3000}
    job["features"] = job["features"][:1] + list(features)
    job["validation"] = validation or {}
    return job


def expanded(job):
    out, problems = schema.prepare(job)
    assert problems == [], problems
    return out["features"]


def grid_wall():
    return wall(name="W{i}-{j}", start_mm=[{"expr": "i*6000"}, {"expr": "j*4000"}],
                end_mm=[{"expr": "i*6000 + 5000"}, {"expr": "j*4000"}], **{"as": "w_{i}_{j}"})


def test_repeat_expands_into_ordinary_features_in_order():
    job = loop_job({"op": "repeat", "for": {"i": [0, 5], "j": [0, 3]}, "features": [grid_wall()]})
    feats = expanded(job)
    assert len(feats) == 1 + 15
    assert [f["as"] for f in feats[1:4]] == ["w_0_0", "w_0_1", "w_0_2"]   # the first variable is the outer loop
    last = feats[-1]
    assert last == {"op": "wall", "name": "W4-2", "container": "$g", "start_mm": [24000, 8000],
                    "end_mm": [29000, 8000], "height_mm": {"param": "h"}, "thickness_mm": 200, "as": "w_4_2"}
    assert not any(loops._find_expr(f, "") for f in feats)
    assert job["features"][1]["op"] == "repeat"  # the job as written is left alone


def test_check_job_reports_the_expansion():
    job = loop_job({"op": "repeat", "for": {"i": [0, 5], "j": [0, 3]}, "features": [grid_wall()]})
    out = schema.report(job)
    assert out == {"problems": [], "features_after_expansion": 16}
    assert len(schema.report(job, show_expanded=True)["expanded_features"]) == 16
    assert "features_after_expansion" not in schema.report(minimal())


def test_loop_aliases_can_be_used_later_and_in_validation():
    job = loop_job(
        {"op": "repeat", "for": {"i": [0, 2]}, "features": [wall(name="W{i}", start_mm=[{"expr": "i*6000"}, 0],
                                                                  end_mm=[{"expr": "i*6000+5000"}, 0], **{"as": "w_{i}"})]},
        {"op": "pset", "element": "$w_1", "name": "Pset_WallCommon", "properties": {"IsExternal": True}},
        validation={"expect_bbox_mm": [{"element": "$w_1", "size": [5000, 200, 3000]}]})
    assert schema.check(job) == []
    job["features"][2]["element"] = "$w_2"   # i runs 0..1: there is no w_2
    assert any("$w_2 is used before it is defined" in p for p in schema.check(job))


def test_ranges_steps_lists_and_bounds_from_params_and_exprs():
    job = loop_job({"op": "repeat", "for": {"i": [10, 0, -5]}, "features": [wall(name="A{i}", **{"as": "a_{i}"})]},
                   {"op": "repeat", "for": {"k": {"in": ["North", "South"]}},
                    "features": [wall(name="{k} wall", start_mm=[0, 0], end_mm=[5000, 0], **{"as": "b_{k}"})]},
                   parameters={"h": 3000, "n": 3})
    # "b_North" isn't a valid alias (uppercase): caught when the expanded job is checked, and located
    assert any("as" in p and "repeat, k='North'" in p for p in schema.check(job))
    job["features"][2]["features"][0]["as"] = "b_{1 if 0 else 0}"  # not arithmetic: a parse error, located
    assert any("features/2 (repeat, k='North') → features/0" in p for p in schema.check(job))
    job["features"][2]["features"][0].pop("as")
    job["features"].append({"op": "repeat", "for": {"i": [0, {"param": "n"}], "j": [0, {"expr": "i + 1"}]},
                            "features": [wall(**{"as": "t_{i}_{j}"})]})
    feats = expanded(job)
    assert [f["name"] for f in feats[1:3]] == ["A10", "A5"]
    assert [f["name"] for f in feats[3:5]] == ["North wall", "South wall"]
    assert [f["as"] for f in feats[5:]] == ["t_0_0", "t_1_0", "t_1_1", "t_2_0", "t_2_1", "t_2_2"]  # triangular


def test_nested_loops_and_lets():
    inner = {"op": "repeat", "for": {"j": [0, 2]}, "let": {"y": "j * bay"},
             "features": [wall(start_mm=[{"expr": "x"}, {"expr": "y"}], end_mm=[{"expr": "x + 1000"}, {"expr": "y"}],
                               **{"as": "w_{i}_{j}"})]}
    job = loop_job({"op": "repeat", "for": {"i": [0, 2]}, "let": {"x": "i * bay", "x2": "x * 2"}, "features": [inner]},
                   parameters={"h": 3000, "bay": 7000})
    feats = expanded(job)
    assert [f["start_mm"] for f in feats[1:]] == [[0, 0], [0, 7000], [7000, 0], [7000, 7000]]


@pytest.mark.parametrize("mutate,match", [
    (lambda r: r["for"].update(h=[0, 2]), "loop variable 'h' is also a job parameter"),
    (lambda r: r["for"].update(min=[0, 2]), "is the name of a function"),
    (lambda r: r.update(let={"i": "1"}), "let name 'i' is already used by an enclosing loop"),
    (lambda r: r["features"].insert(0, {"op": "repeat", "for": {"i": [0, 1]}, "features": [wall(**{"as": "z_{i}"})]}),
     "loop variable 'i' is already used by an enclosing loop"),
    (lambda r: r["for"].update(i=[0, 5, 0]), "step of a range can't be 0"),
    (lambda r: r["for"].update(i=[0, {"param": "nope"}]), "parameter 'nope' is not declared"),
    (lambda r: r["for"].update(i=[0, {"expr": "2.5"}]), "whole number"),
    (lambda r: r.update(let={"q": "zz + 1"}), "unknown name 'zz'"),
])
def test_loop_errors_are_located(mutate, match):
    rep = {"op": "repeat", "for": {"i": [0, 2], "j": [0, 1]}, "features": [grid_wall()]}
    mutate(rep)
    problems = schema.check(loop_job(rep))
    assert len(problems) == 1 and problems[0].startswith("features/1") and match in problems[0], problems


def test_aliases_must_differ_per_iteration():
    problems = schema.check(loop_job({"op": "repeat", "for": {"i": [0, 3]}, "features": [wall(**{"as": "w"})]}))
    assert len(problems) == 2, problems
    assert "features/1 (repeat, i=1) → features/0: alias 'w' is also made by features/1 (repeat, i=0)" in problems[0]
    assert '"as": "col_{i}_{j}"' in problems[0]


def test_alias_clash_with_a_plain_feature_is_named():
    job = loop_job({"op": "api", "call": "root.create_entity", "args": {"ifc_class": "IfcWall"}, "as": "w_1"},
                   {"op": "repeat", "for": {"i": [0, 3]}, "features": [wall(**{"as": "w_{i}"})]})
    problems = schema.check(job)
    assert len(problems) == 1 and "alias 'w_1' is also made by features/1" in problems[0]


def test_expanded_features_are_checked_and_errors_point_into_the_loop():
    job = loop_job({"op": "api", "call": "root.create_entity", "args": {"ifc_class": "IfcWall"}, "as": "first"},
                   {"op": "repeat", "for": {"i": [0, 3]}, "features": [wall(name=12)]},  # a number where a name goes
                   {"op": "wall", "name": "Late", "container": "$g", "start_mm": [0, 0], "end_mm": [1, 0],
                    "height_mm": 1, "thickness_mm": "thick"})
    # the job as written is checked first: a plain feature's error comes alone, under its own index
    assert schema.check(job) == ["schema: features/3/thickness_mm: 'thick' is not valid under any of the given schemas"]
    job["features"][3]["thickness_mm"] = 200
    problems = schema.check(job)
    assert len(problems) == 3, problems   # once per iteration, each pointing into the loop
    assert problems[1].startswith("schema: features/2 (repeat, i=1) → features/0/name:"), problems
    job["features"][2]["features"][0]["name"] = "W{i}"
    job["features"][2]["features"][0]["thickness_mm"] = {"expr": "100 + i * 50"}
    assert schema.check(job) == []


def test_rules_point_into_the_loop():
    job = loop_job({"op": "repeat", "for": {"i": [0, 2]}, "features": [wall(height_mm={"param": "nope"}, **{"as": "w_{i}"})]})
    problems = schema.check(job)
    assert problems[0].startswith("features/1 (repeat, i=0) → features/0 (wall): parameter 'nope' is not declared")


def test_expr_outside_a_loop_is_refused():
    job = loop_job(wall(name="W", start_mm=[0, 0], end_mm=[5000, 0], height_mm=3000, **{"as": "w"}))
    job["features"].append({"op": "api", "call": "root.create_entity", "args": {"ifc_class": "IfcWall", "name": {"expr": "1"}}})
    problems = schema.check(job)
    assert problems == ['features/2/args/name: {"expr": ...} only works inside a repeat or grid feature; '
                        'use a number, {"param": ...} or {"sum": [...]} here']


def test_expr_must_give_a_number():
    job = loop_job({"op": "repeat", "for": {"i": [0, 1]}, "features": [wall(thickness_mm={"expr": "letter(i)"}, **{"as": "w_{i}"})]})
    assert "gives the text 'A', not a number" in schema.check(job)[0]


def test_expansion_is_capped_at_5000_features():
    big = {"op": "repeat", "for": {"i": [0, 2000], "j": [0, 3]}, "features": [wall(**{"as": "w_{i}_{j}"})]}
    problems = schema.check(loop_job(big))
    assert len(problems) == 1 and "6,000 features" in problems[0] and "5,000-feature limit" in problems[0]
    nested = {"op": "repeat", "for": {"i": [0, 100]},
              "features": [{"op": "repeat", "for": {"j": [0, 100]}, "features": [wall(**{"as": "w_{i}_{j}"})]}]}
    problems = schema.check(loop_job(nested))
    assert len(problems) == 1 and "5,000-feature limit" in problems[0] and "features/1 (repeat, i=49)" in problems[0]
    huge = {"op": "repeat", "for": {"i": [0, 10 ** 12]}, "features": [wall(**{"as": "w_{i}"})]}
    assert "would run 1,000,000,000,000 times" in schema.check(loop_job(huge))[0]  # refused before anything is made
    empty = {"op": "repeat", "for": {"i": [0, 5000], "j": [0, 5000], "k": [0, 0]}, "features": [wall()]}
    assert "more than 50,000 iterations" in schema.check(loop_job(empty))[0]  # even when nothing would be made
    ok = {"op": "repeat", "for": {"i": [0, 4999]}, "features": [wall(name="W{i}", **{"as": "w_{i}"})]}
    assert len(expanded(loop_job(ok))) == loops.MAX_FEATURES


def test_schema_and_expander_agree_on_the_limit():
    s = json.loads((ROOT / "schemas" / "job.schema.json").read_text(encoding="utf-8"))
    assert s["properties"]["features"]["maxItems"] == loops.MAX_FEATURES


def test_loop_structure_errors_come_from_the_schema():
    job = loop_job({"op": "repeat", "for": {"i": [0]}, "features": [wall()]})
    assert any(p.startswith("schema: features/1/for/i:") for p in schema.check(job))
    job = loop_job({"op": "repeat", "for": {"I": [0, 2]}, "features": [wall()]})
    assert any(p.startswith("schema: features/1/for:") for p in schema.check(job))
    job = loop_job({"op": "repeat", "for": {"i": [0, 2]}, "features": [{"op": "repeat", "features": []}]})
    assert any("features/1/features/0" in p for p in schema.check(job))


# ---------------------------------------------------------------- grid

def column(**over):
    f = {"op": "api", "call": "root.create_entity", "args": {"ifc_class": "IfcColumn", "name": "C-{letter(j)}{i+1}"},
         "as": "col_{i}_{j}"}
    place = {"op": "place", "element": "$col_{i}_{j}", "location_mm": [{"expr": "x"}, {"expr": "y"}, 0]}
    f.update(over)
    return [f, place]


def test_grid_with_equal_bays():
    job = loop_job({"op": "grid", "x": {"count": 5, "spacing_mm": {"param": "bay"}, "start_mm": 1000},
                    "y": {"count": 3, "spacing_mm": {"expr": "bay / 2"}}, "features": column()},
                   parameters={"h": 3000, "bay": 6000})
    feats = expanded(job)
    assert len(feats) == 1 + 5 * 3 * 2
    places = {f["element"]: f["location_mm"] for f in feats if f["op"] == "place"}
    assert places["$col_0_0"] == [1000, 0, 0] and places["$col_4_2"] == [25000, 6000, 0]
    names = [f["args"]["name"] for f in feats if f["op"] == "api"]
    assert names[:4] == ["C-A1", "C-B1", "C-C1", "C-A2"] and names[-1] == "C-C5"


def test_grid_at_given_positions_and_a_single_row():
    job = loop_job({"op": "grid", "x": {"at_mm": [0, 6000, 13500]}, "features": column()})
    places = [f["location_mm"] for f in expanded(job) if f["op"] == "place"]
    assert places == [[0, 0, 0], [6000, 0, 0], [13500, 0, 0]]


def test_grid_is_a_repeat():
    node = {"op": "grid", "x": {"count": 2, "spacing_mm": 6000}, "y": {"at_mm": [0, 4500]}, "features": column()}
    rep = loops.grid_to_repeat(node)
    assert rep["op"] == "repeat" and rep["for"] == {"i": [0, 2], "j": [0, 2]}
    by_hand = {"op": "repeat", "for": {"i": [0, 2], "j": [0, 2]}, "let": {"x": "i * 6000", "y": "pick(j, 0, 4500)"},
               "features": column()}
    assert expanded(loop_job(by_hand)) == expanded(loop_job(node))


def test_long_grid_axes():
    at = list(range(0, 1000 * 7000, 7000))  # 1000 given positions: far longer than one expression may be
    feats = expanded(loop_job({"op": "grid", "x": {"at_mm": at}, "features": column()}))
    assert feats[-1]["location_mm"] == [at[-1], 0, 0] and len(feats) == 1 + 2000


def test_grid_names_are_protected():
    job = loop_job({"op": "grid", "x": {"count": 2, "spacing_mm": 6000}, "let": {"x": "1"}, "features": column()})
    assert "already defines 'x'" in schema.check(job)[0]
    job = loop_job({"op": "grid", "x": {"count": 2, "spacing_mm": 6000}, "features": column()},
                   parameters={"h": 3000, "y": 5})
    assert "grid defines 'y'" in schema.check(job)[0]


def test_example_grid_job():
    job = json.loads((ROOT / "jobs" / "examples" / "demo-grid-r1.json").read_text(encoding="utf-8"))
    out = schema.report(job, show_expanded=True)
    assert out["problems"] == [] and out["features_after_expansion"] == 8 + 15 * 6
    cols = [f for f in out["expanded_features"] if f.get("args", {}).get("ifc_class") == "IfcColumn"]
    assert len(cols) == job["validation"]["expect_counts"]["IfcColumn"]
    assert {"C-A1", "C-B3", "C-C5"} <= {c["args"]["name"] for c in cols}


def test_jobs_without_loops_are_unchanged():
    job = minimal()
    out, problems = schema.prepare(copy.deepcopy(job))
    assert problems == [] and out == job
