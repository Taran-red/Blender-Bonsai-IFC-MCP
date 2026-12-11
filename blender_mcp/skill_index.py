"""Skills that ship with Blender MCP, served to the agent by the MCP server (get_skill).

`skills/blender-mcp/` is the main skill: how to write, run and fix jobs. The `skills/ifc-*` reference skills cover
the IfcOpenShell API for `api` features. Their examples are Python for IfcOpenShell 0.8, so every time one is read it
is checked against the IfcOpenShell API of this Blender (`data/ifcopenshell-api.json`, written by
`blender/api_manifest.py`) and served with a note on writing its calls as job features and listing the names and
arguments that don't exist here.
"""
import ast
import difflib
import json
import re
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
SKILLS = HERE / "skills"
MAIN = "blender-mcp"
MANIFEST = HERE / "data" / "ifcopenshell-api.json"

_CODE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.S)
_DOTTED = re.compile(r"ifcopenshell\.api\.(?!run\b)([a-z_]+)\.([a-z_]+)")
_RUN = re.compile(r"""api\.run\(\s*["']([a-z_]+)\.([a-z_]+)["']""")


@lru_cache(maxsize=1)
def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _call_name(node):
    """'module.function' for ifcopenshell.api calls in either spelling, else None."""
    f = node.func
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    parts.reverse()
    if parts[-1:] == ["run"] and "api" in parts and node.args and isinstance(node.args[0], ast.Constant) \
            and isinstance(node.args[0].value, str) and re.fullmatch(r"[a-z_]+\.[a-z_]+", node.args[0].value):
        return node.args[0].value  # api.run("m.f", model, ...)
    if len(parts) >= 3 and parts[-3] == "api":
        return f"{parts[-2]}.{parts[-1]}"  # ifcopenshell.api.m.f(model, ...) / api.m.f(model, ...)
    return None


def references(text):
    """Every ifcopenshell.api call in a skill: [(call, keywords or None, line)]. Keywords come from Python blocks
    that parse; names mentioned elsewhere (prose, broken snippets) are listed without keywords."""
    found, seen = [], set()
    for block in _CODE.finditer(text):
        start = text.count("\n", 0, block.start(1)) + 1
        try:
            tree = ast.parse(block.group(1))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call = _call_name(node)
                if call:
                    kws = [k.arg for k in node.keywords if k.arg]
                    found.append((call, kws, start + node.lineno - 1))
                    seen.add(call)
    for rx in (_DOTTED, _RUN):
        for m in rx.finditer(text):
            call = f"{m.group(1)}.{m.group(2)}"
            if call not in seen and m.group(1) != "module" and not m.group(2).endswith("_"):  # placeholders
                found.append((call, None, text.count("\n", 0, m.start()) + 1))
                seen.add(call)
    return found


def check_call(call, kwargs=None):
    """Problems with one api call against this Blender's IfcOpenShell: [] when fine."""
    mods = manifest()["modules"]
    module, _, fn = call.partition(".")
    if module not in mods:
        near = difflib.get_close_matches(module, mods, 2)
        return [f"no module ifcopenshell.api.{module}" + (f" (did you mean {', '.join(near)}?)" if near else "")]
    if fn not in mods[module]:
        near = difflib.get_close_matches(fn, mods[module], 3, 0.5)
        return [f"no function {call}" + (f" (did you mean {', '.join(module + '.' + n for n in near)}?)" if near
                                         else f" ({module} has: {', '.join(sorted(mods[module]))})")]
    if kwargs is None:
        return []
    params = {p["name"]: p for p in mods[module][fn]["params"]}
    out = []
    bad = [k for k in kwargs if k not in params]
    if bad:
        out.append(f"{call} has no argument {', '.join(bad)} (it takes: {', '.join(params) or 'nothing'})")
    return out


def check_job_call(call, args):
    """Problems with a job's api feature: unknown names, unknown or missing arguments."""
    out = check_call(call, list(args))
    if out:
        mod = call.split(".")[0]
        return [p + (f"; use {RENAMED[mod]}" if mod in RENAMED else "") for p in out]
    module, _, fn = call.partition(".")
    spec = manifest()["modules"][module][fn]
    if not spec["takes_file"]:
        return [f"{call} doesn't work on a model, so a job can't call it"
                + (f"; use {RENAMED[call]}" if call in RENAMED else "")]
    missing = [p["name"] for p in spec["params"] if p["required"] and p["name"] not in args]
    return [f"{call} needs argument {', '.join(missing)}"] if missing else []


def compat(text):
    """{call: [problems]} for the api calls a skill uses that don't match this Blender's IfcOpenShell."""
    issues = {}
    for call, kws, line in references(text):
        for p in check_call(call, kws):
            issues.setdefault(p, []).append(line)
    return issues


# Renames the close-match search can't guess (IfcOpenShell 0.8 -> 0.9).
RENAMED = {"void": "feature (void.add_opening -> feature.add_feature(feature=opening, element=wall), "
                   "void.add_filling -> feature.add_filling(opening=, element=))",
           "project.create_file": "a job's new_project feature (it creates the file, units and contexts)"}

