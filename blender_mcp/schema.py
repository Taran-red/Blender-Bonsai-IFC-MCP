"""Job validation: JSON Schema first, then the cross-field rules a schema can't express.

Loops (`repeat`, `grid`) are expanded into ordinary features first (blender_mcp.loops): the job as written is checked
against the schema, expanded, and the expanded job is checked again and is what gets hashed, built and verified.
Problems in a feature a loop made name where it came from, e.g. `features/2 (repeat, i=1, j=0) → features/0`.
"""
import json
import re
from functools import lru_cache

from jsonschema import Draft202012Validator

from . import loops, skill_index
from .state import ROOT

PREDEFINED = {"project", "site", "building", "body"}


@lru_cache(maxsize=1)
def _validator():
    schema = json.loads((ROOT / "schemas" / "job.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _explain(err):
    """A feature failing `oneOf` only says "not valid under any of the given schemas". Report the errors of the
    branch for its op instead (or the unknown op), which name the actual field."""
    inst = err.instance
    if err.validator == "oneOf" and isinstance(inst, dict) and "op" not in inst:
        # true-or-object outputs (quantities, drawings): an object is wrong in its object branch
        subs = [sub for sub in err.context if sub.validator != "type"]
        return subs or [err]
    if err.validator != "oneOf" or not isinstance(inst, dict) or "op" not in inst:
        return [err]
    by_branch = {}
    for sub in err.context:
        by_branch.setdefault(sub.relative_schema_path[0], []).append(sub)
    for subs in by_branch.values():
        if not any(s.validator == "const" and list(s.relative_path) == ["op"] for s in subs):
            return subs  # the branch whose op matched: its errors are the real ones
    err.message = f"unknown op {inst['op']!r}"
    return [err]


def _walk(value):
    """Yield every string and every dict found inside a JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _aliases_used(value):
    return {s[1:] for s in _walk(value) if isinstance(s, str) and s.startswith("$") and len(s) > 1}


def _params_used(value):
    return {d["param"] for d in _walk(value) if isinstance(d, dict) and isinstance(d.get("param"), str)}


def _measures(value):
    """Every value under a *_mm or *_deg key (positions, sizes, angles): parameters used there must be numbers."""
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            out.extend([v] if k.endswith(("_mm", "_deg")) else _measures(v))
        return out
    if isinstance(value, list):
        return [m for item in value for m in _measures(item)]
    return []


def _schema_problems(job) -> list[str]:
    problems = []
    for err in sorted(_validator().iter_errors(job), key=lambda e: list(e.absolute_path)):
        for e in _explain(err):
            where = "/".join(str(p) for p in e.absolute_path) or "(root)"
            problems.append(f"schema: {where}: {e.message[:300]}")
    return problems


FEATURE_REF = re.compile(r"\bfeatures(?:/(\d+)|\[(\d+)\])")


def _relabel(problem: str, origins: list[str]) -> str:
    """Point a problem about an expanded feature at the place in the job as written that made it."""
    def swap(m):
        i = int(m.group(1) or m.group(2))
        return origins[i] if i < len(origins) else m.group(0)
    return FEATURE_REF.sub(swap, problem, count=1)


def prepare(job) -> tuple[dict | None, list[str]]:
    """Validate a job and expand its loops. Returns (expanded job, problems); the job is None when it can't be
    expanded. Only a job with no problems may run, and it runs as the expanded job."""
    problems = _schema_problems(job)
    if problems:
        return None, problems
    try:
        expanded, origins = loops.expand(job)
    except loops.ExpandError as exc:
        return None, exc.problems
    if loops.has_loops(job):
        problems = [_relabel(p, origins) for p in _schema_problems(expanded)]
        if problems:
            return expanded, problems
        return expanded, [_relabel(p, origins) for p in _rules(expanded)]
    return expanded, _rules(expanded)


def check(job) -> list[str]:
    """Return a list of problems; empty means the job may run."""
    return prepare(job)[1]


def report(job, show_expanded=False) -> dict:
    """check_job's answer: the problems, and for a job with loops how many features it expands to."""
    expanded, problems = prepare(job)
    out = {"problems": problems}
    if expanded is not None and loops.has_loops(job):
        out["features_after_expansion"] = len(expanded["features"])
        if show_expanded:
            out["expanded_features"] = expanded["features"]
    return out


def _rules(job) -> list[str]:
    """The cross-field rules, on a job without loops."""
    problems = []

    deps = job["dependencies"]
    features = job["features"]
    first = features[0]["op"]
    if job["document_type"] == "ifc_new" and first != "new_project":
        problems.append("ifc_new jobs must start with a new_project feature")
    if job["document_type"] == "ifc_edit" and first != "open_model":
        problems.append("ifc_edit jobs must start with an open_model feature")
    if sum(f["op"] in ("new_project", "open_model") for f in features) != 1:
        problems.append("exactly one new_project or open_model feature is allowed")

    def need_dep(name, kind, where):
        if name not in deps:
            problems.append(f"{where}: dependency '{name}' is not declared")
        elif deps[name]["kind"] != kind:
            problems.append(f"{where}: dependency '{name}' must be kind '{kind}', not '{deps[name]['kind']}'")

    defined = set(PREDEFINED)
    for i, f in enumerate(features):
        where = f"features[{i}] ({f['op']})"
        for name in sorted(_aliases_used(f) - defined):
            problems.append(f"{where}: ${name} is used before it is defined")
        for name in sorted(_params_used(f) - set(job["parameters"])):
            problems.append(f"{where}: parameter '{name}' is not declared")
        if "rotation_z_deg" in f and "rotation_deg" in f:
            problems.append(f"{where}: give rotation_z_deg or rotation_deg, not both")
        for name in sorted(_params_used(_measures(f)) & set(job["parameters"])):
            value = job["parameters"][name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                problems.append(f"{where}: parameter '{name}' is used as a position or angle but is {value!r}, not a number")
        if f["op"] == "open_model":
            need_dep(f["dependency"], "ifc", where)
        if f["op"] in ("insert_step", "insert_assembly"):
            need_dep(f["dependency"], "step", where)
        if f["op"] == "api":
            attrs = f.get("args", {}).get("attributes")
            if isinstance(attrs, dict) and any(isinstance(x, dict) and "mm" in x for x in _walk(attrs)):
                problems.append(f"{where}: `attributes` are raw IFC values in the model's own length unit, not SI "
                                "metres: write lengths there as {\"model_mm\": 200}, not {\"mm\": 200}")
            for p in skill_index.check_job_call(f["call"], f.get("args", {})):
                problems.append(f"{where}: {p} (IfcOpenShell {skill_index.manifest()['ifcopenshell']}; "
                                f"read get_skill: {', '.join(skill_index.for_call(f['call']))})")
        if f["op"] == "opening" and isinstance(f.get("fill"), dict):
            fill = f["fill"]
            if "operation_type" in fill and fill.get("ifc_class") != "IfcDoor":
                problems.append(f"{where}: fill.operation_type is for doors; this fill is {fill.get('ifc_class')}")
            if "opens_to" in fill and "operation_type" not in fill:
                problems.append(f"{where}: fill.opens_to needs fill.operation_type (the door's swing)")
            if "thickness_mm" in fill and "operation_type" in fill:
                problems.append(f"{where}: a swing door's lining is as deep as its wall; leave out fill.thickness_mm")
        if f["op"] == "new_project":
            defined |= {s["as"] for s in f.get("storeys", []) if "as" in s}
        if "as" in f:
            if f["as"] in defined:
                problems.append(f"{where}: alias '{f['as']}' is already defined")
            defined.add(f["as"])

    v = job["validation"]
    for name in sorted(_aliases_used(v) - defined):
        problems.append(f"validation: ${name} is not defined by any feature")
    for i, m in enumerate(v.get("step_match", [])):
        need_dep(m["dependency"], "step", f"validation.step_match[{i}]")
    if "ids" in v:
        need_dep(v["ids"], "ids", "validation.ids")
    removes = sum(f["op"] == "remove" for f in features)
    if removes != v.get("allow_removed", 0):
        problems.append(f"validation.allow_removed is {v.get('allow_removed', 0)} but the job has {removes} remove feature(s)")
    if job["document_type"] == "ifc_new" and removes:
        problems.append("ifc_new jobs cannot remove elements")
    return problems
