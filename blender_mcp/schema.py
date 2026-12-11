"""Job validation: JSON Schema first, then the cross-field rules a schema can't express."""
import json
from functools import lru_cache

from jsonschema import Draft202012Validator

from . import skill_index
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


def check(job) -> list[str]:
    """Return a list of problems; empty means the job may run."""
    problems = []
    for err in sorted(_validator().iter_errors(job), key=lambda e: list(e.absolute_path)):
        for e in _explain(err):
            where = "/".join(str(p) for p in e.absolute_path) or "(root)"
            problems.append(f"schema: {where}: {e.message[:300]}")
    if problems:
        return problems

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