ADAPTER = """> **Note.** This reference skill's examples are Python for IfcOpenShell 0.8. Jobs aren't Python; translate
> what it teaches:
> - `ifcopenshell.api.<m>.<f>(model, a=..., b=...)` and `ifcopenshell.api.run("<m>.<f>", model, a=...)` become
>   `{{"op": "api", "call": "<m>.<f>", "args": {{"a": ..., "b": ...}}, "as": "<alias>"}}`. Entities are `$alias`,
>   `{{"guid": ...}}` or `{{"query": "<selector>"}}`; lengths are SI metres, written `{{"mm": 3000}}`.
> - The `attributes` of `edit_*` calls (`profile.edit_profile`, `attribute.edit_attributes`, `material.edit_layer`...)
>   are raw IFC values in the model's own length unit, not SI: write lengths there as `{{"model_mm": 200}}`. This skill's
>   examples assume a metre model; new projects made by jobs are in mm.
> - Not available in a job: `model.create_entity(...)`/`model.createIfc...` (raw entities), `ifcopenshell.util.*`,
>   `ifcopenshell.geom`, `bpy`, loops and conditions. Use an api function or a one-step op (`wall`, `slab`, `opening`,
>   `pset`, `place`); `new_project` creates the project, units, contexts and storeys. Repeat a call per element.
> - `check_job` checks every api call's name and arguments against the IfcOpenShell in this Blender.
{issues}
"""


def _frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}, text
    meta, key = {}, None
    for line in m.group(1).splitlines():
        if re.match(r"[a-z_]+:", line):
            key, _, val = line.partition(":")
            meta[key] = val.strip().strip('">').strip()
        elif key and line.startswith("  "):
            meta[key] = (meta[key] + " " + line.strip()).strip()
    return meta, text[m.end():]


@lru_cache(maxsize=1)
def catalogue():
    """{name: {"path", "description", "files", "reference"}}: the main skill first, then the IFC reference skills."""
    out = {}
    for skill in sorted(SKILLS.glob("*/SKILL.md"), key=lambda p: (p.parent.name != MAIN, p.parent.name)):
        meta, _ = _frontmatter(skill.read_text(encoding="utf-8"))
        desc = re.sub(r"\s*Keywords:.*", "", meta.get("description", ""))
        out[skill.parent.name] = {"path": skill, "reference": skill.parent.name != MAIN, "description": desc,
                                  "files": sorted(p.relative_to(skill.parent).as_posix()
                                                  for p in skill.parent.rglob("*.md") if p != skill)}
    return out


def index():
    """The skill list get_skill shows with no name."""
    lines = []
    for name, g in catalogue().items():
        extra = f" Files: {', '.join(g['files'])}." if g["files"] else ""
        lines.append(f"- {name}: {g['description']}{extra}")
    return "\n".join(lines)


def _issue_lines(text):
    rows = []
    for problem, lines in sorted(compat(text).items()):
        for old, new in RENAMED.items():
            if problem.startswith(f"no module ifcopenshell.api.{old}") or problem.startswith(f"no function {old} "):
                problem += f"; use {new}"
        rows.append(f">   - {problem} (line {', '.join(map(str, sorted(set(lines))[:5]))})")
    return rows


def read(name, file=None):
    """A skill's text as served: reference skills with the job note and their 0.9 mismatches on top."""
    cat = catalogue()
    if name not in cat:
        near = difflib.get_close_matches(name, cat, 3, 0.3)
        raise ValueError(f"no skill '{name}'" + (f"; did you mean {', '.join(near)}?" if near else "")
                         + " Call get_skill() for the list.")
    g = cat[name]
    path = g["path"]
    if file:
        if file not in g["files"]:
            raise ValueError(f"skill '{name}' has no file '{file}'; it has: {', '.join(g['files']) or 'none'}")
        path = path.parent / file
    text = path.read_text(encoding="utf-8")
    if not g["reference"]:
        return text
    rows = _issue_lines(text)
    issues = (f"> - Checked against IfcOpenShell {manifest()['ifcopenshell']} here, these calls in this file are wrong:\n"
              + "\n".join(rows)) if rows else \
        f"> - Every api call in this file exists in IfcOpenShell {manifest()['ifcopenshell']} here."
    note = ADAPTER.format(issues=issues)
    return note + "\n" + text


@lru_cache(maxsize=1)
def _module_skills():
    """{api module: [skill names, most references first]}: where to read about a call that went wrong."""
    counts = {}
    for name, g in catalogue().items():
        if not g["reference"]:
            continue
        for p in [g["path"]] + [g["path"].parent / f for f in g["files"]]:
            for call, _kws, _line in references(p.read_text(encoding="utf-8")):
                mod = call.split(".")[0]
                mod = "feature" if mod == "void" else mod  # 0.8 name of the same module
                counts.setdefault(mod, {}).setdefault(name, 0)
                counts[mod][name] += 1
    return {m: [n for n, _ in sorted(c.items(), key=lambda kv: -kv[1])] for m, c in counts.items()}


def for_call(call):
    """Skills to read for an api call ("geometry.add_profile_representation"): at most three."""
    mod = call.split(".")[0]
    mod = "feature" if mod == "void" else mod
    names = [n for n in _module_skills().get(mod, []) if n != "ifc-api"][:2]
    return ["ifc-api"] + names
