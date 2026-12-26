"""Generic verifier: a fresh Blender process reopens the saved model and checks it. Writes evidence.json.

Always checked: schema validity, every named element present, (ifc_edit) every base element kept unless removed by the
job, Bonsai loads every product that has geometry, preview renders and is not blank.
From the job's `validation` block: expect_counts, expect_props, expect_bbox_mm, step_match, clash, clearance, ids.
From the job itself: door_swings (every door the job gave an operation_type), drawings (outputs.drawings).
columns, beams, stairs, ramps, railings, roofs, dormers, roof_windows, slab_openings and curved_walls (every one the job made, measured with elementcheck.py, framecheck.py
and railcheck.py). step_parts (every inserted STEP part against its solid). pipes (every run: its pieces, joints, ends, route and pipes.csv, measured with pipecheck.py).
Always reported: layout (floating, in the wrong storey, outside or far away). It only fails the job when the job's
validation asks it to; otherwise its findings are warnings.
"""
import json
import math
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (Measured, Resolver, cli, enable_bonsai, progress, quantities_si, render_preview, render_sheet,  # noqa: E402
                    tint, write_json)  # noqa: E402

START = time.time()
folder, job = cli()
native = json.loads((folder / "native.json").read_text(encoding="utf-8"))
v = job["validation"]
checks = {}
NOT_LOADED = {"IfcOpeningElement", "IfcVirtualElement", "IfcAnnotation", "IfcSpace", "IfcGrid"}


def check(name, fn):
    progress("verify", name)
    try:
        ok, detail = fn()
        checks[name] = {"ok": bool(ok), **detail}
    except Exception as exc:
        checks[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


import numpy as np  # noqa: E402
import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.selector as sel  # noqa: E402
import ifcopenshell.validate  # noqa: E402

model_path = folder / job["outputs"]["model"]
ifc = ifcopenshell.open(str(model_path))
aliases = {}
for k, guid in native.get("aliases", {}).items():
    if guid:
        try:
            aliases[k] = ifc.by_guid(guid)
        except RuntimeError:
            pass
res = Resolver(ifc, job["parameters"], aliases)


# Measuring, not drawing: the default 0.5 rad mesh undercuts small curved parts (a D114 pipe measured 113.2 mm).
shape_mm = Measured(0.05, 0.0001)
fine = Measured(0.2, 0.0005)  # small round parts, of which there are many: the scene's own mesh is too coarse to measure


def schema_issues(f):
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg)
    return lg.statements


def issue_key(s):
    """Identity of a validation issue that survives a re-save: message + attribute + the entity's GlobalId (or class)."""
    inst = s.get("instance")
    who = getattr(inst, "GlobalId", None) if hasattr(inst, "is_a") else None
    if who is None:
        who = inst.is_a() if hasattr(inst, "is_a") else str(inst)
    return s.get("message"), str(s.get("attribute")), who


def c_schema():
    """New models must be clean. An edited model may carry issues its base already had (files from other tools
    often do): only issues the job introduced fail the check; the inherited ones are reported as base_issues."""
    from collections import Counter
    after = schema_issues(ifc)
    if job["document_type"] != "ifc_edit":
        return not after, {"issues": [str(s)[:300] for s in after[:8]], "issue_count": len(after)}
    before = schema_issues(ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc")))
    new_keys = Counter(map(issue_key, after)) - Counter(map(issue_key, before))
    new, left = [], dict(new_keys)
    for s in after:
        k = issue_key(s)
        if left.get(k, 0) > 0:
            left[k] -= 1
            new.append(s)
    return not new, {"issues": [str(s)[:300] for s in new[:8]], "issue_count": len(new),
                     "base_issue_count": len(before), "base_issues": [str(s)[:200] for s in before[:3]]}


def c_aliases():
    missing = [k for k, guid in native.get("aliases", {}).items() if guid and k not in aliases]
    return not missing, {"missing": missing}


def c_base_preserved():
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    before = {e.GlobalId for e in base.by_type("IfcRoot")}
    after = {e.GlobalId for e in ifc.by_type("IfcRoot")}
    gone = before - after
    # Removing a product also removes its own relationships/psets; only products count against allow_removed.
    gone_products = {g for g in gone if base.by_guid(g).is_a("IfcProduct")}
    gone_products -= set(native.get("taken_out", []))  # by remove_wall: c_taken_out says whether they had to go
    unexpected = sorted(gone_products - set(native.get("removed", [])))
    allowed = v.get("allow_removed", 0)
    return not unexpected and len(gone_products) <= allowed, {
        "base_products": sum(1 for e in base.by_type("IfcProduct")), "removed_products": len(gone_products),
        "allowed": allowed, "unexpected_missing": unexpected[:10]}


moved_ids = set()  # what a move_wall changed, as measured


def c_moves():
    """Moved walls: every corner of the opened model where it should be now (movecheck.py), changes.csv measured again, nothing
    running into a changed element that didn't before. What stood against a moved wall and stayed is a warning."""
    import movecheck as mc
    import partcheck
    import sizecheck
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    old, new, removed = mc.measure(base), mc.measure(ifc), set(native.get("removed", []))
    old = {g: m for g, m in old.items() if g not in removed and not (g not in new and m["host"] in removed)}
    steps, leave, roof, last = [], set(), set(), max(i for i, f in enumerate(job["features"]) if f["op"] == "move_wall")
    for i, f in enumerate(job["features"]):
        if f["op"] == "move_wall":
            steps.append({"walls": [res.element(w).GlobalId for w in f["walls"]], "storeys": f.get("storeys"),
                          "take": [g for e in f.get("take", []) for g in with_parts(base.by_guid(res.element(e).GlobalId)) if g in old]})
            if "size" in f:
                size = f["size"]
                steps[-1]["size"] = {"mm": float(res.value(size["clear_mm"])), **{k: res.element(size[k]).GlobalId for k in ("room", "wall") if k in size}}
            else:
                steps[-1]["by"] = [float(res.value(c)) for c in f["by_mm"]]
            if "part" in f:
                steps[-1]["part"] = {"room": res.element(f["part"]["room"]).GlobalId} if "room" in f["part"] else \
                    {k: float(res.value(f["part"][k + "_mm"])) for k in ("from", "to")}
            if f.get("roof", {}).get("shape") == "gable":
                steps[-1]["roof"] = {"shape": "gable", **native.get("bay_roof", {"slabs": [], "gable": None})}
                roof = {g for g in (*steps[-1]["roof"]["slabs"], steps[-1]["roof"]["gable"]) if g in new}
            elif "roof" in f:
                steps[-1]["roof"] = {**{k.split("_")[0]: float(res.value(f["roof"].get(k, 0))) for k in ("pitch_deg", "thickness_mm", "overhang_mm")},
                                     **native.get("bay_roof", {"slab": None, "cheeks": []})}
                roof = {g for g in (steps[-1]["roof"]["slab"], *steps[-1]["roof"]["cheeks"]) if g in new}
        elif i > last and f["op"] in ("place", "api"):
            leave |= {e.GlobalId for e in named_in(f) if hasattr(e, "GlobalId")}
    fresh = [g for g in native.get("new_walls", []) if g in new]
    found = mc.compare(old, new, steps, leave, fresh)
    problems = found["problems"] + mc.list_problems(mc.read_csv(folder / "changes.csv"), old, new, leave, [*fresh, *roof])
    changed = {*found["changed"], *fresh, *roof}
    took = {g for s in steps for g in s["take"]}
    moved_ids.update(ifc.by_guid(g).id() for g in changed - took if ifc.by_guid(g).is_a("IfcElement"))
    every = {**new, **old}
    was, now = meetings(base, changed, every), meetings(ifc, changed, every)
    name = lambda g: every[g]["name"]  # noqa: E731
    problems += [f"{name(a)} now runs into {name(b)}" for a, b in sorted(now["into"] - was["into"])
                 if ({a, b} & roof or partcheck.newly_into((a, b), old, found["fresh"])) and mc.depth(new[a], new[b]) > mc.NEAR]
    went = {w for s in steps for w in s["walls"]} | set(found["along"]) | took
    held = {x for p in now["near"] for g, x in (p, p[::-1]) if g in found["fresh"]}  # stands against what is left of the wall, or an end wall
    left = sorted({(o, g) for a, b in was["near"] - now["near"] for g, o in ((a, b), (b, a)) if g in went and o not in changed and not (o in held and g not in took)})
    warnings = [f"{name(o)} stood against {name(g)}, which moved; it stayed where it was" for o, g in left]
    warnings += sizecheck.gaps(new, steps)
    for g in changed:
        problems += stale_quantities(ifc.by_guid(g), new[g])
    warnings += [f"{n} has quantities from another program that are from before the change" for n in native.get("old_quantities", [])]
    return not problems, {**({"sizes": found["sizes"]} if found["sizes"] else {}), **({"roofs": found["roofs"]} if found["roofs"] else {}), "moved_along": [name(g) for g in found["along"]], "changed": len(changed), **({"new_walls": len(fresh)} if fresh else {}), "changes": native.get("changes", [])[:40],
                          "problems": problems[:15], "found": len(problems), **({"warnings": warnings[:15]} if warnings else {})}


def c_new_storey():
    """The storey add_storey made, measured against the model as it was opened (storeycheck.py): height, copies, roof, list of changes,
    and nothing running into anything it didn't run into before."""
    import movecheck as mc
    import storeycheck as sc
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    made, removed = native["new_storey"], set(native.get("removed", []))
    old, new = sc.read(base), sc.read(ifc)
    old["shapes"] = {g: m for g, m in old["shapes"].items() if g not in removed and not (g not in new["shapes"] and m["host"] in removed)}
    after = job["features"][next(i for i, f in enumerate(job["features"]) if f["op"] == "add_storey") + 1:]
    free = {g for f in after if f["op"] in ("place", "api", "remove") for e in named_in(f) if hasattr(e, "GlobalId") and e.is_a("IfcElement") for g in with_parts(e)}
    free |= {g for g in new["shapes"] if after and g not in old["shapes"] and g not in made["pairs"].values()}
    free |= removed & set(made["pairs"].values())
    found = sc.compare(old, new, {"storey": made["storey"], "copies": made["pairs"], "left": [x["guid"] for x in made["left_out"]], "free": free})
    twins = {o: n for o, n in found.get("twins", {}).items() if new["shapes"][n]["kind"] != "opening"}
    problems = found["problems"] + (sc.unlike(ifc, twins) if not any(f["op"] in ("pset", "api") for f in after) else [])
    problems += mc.list_problems(mc.read_csv(folder / "changes.csv"), old["shapes"], new["shapes"], free, [n for n in twins.values() if n not in free])
    changed = {*twins.values(), *found["raised"]}
    moved_ids.update(ifc.by_guid(g).id() for g in changed if ifc.by_guid(g).is_a("IfcElement"))
    every = {**new["shapes"], **old["shapes"]}
    hits = sc.new_collisions(meetings(base, set(old["shapes"]), every)["into"], meetings(ifc, changed, every)["into"], old, new, made["pairs"])
    stays, warnings = {x["guid"] for x in made["left_out"]}, list(found["warnings"])
    for a, b in hits:
        line = f"{every[a]['name']} now runs into {every[b]['name']}"
        (warnings if {every[a]["whole"], every[b]["whole"]} & stays or {a, b} & free else problems).append(line)
    name = new["levels"].get(made["storey"], {"name": "?", "z": 0})
    return not problems, {"storey": name["name"], "level_mm": round(name["z"]), "above_the_one_below_mm": round(found["by"]), "copied": found["copied"],
                          "raised": len([g for g in found["raised"] if every[g]["kind"] != "opening"]),
                          "not_copied": [f"{x['name']} ({x['class']}): {x['why']}" for x in made["left_out"]][:20], "changes": native.get("changes", []),
                          "problems": problems[:15], "found": len(problems), **({"warnings": warnings[:15]} if warnings else {})}


def c_taken_out():
    """Walls taken out with remove_wall, against the model as it was opened (takeoutcheck.py): what went with them, the room that is left, and
    that nothing else changed. What stood on or against a wall is a warning."""
    import movecheck as mc
    import takeoutcheck as tc
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    at = next(i for i, f in enumerate(job["features"]) if f["op"] == "remove_wall")
    f, after = job["features"][at], job["features"][at + 1:]
    in_base = Resolver(base, job["parameters"], {})
    walls = [in_base.element(w).GlobalId for w in f["walls"]]
    old, new = tc.read(base), tc.read(ifc)
    free = {g for x in after if x["op"] in ("place", "api") for e in named_in(x) if hasattr(e, "GlobalId") and e.is_a("IfcElement") for g in with_parts(e)}
    free |= set(native.get("removed", [])) | ({g for g in {*new["shapes"], *new["in"]} if g not in old["shapes"] and g not in old["in"]} if after else set())
    found = tc.compare(old, new, walls, mc.read_csv(folder / "changes.csv"), free)
    problems, warnings = found["problems"], found["warnings"]
    for g in found["kept"]:
        room = ifc.by_guid(g)
        problems += stale_quantities(room, new["shapes"][g])
        if "name" in f and f["name"] not in (room.Name, room.LongName):
            problems.append(f"the joined room is called {room.LongName or room.Name}, not {f['name']}")
    if "keep" in f and in_base.element(f["keep"]).GlobalId not in found["kept"]:
        problems.append("the room to keep is gone")
    warnings += [f"{n} has quantities from another program that are from before the change" for n in native.get("old_quantities", [])]
    return not problems, {"rooms": found["rooms"], "taken_out": found["gone"], "changes": native.get("changes", [])[:40],
                          "problems": problems[:15], "found": len(problems), **({"warnings": warnings[:20]} if warnings else {})}


def c_split_room():
    """The wall split_room put in and the two rooms it made, against the model as it was opened (splitcheck.py): from wall to wall, the size asked
    for, both rooms together what the old one was, the list of changes, and that nothing else changed."""
    import movecheck as mc
    import splitcheck as sc
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    at = next(i for i, f in enumerate(job["features"]) if f["op"] == "split_room")
    f, after, made = job["features"][at], job["features"][at + 1:], native["split_room"]
    in_base = Resolver(base, job["parameters"], {})
    old, new = sc.read(base), sc.read(ifc)
    free = {g for x in after if x["op"] in ("place", "api") for e in named_in(x) if hasattr(e, "GlobalId") and e.is_a("IfcElement") for g in with_parts(e)}
    free |= set(native.get("removed", [])) | ({g for g in {*new["shapes"], *new["in"]} if g not in old["shapes"] and g not in old["in"]} if after else set())
    free -= {made["wall"], made["room"]}
    size = in_base.value(f["size_mm"]) if "size_mm" in f else None
    found = sc.compare(old, new, {"room": in_base.element(f["room"]).GlobalId, "from": in_base.element(f["from"]).GlobalId, "wall": made["wall"], "new": made["room"], "size": size},
                       mc.read_csv(folder / "changes.csv"), free)
    problems, warnings = found["problems"], found["warnings"]
    if made["wall"] in new["shapes"] and made["room"] in new["shapes"]:
        wall, second = ifc.by_guid(made["wall"]), ifc.by_guid(made["room"])
        thick = sc.Wall(new["shapes"][made["wall"]]).thick
        want = in_base.value(f["thickness_mm"]) if "thickness_mm" in f else None
        if "like" in f:
            like = in_base.element(f["like"])
            want = sc.Wall(old["shapes"][like.GlobalId]).thick
            kinds = [getattr(ue.get_type(x), "GlobalId", None) for x in (like, wall)]
            if kinds[0] != kinds[1]:
                problems.append(f"{wall.Name} isn't of the same type as {like.Name}")
        if want is not None and abs(thick - want) > 1:
            problems.append(f"{wall.Name} is {thick:.0f} mm thick, not {want:.0f}")
        if wall.Name != f["name"]:
            problems.append(f"the new wall is called {wall.Name}, not {f['name']}")
        if f["new_room"] not in (second.Name, second.LongName):
            problems.append(f"the new room is called {second.LongName or second.Name}, not {f['new_room']}")
        if [s.Name for s in ifc.by_type("IfcSpace")].count(second.Name) > 1:
            problems.append(f"two rooms are called {second.Name}")
        for e in (wall, second, ifc.by_guid(made["kept"])):
            problems += stale_quantities(e, new["shapes"][e.GlobalId])
    warnings += [f"{n} has quantities from another program that are from before the change" for n in native.get("old_quantities", [])]
    return not problems, {"rooms": found["rooms"], "changes": native.get("changes", [])[:40],
                          "problems": problems[:15], "found": len(problems), **({"warnings": warnings[:20]} if warnings else {})}


def c_openings():
    """Doors, windows and holes changed with change_opening, against the model as it was opened (changeopeningcheck.py): place, size, hole right
    through the wall, nothing in it, stored sizes and quantities, the list of changes, and that nothing else changed."""
    import changeopeningcheck as cc
    import movecheck as mc
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    in_base, asked = Resolver(base, job["parameters"], {}), [f for f in job["features"] if f["op"] == "change_opening"]
    after = job["features"][max(i for i, f in enumerate(job["features"]) if f["op"] == "change_opening") + 1:]
    old, new, steps = cc.read(base), cc.read(ifc), []
    for f in asked:
        e = in_base.element(f["element"])
        val = lambda k: in_base.value(f[k]) if k in f else None  # noqa: B023, E731
        steps.append({"opening": old["hole"].get(e.GlobalId, e.GlobalId), "by": [in_base.value(c) for c in f.get("by_mm", (0, 0))], "width": val("width_mm"),
                      "height": val("height_mm"), "sill": val("sill_mm"), "keep": f.get("keep", "middle")})
    free = {g for x in after if x["op"] in ("place", "api") for e in named_in(x) if hasattr(e, "GlobalId") and e.is_a("IfcElement") for g in with_parts(e)}
    free |= set(native.get("removed", [])) | ({g for g in new["shapes"] if g not in old["shapes"]} if after else set())
    found = cc.compare(old, new, steps, mc.read_csv(folder / "changes.csv"), free)
    problems, warnings = found["problems"], found["warnings"]
    holes = {s["opening"] for s in steps} | {o for m in native["changed_openings"] for o in [m["opening"]]}
    fills = {e for e, o in old["hole"].items() if o in holes} | {g for m in native["changed_openings"] for g in m["fills"]}
    changed = fills & new["shapes"].keys() & old["shapes"].keys()
    moved_ids.update(ifc.by_guid(g).id() for g in changed)
    was = meetings(base, changed, old["shapes"])["into"]
    for a, b in sorted(meetings(ifc, changed, new["shapes"])["into"] - was):
        line = f"{new['shapes'][a]['name']} now runs into {new['shapes'][b]['name']}"
        (warnings if {a, b} & free else problems).append(line)
    for g in sorted(changed):
        says, called = new["says"][g]["size"], new["shapes"][g]["name"]
        for name, sizes in quantities_si(ifc, ifc.by_guid(g)).items():
            if name in ("Qto_WindowBaseQuantities", "Qto_DoorBaseQuantities"):
                problems += [f"{called}: its stored {k} is {sizes[k][0] * 1000:.0f}, but it is {s:.0f} mm" for k, s in zip(("Width", "Height"), says)
                             if s is not None and k in sizes and abs(sizes[k][0] * 1000 - s) > 2]
    warnings += [f"{n} has quantities from another program that are from before the change" for n in native.get("old_quantities", [])]
    warnings += [f"{n} was left out: that symbol can't be drawn at the new size" for n in native.get("lost_symbols", [])]
    return not problems, {"changed": found["changed"], "changes": native.get("changes", [])[:40],
                          "problems": problems[:15], "found": len(problems), **({"warnings": warnings[:20]} if warnings else {})}


def c_doors_and_windows():
    """Every door and window in a wall stands in its hole: moving one with `place` leaves the hole behind, and it looks right in no drawing."""
    import changeopeningcheck as cc
    bad = cc.out_of_place(ifc)
    if bad and job["document_type"] == "ifc_edit":
        base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
        was = cc.out_of_place(base)
        bad = {g: x for g, x in bad.items() if g not in was}
    return not bad, {"in_their_holes": len(ifc.by_type("IfcRelFillsElement")) - len(bad), "problems": sorted(bad.values())[:15],
                     **({"hint": "move or resize a door or window with change_opening: it takes the hole along"} if bad else {})}


def with_parts(e):
    """GlobalIds of an element and of everything it is made of."""
    out, todo = [], [e]
    while todo:
        x = todo.pop()
        out.append(x.GlobalId)
        todo += [y for rel in (*getattr(x, "IsDecomposedBy", ()), *getattr(x, "IsNestedBy", ())) for y in rel.RelatedObjects]
    return out


def named_in(value):
    """The elements a job's feature refers to."""
    if isinstance(value, (str, dict)):
        try:
            return [res.element(value)]
        except ValueError:
            pass
    inside = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [e for x in inside for e in named_in(x)]


def meetings(model, changed, old):
    """Pairs of elements with a changed one in them: {"into": running through each other, "near": touching}."""
    import multiprocessing
    els = [e for e in model.by_type("IfcElement") if e.GlobalId in old and old[e.GlobalId]["kind"] != "opening"]
    tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")
    it = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), model, multiprocessing.cpu_count(), include=els)
    if it.initialize():
        while True:
            tree.add_element(it.get())
            if not it.next():
                break
    mine = [e for e in els if e.GlobalId in changed]
    pair = lambda h: tuple(sorted(model.by_id(x.id()).GlobalId for x in (h.a, h.b)))  # noqa: E731
    into = {pair(h) for h in tree.clash_intersection_many(mine, els, tolerance=0.001, check_all=True)} if mine else set()
    near = {pair(h) for h in tree.clash_clearance_many(mine, els, clearance=0.005, check_all=True)} if mine else set()
    held = lambda p: old[p[0]]["host"] == p[1] or old[p[1]]["host"] == p[0]  # noqa: E731  a door in its own wall
    return {"into": {p for p in into if p[0] != p[1] and not held(p)}, "near": {p for p in near | into if p[0] != p[1]}}


def stale_quantities(el, m):
    """Stored sizes of a changed element that are still from before."""
    from movecheck import long_side, top_area
    q = {k: s for k, s in quantities_si(ifc, el).items() if k.startswith("Qto_")}
    out, straight = [], ("Qto_WallBaseQuantities", "Qto_BeamBaseQuantities")
    long = (long_side(m) or 0) / 1000 if any(name in q for name in straight) else 0
    for name, sizes in q.items():
        want = {"Qto_WallBaseQuantities": {"Length": long}, "Qto_BeamBaseQuantities": {"Length": long}, "Qto_SlabBaseQuantities": {"GrossArea": top_area(m)},
                "Qto_SpaceBaseQuantities": {"GrossFloorArea": top_area(m), "NetFloorArea": top_area(m)}}.get(name, {})
        if name in straight and not long:  # curved
            continue
        out += [f"{el.Name}: its stored {k} is {sizes[k][0]:.3f}, measured {w:.3f}" for k, w in want.items() if k in sizes and abs(sizes[k][0] - w) > 0.005 * w]
    return out


def c_counts():
    got = {cls: len(ifc.by_type(cls)) for cls in v["expect_counts"]}
    bad = {c: {"got": got[c], "want": n} for c, n in v["expect_counts"].items() if got[c] != n}
    return not bad, {"mismatch": bad} if bad else {"got": got}


def c_props():
    bad = []
    for item in v["expect_props"]:
        el = res.element(item["element"])
        got = ue.get_pset(el, item["pset"], item["prop"])
        if got != item["value"]:
            bad.append({"element": str(item["element"]), "pset": item["pset"], "prop": item["prop"], "got": got, "want": item["value"]})
    return not bad, {"mismatch": bad}


def c_bbox():
    rows, ok = [], True
    for item in v["expect_bbox_mm"]:
        el = res.element(item["element"])
        solids = [el] if el.Representation else ue.get_parts(el)  # a stair, roof or assembly: all its parts
        verts = np.vstack([shape_mm(p)[0] for p in solids if p.Representation])
        size = (verts.max(0) - verts.min(0)).tolist()
        want, tol = item["size"], item.get("tol", 0.5)
        a, b = (sorted(size), sorted(want)) if item.get("any_orientation", True) else (size, want)
        good = max(abs(x - y) for x, y in zip(a, b)) <= tol
        row = {"element": str(item["element"]), "ok": good, "got_mm": [round(x, 2) for x in size], "want_mm": want}
        if "min_mm" in item:
            want_min = [float(x) for x in res.value(item["min_mm"])]
            got_min = verts.min(0).tolist()
            at = max(abs(x - y) for x, y in zip(got_min, want_min)) <= tol
            good &= at
            row.update(ok=good, got_min_mm=[round(x, 2) for x in got_min], want_min_mm=want_min)
        ok &= good
        rows.append(row)
    return ok, {"rows": rows}


def against_step(el, solid, item, openings=True):
    """One inserted STEP part against its solid as the CAD kernel measured it: faces, volume, size and place in the STEP file's axes."""
    source = ue.get_pset(el, "BlenderMCP_Source") or {}
    faceted = source.get("Geometry") == "faceted"
    surf = {}
    for fc in (x for x in ifc.traverse(el.Representation) if x.is_a("IfcAdvancedFace")):
        k = {"IfcPlane": "PLANE", "IfcCylindricalSurface": "CYLINDER", "IfcConicalSurface": "CONE",
             "IfcSphericalSurface": "SPHERE", "IfcToroidalSurface": "TORUS"}.get(fc.FaceSurface.is_a(), "BSPLINE" if "BSpline" in fc.FaceSurface.is_a() else fc.FaceSurface.is_a())
        surf[k] = surf.get(k, 0) + 1
    want_faces = {("BSPLINE" if "BSPLINE" in k or "BEZIER" in k else k): n for k, n in solid["face_types"].items()}
    verts, tri = shape_mm(el, world=False, openings=openings)
    vol = abs(np.einsum("ij,ij->i", verts[tri[:, 0]], np.cross(verts[tri[:, 1]], verts[tri[:, 2]])).sum() / 6)
    rel = abs(vol - solid["volume_mm3"]) / solid["volume_mm3"]
    size = (verts.max(0) - verts.min(0)).tolist()
    bb_err = max(abs(x - y) for x, y in zip(sorted(size), sorted(solid["bbox_mm"])))
    off = max(abs(x - y) for x, y in zip(verts.min(0).tolist(), solid["min_mm"]))  # its place in the STEP file's own axes
    # A faceted solid (IFC2X3 target, or a surface 0.8 can't write exactly) has no exact faces to compare.
    good = (faceted or surf == want_faces) and rel <= item.get("volume_rel_tol", 0.01) and max(bb_err, off) <= item.get("bbox_tol_mm", 0.5)
    return good, {"ok": good, "geometry": "faceted" if faceted else "exact",
                  "part": source.get("SourcePart"), "exact_faces": surf, "want_faces": want_faces,
                  "volume_mm3": round(vol, 1), "want_volume_mm3": round(solid["volume_mm3"], 1), "volume_rel_err": round(float(rel), 5),
                  "bbox_mm": [round(x, 2) for x in size], "want_bbox_mm": solid["bbox_mm"], "out_of_place_mm": round(off, 2)}


def solids_of(dependency):
    return json.loads((folder / "inputs" / f"{dependency}.facts.json").read_text(encoding="utf-8"))["solids"]


def c_step_match():
    rows, ok = [], True
    for item in v["step_match"]:
        top = res.element(item["element"])
        solids = solids_of(item["dependency"])
        # An IfcElementAssembly from insert_assembly: check every part against its own solid.
        targets = [top] if ue.get_pset(top, "BlenderMCP_Source") else (ue.get_parts(top) or [top])
        for el in targets:
            source = ue.get_pset(el, "BlenderMCP_Source") or {}
            good, row = against_step(el, solids[item["solid"] if "solid" in item and len(targets) == 1 else source.get("Solid", 0)], item)
            ok &= good
            rows.append({"element": str(item["element"]) if len(targets) == 1 else el.Name, **row})
    return ok, {"rows": rows}


def c_step_parts():
    """Every STEP part the job inserted, asked for or not: all there, true to its solid, and an assembly's parts still standing together."""
    want = []
    for f in job["features"]:
        if f["op"] == "insert_step":
            want.append((f["dependency"], f.get("solid", 0)))
        elif f["op"] == "insert_assembly":
            want += [(f["dependency"], i) for i in f.get("solids", range(len(solids_of(f["dependency"]))))]
    made, problems, measured = native.get("step_parts", []), [], 0
    if [(m["dependency"], m["solid"]) for m in made] != want:
        problems.append(f"the job inserts {len(want)} STEP part(s), the worker recorded {len(made)} (or other ones)")
    may_go = any(f["op"] == "remove" for f in job["features"])
    may_move = any(f["op"] in ("place", "api") for f in job["features"])  # a job may take an assembly apart on purpose
    for m in made:
        try:
            el = ifc.by_guid(m["guid"])
        except RuntimeError:
            if not may_go:
                problems.append(f"solid {m['solid']} of {m['dependency']} is missing from the model")
            continue
        good, row = against_step(el, solids_of(m["dependency"])[m["solid"]], {}, openings=False)  # a hole cut on purpose is no fault
        measured += 1
        if not good:
            problems.append(f"{el.Name} isn't true to its STEP part: {row['out_of_place_mm']:g} mm out of place, volume {row['volume_rel_err']:.2%} off, "
                            f"size {row['bbox_mm']} for {[round(x, 2) for x in row['want_bbox_mm']]}")
            flagged.add(el.id())
        whole = ue.get_aggregate(el)
        apart = np.abs(placement_mm(el) - placement_mm(whole)).max() if whole and not may_move else 0
        if apart > 0.01:
            problems.append(f"{el.Name} stands {apart:.1f} mm from its place in {whole.Name}")
            flagged.add(el.id())
    return not problems, {"parts": measured, "problems": problems[:12], "found": len(problems)}


def write_bcf(issues):
    """clashes.bcf (BCF 2.1, as ifcclash writes it): one topic per clashing pair, with a viewpoint looking at the
    clash and both elements selected, for Bonsai, Solibri, BIMcollab and other BCF tools."""
    import numpy as np
    from bcf.v2.bcfxml import BcfXml
    bcf = BcfXml.create_new(f"blender-mcp {job['job_id']}")
    for c in issues:
        (ga, ca, na), (gb, cb, nb) = c["a"], c["b"]
        title = f"Clash: {ca}/{na or ga} and {cb}/{nb or gb}"
        description = (f"{c['type']} clash, depth {c['depth_mm']} mm, from the check {c['set']!r} of job "
                       f"{job['job_id']} (model {job['outputs']['model']}).")
        topic = bcf.add_topic(title, description, "blender-mcp")
        topic.add_viewpoint_from_point_and_guids(np.array(c["at"]), ga, gb)
    bcf.save(str(folder / "clashes.bcf"))
    return {"file": "clashes.bcf", "topics": len(issues)}


def c_clash():
    # Same approach as ifcclash 0.9: triangle-BVH tree fed by a geometry iterator.
    import multiprocessing
    rows, ok, issues = [], True, []
    for item in v["clash"]:
        a, b = list(sel.filter_elements(ifc, item["a"])), list(sel.filter_elements(ifc, item["b"]))
        if not a or not b:
            rows.append({"a": item["a"], "b": item["b"], "ok": False, "error": f"selector matched a={len(a)} b={len(b)} elements"})
            ok = False
            continue
        if all(e.id() in scene()["mesh"] for e in (*a, *b)):
            tree = scene()["tree"]  # the whole model, meshed once
        else:  # a selector that reaches openings, spaces...: a tree of just these
            tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")
            it = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), ifc, multiprocessing.cpu_count(), include=list({*a, *b}))
            if it.initialize():
                while True:
                    tree.add_element(it.get())
                    if not it.next():
                        break
        hits = tree.clash_intersection_many(a, b, tolerance=item.get("tolerance_mm", 1) / 1000.0, check_all=True)
        pairs, seen = [], set()
        for h in hits:
            ga, gb = h.a.get_argument(0), h.b.get_argument(0)
            if ga != gb and (ga, gb) not in seen and (gb, ga) not in seen:
                seen.add((ga, gb))
                pairs.append({"a": h.a.get_argument(2) or ga, "b": h.b.get_argument(2) or gb,
                              "type": ifcopenshell.geom.tree.get_clash_type(h.clash_type),
                              "depth_mm": round(h.distance * 1000, 1)})
                issues.append({"set": f"{item['a']} x {item['b']}", "a": (ga, h.a.is_a(), h.a.get_argument(2)),
                               "b": (gb, h.b.is_a(), h.b.get_argument(2)), "type": pairs[-1]["type"],
                               "depth_mm": pairs[-1]["depth_mm"], "at": [(x + y) / 2 for x, y in zip(h.p1, h.p2)]})
        good = len(pairs) <= item.get("max", 0)
        ok &= good
        rows.append({"a": item["a"], "b": item["b"], "ok": good, "clashes": len(pairs), "max": item.get("max", 0), "pairs": pairs[:10]})
    detail = {"rows": rows}
    if issues:
        detail["bcf"] = write_bcf(issues)
    return ok, detail


def c_quantities():
    rows, ok = [], True
    for item in v["expect_quantities"]:
        el = res.element(item["element"])
        got = quantities_si(ifc, el).get(item["qto"], {}).get(item["quantity"])
        tol = item.get("rel_tol", 0.005)
        good = got is not None and abs(got[0] - item["value"]) <= tol * max(abs(item["value"]), 1e-9)
        ok &= good
        rows.append({"element": str(item["element"]), "ok": good, "qto": item["qto"], "quantity": item["quantity"],
                     "got": None if got is None else round(got[0], 6), "unit": None if got is None else got[1], "want": item["value"]})
    return ok, {"rows": rows}


def c_quantities_csv():
    """quantities.csv must list every element the worker quantified and agree with the saved model."""
    import csv
    with open(folder / "quantities.csv", newline="", encoding="utf-8") as fh:
        table = list(csv.DictReader(fh))
    mismatched, elements = [], set()
    for r in table:
        elements.add(r["GlobalId"])
        got = quantities_si(ifc, ifc.by_guid(r["GlobalId"])).get(r["QuantitySet"], {}).get(r["Quantity"])
        if got is None or abs(got[0] - float(r["Value"])) > 1e-5 * max(abs(got[0]), 1.0):
            mismatched.append(f"{r['Name']} {r['QuantitySet']}.{r['Quantity']}")
    want = native.get("quantities", {}).get("elements", 0)
    return table and not mismatched and len(elements) == want, {
        "rows": len(table), "elements": len(elements), "worker_elements": want, "mismatched": mismatched[:10]}


def source_solid(el, files):
    """The STEP solid an element still is, going by its source, its shape and that nothing is cut out of it, or None. files: {sha256: dependency}."""
    said = ue.get_pset(el, "BlenderMCP_Source") or {}
    dependency, n = files.get(said.get("SourceSha256")), said.get("Solid")
    solids = solids_of(dependency) if dependency else []
    if not isinstance(n, int) or not 0 <= n < len(solids) or getattr(el, "HasOpenings", None):
        return None
    return solids[n] if against_step(el, solids[n], {})[0] else None


def c_step_export():
    """The exported STEP file, read back by OpenCASCADE in the sidecar: one part per exported element (matched by the GlobalId in its
    name), each with the IFC element's volume, size and place as measured here; one that came from a STEP file of the job is that very solid."""
    import re
    import uuid
    import ifcopenshell.guid
    import stepexportcheck
    exported = native.get("step_export") or {}
    path, wrong = folder / "step_readback.json", folder / "step_error.json"
    notes = {"writing_error": json.loads(wrong.read_text(encoding="utf-8"))["error"]} if wrong.is_file() else {}
    if not path.is_file():
        return False, {"error": "no step_readback.json: the STEP file could not be read back", **notes}
    back = json.loads(path.read_text(encoding="utf-8"))
    by_guid = {}
    for p in back["parts"]:
        m = re.match(r"product-([0-9a-f-]{36})-body", p["label"] or "")
        if m:
            by_guid.setdefault(ifcopenshell.guid.compress(uuid.UUID(m.group(1)).hex), []).append(p)
    files = {json.loads((folder / "inputs" / f"{n}.facts.json").read_text(encoding="utf-8"))["source_sha256"]: n
             for n, d in job.get("dependencies", {}).items() if d["kind"] == "step"}
    rows, missing, worst, own = [], [], 0.0, 0
    for guid in exported.get("guids", []):
        parts = by_guid.get(guid)
        el = ifc.by_guid(guid)
        if not parts:
            missing.append(el.Name or guid)
            continue
        source = source_solid(el, files)
        row = stepexportcheck.compare(parts, *shape_mm(el), source)
        own += source is not None
        worst = max(worst, row["volume_rel_err"])
        rows.append({"element": el.Name, "ok": not row["problems"], "exact_source": source is not None, **row})
    ok = bool(rows) and not missing and all(r["ok"] for r in rows) and len(back["parts"]) == sum(len(v) for v in by_guid.values())
    return ok, {"file": back["file"], "bytes": back["bytes"], "unit": exported.get("unit"), "parts": len(back["parts"]), "elements": len(rows),
                "from_source": own, "missing": missing[:10], "max_volume_rel_err": round(worst, 5), **notes,
                "rows": [r for r in rows if not r["ok"]][:10] or rows[:5]}


DRAWN_IN_PLAN = ("IfcWall", "IfcColumn")  # cut by every floor plan when they span the storey
FITTED = ("IfcWall", "IfcColumn", "IfcSlab", "IfcBeam", "IfcMember", "IfcPlate")  # prismatic: drawn box = model box
DRAW_TOL = 0.2  # mm of paper
SWING_TOL = 2 * DRAW_TOL  # mm of paper: the swing is placed through the fitted plan offset, so allow a little more


def placement_mm(el):
    """Element's world placement as a 4x4 matrix with its translation in mm."""
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.unit as uu
    m = np.array(up.get_local_placement(el.ObjectPlacement), dtype=float)
    m[:3, 3] *= uu.calculate_unit_scale(ifc) * 1000.0
    return m


def swing_jobs():
    """(opening feature, its fill) for every door the job gave an operation_type, in job order."""
    return [(f, f["fill"]) for f in job["features"]
            if f.get("op") == "opening" and (f.get("fill") or {}).get("operation_type")]


def curve_in(wall):
    """Where a curved wall's centre is along its own Y axis (mm; its line starts at its origin along +X), None for a
    straight one."""
    import ifcopenshell.util.unit as uu
    unit_mm = uu.calculate_unit_scale(ifc) * 1000
    centres = {tuple(round(float(c) * unit_mm, 2) for c in e.Position.Location.Coordinates[:2])
               for r in (wall.Representation.Representations if wall.Representation else ()) if r.RepresentationIdentifier == "Body"
               for e in ifc.traverse(r) if e.is_a("IfcCircle")}
    return centres.pop()[1] if len(centres) == 1 and abs(next(iter(centres))[0]) < 0.1 else None


def c_door_swings():
    """Each door the job asked to swing, read from the model on its own: typed with that operation type, as wide as
    its opening, opening towards the asked side of its wall, hinged on the jamb that the operation type and side
    give (measured along the wall from its start)."""
    want, got = swing_jobs(), native.get("door_swings", [])
    problems, rows = [], []
    if len(want) != len(got):
        problems.append(f"the job has {len(want)} swing door(s), the worker recorded {len(got)}")
    for (f, fill), rec in zip(want, got):
        name = fill.get("name", f["name"])
        try:
            el = ifc.by_guid(rec["guid"])
        except RuntimeError:
            problems.append(f"door {name!r} is not in the model")
            continue
        row = {"door": name}
        if el.Name != name or not el.is_a("IfcDoor"):
            problems.append(f"{rec['guid']} is {el.is_a()}/{el.Name}, expected IfcDoor/{name}")
        ty = ue.get_type(el)
        row["type_operation"] = getattr(ty, "OperationType", None)
        if row["type_operation"] != fill["operation_type"]:
            problems.append(f"door {name!r}: its type's OperationType is {row['type_operation']}, the job asked for "
                            f"{fill['operation_type']}")
        local = shape_mm(el, world=False)[0]
        lo, hi = local.min(0), local.max(0)
        width = float(res.value(f["width_mm"]))
        row["width_mm"] = round(float(hi[0] - lo[0]), 1)
        if abs(row["width_mm"] - width) > 1:
            problems.append(f"door {name!r} is {row['width_mm']:.0f} mm wide, its opening {width:.0f} mm")
        voids = [r.RelatingOpeningElement for r in el.FillsVoids]
        hosts = [r.RelatingBuildingElement for o in voids for r in o.VoidsElements]
        if len(hosts) != 1:
            problems.append(f"door {name!r} fills {len(hosts)} wall(s), expected 1")
            rows.append(row)
            continue
        dm, hm = placement_mm(el), placement_mm(hosts[0])
        along = float(res.value(f["offset_mm"]))
        wall_x, wall_at = hm[:3, 0] / np.linalg.norm(hm[:3, 0]), hm[:3, 3]
        bend = curve_in(hosts[0])
        if bend is not None:  # a curved wall: along it at the middle of the door
            way, radius = np.sign(bend), abs(bend)
            turn = way * (along + width / 2) / radius
            wall_at = (hm @ [radius * np.sin(abs(turn)), way * radius * (1 - np.cos(turn)), 0, 1])[:3]
            wall_x = hm[:3, :3] @ [np.cos(turn), np.sin(turn), 0]
            wall_at = wall_at - wall_x * (along + width / 2)
        wall_left = np.cross([0.0, 0.0, 1.0], wall_x)
        open_dir = dm[:3, 1] / np.linalg.norm(dm[:3, 1])
        side = "left" if open_dir @ wall_left > 0.99 else "right" if open_dir @ wall_left < -0.99 else "neither"
        row["opens_to"] = side
        if side != fill.get("opens_to", "left"):
            problems.append(f"door {name!r} opens to the wall's {side} side, the job asked for {fill.get('opens_to', 'left')}")
        left = fill["operation_type"] == "SINGLE_SWING_LEFT"
        hinge_local = np.array([lo[0] if left else hi[0], 0.0, 0.0, 1.0])
        hinge_along = float((dm @ hinge_local)[:3] @ wall_x - wall_at @ wall_x)
        far = (not left) != (fill.get("opens_to", "left") == "right")  # hinge on the jamb farther from the wall's start
        expect = along + width if far else along
        row["hinge_along_wall_mm"] = round(hinge_along, 1)
        if abs(hinge_along - expect) > 1:
            problems.append(f"door {name!r}: hinge {hinge_along:.0f} mm along its wall, expected {expect:.0f} mm")
        rows.append(row)
    return not problems and bool(want), {"doors": rows, "problems": problems[:12]}


def sheet_dimensions(root, kind, storey, pieces, extents, place, solid, gray, px, scale, holes_cut=(), lines=()):
    """A sheet's dimension lines and level marks, each number read back: true to its line, both ends at a real edge of what
    the view shows, the overall sizes there, every door and window in an outside wall there, every room's clear size, storeys at their heights, nothing
    written over anything else, no line lost beside another, and visible on the rendered sheet. lines: what the view draws (paper); pieces: {wall or column: its cut's ends, mm along u and w};
    holes_cut: [(name, its wall, the same)] for a plan's openings; extents: (lowest, highest) shown; place: (u, w) mm -> paper."""
    import drawcheck as dc
    found, problems, rooms = dc.dims(root), [], None
    walls = {g: e for g, e in pieces.items() if ifc.by_guid(g).is_a("IfcWall")}
    solidly = walls or pieces
    corners = np.array([place(p) for e in solidly.values() for p in e]) if solidly else np.zeros((0, 2))
    ways, edges, angled = [], {}, [d for d in found if d["angled"]]
    square, radii = [d for d in found if not d["angled"]], dc.radii(root)
    for d in square:
        run = (d["b"] - d["a"]) / max(np.linalg.norm(d["b"] - d["a"]), 1e-9)
        if not any(abs(run @ np.array(o)) > 0.99999 for o in ways):
            ways.append(tuple(run))
    levels = [(st.Name or "Storey", float(placement_mm(st)[2, 3])) for st in ifc.by_type("IfcBuildingStorey")]
    if kind == "plan":
        for way in ways:
            edges[way] = list(corners @ np.array(way))
            if not walls:  # a grid of columns is dimensioned to its middles
                edges[way] += [float((np.array([place(p) for p in e]) @ np.array(way)).min() + (np.array([place(p) for p in e]) @ np.array(way)).max()) / 2
                               for e in pieces.values()]
            longest = max((d["mm"] or 0 for d in square if abs((d["b"] - d["a"]) @ np.array(way)) > 0.99 * np.linalg.norm(d["b"] - d["a"])), default=0)
            whole = float(np.ptp(corners @ np.array(way))) * scale
            if abs(longest - whole) > 1.5:
                problems.append(f"no overall dimension of {whole:.0f} (the longest is {longest:.0f})")
        if len(ways) != 2 and len(corners):
            problems.append(f"dimensioned in {len(ways)} directions, expected 2")
        missing = []
        for el, (lo, hi, way) in outside_openings(ifc.by_guid(storey), walls, ways, place, solid):
            ends = sorted((lo, hi))
            if not any(np.abs(np.array(sorted((float(d["a"] @ way), float(d["b"] @ way)))) - ends).max() * scale <= 1.5 for d in found
                       if abs((d["b"] - d["a"]) @ way) > 0.99 * np.linalg.norm(d["b"] - d["a"])):
                missing.append(el.Name or el.GlobalId)
        if missing:
            problems.append(f"no dimension for {', '.join(missing[:6])}")
        if walls and len(ways) == 2 and abs(np.array(ways[0]) @ np.array(ways[1])) < 1e-6:
            on = lambda e: np.array([place(p) for p in e]).reshape(-1, 2, 2)  # noqa: E731
            rooms, wrong = dc.room_problems(square, [on(e) for e in walls.values()], [on(e) for _, _, e in holes_cut], ways, scale, dc.room_labels(root))
            order = list(walls)
            problems += wrong + dc.angled_problems(angled, found, [on(e) for e in walls.values()], [(n, order.index(g), on(e)) for n, g, e in holes_cut],
                                                   ways, scale, dc.room_labels(root) + [r["box"] for r in radii])
            problems += dc.radius_problems(radii, [on(e) for e in walls.values()], dc.curved_walls_measured(found, [on(e) for e in walls.values()], scale),
                                           scale, dc.room_labels(root) + [d["box"] for d in found])
        elif angled:
            problems.append("dimensions beside slanting or curved walls can't be checked without two directions square to each other")
    else:
        up = lambda z: float(place((0, z))[1])  # noqa: E731
        tops = {round(float(solid(w)[0][:, 2].max()), 1) for w in ifc.by_type("IfcWall") if solid(w)[0] is not None}
        flat = [float(place((x, 0))[0]) for x in extents[2]] if extents[2] is not None else list(corners[:, 0])
        for way in ways:
            edges[way] = [y * way[1] for y in (*(up(z) for _, z in levels), up(extents[0]), up(extents[1]), *(up(z) for z in tops))] \
                if abs(way[1]) > 0.99 else [x * way[0] for x in flat]
        for what, axis, whole in (("height", 1, extents[1] - extents[0]), ("width", 0, np.ptp(flat) * scale if len(flat) else 0)):
            if whole and not any(d["mm"] is not None and abs(d["mm"] - whole) <= 1.5 and abs((d["b"] - d["a"])[axis]) > 1e-6 for d in found):
                problems.append(f"no overall {what} of {whole:.0f}")
        marks = dc.level_marks(root)
        for name, metres, y in marks:
            if not any(n.startswith(name.rstrip("…")) and abs(z / 1000 - metres) < 0.0006 and abs(up(z) - y) < 0.05 for n, z in levels):
                problems.append(f"the level mark {metres:+.3f} {name} fits no storey")
        if not marks and any(extents[0] <= z <= extents[1] for _, z in levels):
            problems.append("no level marks")
    problems += dc.dim_problems(found, scale, edges) + dc.hidden_dims(found, lines)
    if gray is not None and found:
        faint = [d for d in found if np.linalg.norm(d["b"] - d["a"]) > 1.5 and dc.path_ink(gray, px, d["line"]) < 0.8]
        faint += [r for r in radii if dc.line_ink(gray, px, r["tip"], r["tail"]) < 0.8]
        if faint:
            problems.append(f"{len(faint)} dimension line(s) are in the file but not visible on the rendered sheet")
    return len(found), rooms, problems


def outside_openings(storey, walls, ways, place, solid):
    """Doors and windows that a plan cuts, in straight walls along one of its directions and with nothing between them and
    the open air on one side: (element, (start, end along the wall on the paper, that direction))."""
    pieces = {g: np.array([place(p) for p in e]).reshape(-1, 2, 2) for g, e in walls.items()}
    holes, gaps = [], []  # gaps: every opening the plan cuts, which is still part of its wall when something is behind it
    for g, cutting in pieces.items():
        host = ifc.by_guid(g)
        run = placement_mm(host)[:3, 0]
        for rel in host.HasOpenings:
            hole = solid(rel.RelatedOpeningElement)[0]
            if hole is None or not (hole[:, 2].min() < plan_height[storey.GlobalId] < hole[:, 2].max()):
                continue
            spots = np.array([place(p[:2]) for p in hole])
            gaps.append((rel.RelatedOpeningElement, np.stack([spots, np.roll(spots, -1, axis=0)], 1)))
            for fill in rel.RelatedOpeningElement.HasFillings:
                el = fill.RelatedBuildingElement
                if el is None or curve_in(host) is not None:
                    continue
                along = np.array(place(run[:2])) - np.array(place((0, 0)))
                along /= np.linalg.norm(along)
                way = next((np.array(o) for o in ways if abs(np.array(o) @ along) > 0.99999), None)
                if way is None:
                    continue
                holes.append((el, rel.RelatedOpeningElement, way, np.array([-way[1], way[0]]), spots, cutting))
    out = []
    for el, own, way, across, spots, cutting in holes:
        lo, hi = float((spots @ way).min()), float((spots @ way).max())
        mine = cutting.reshape(-1, 2) @ across
        for side, face in ((1, mine.max()), (-1, mine.min())):
            clear = True
            for k in (0.1, 0.5, 0.9):
                at = lo + (hi - lo) * k
                for shape in [*pieces.values(), *(s for o, s in gaps if o != own)]:
                    a, b = shape[:, 0] @ way, shape[:, 1] @ way
                    beyond = side * (np.maximum(side * (shape[:, 0] @ across), side * (shape[:, 1] @ across)) * side - face) > 0.05
                    if np.any(beyond & (np.minimum(a, b) < at) & (np.maximum(a, b) > at)):
                        clear = False
            if clear:
                out.append((el, (lo, hi, way)))
                break
    return out


plan_height = {}  # storey GlobalId -> the height its plan cuts at, mm


def c_drawings():
    """The drawing SVGs read back on their own: views present; each cut element where its geometry says, at the
    stated scale and not mirrored; elevations the model's size; room areas as printed; PNG sheet and PDF rendered."""
    import re
    from xml.dom import minidom
    import drawings as dr
    import drawcheck as dc
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.unit as uu
    spec = job["outputs"]["drawings"]
    wanted = spec.get("views", list(dr.VIEW_FLAGS)) if isinstance(spec, dict) else list(dr.VIEW_FLAGS)
    info = native.get("drawings") or {}
    scale = info.get("scale") or (spec.get("scale", 100) if isinstance(spec, dict) else 100)
    views = info.get("views", [])
    problems, rows = [], []
    options = spec if isinstance(spec, dict) else {}
    if options.get("scale", scale) != scale:
        problems.append(f"drawn at 1:{scale}, the job asked for 1:{options['scale']}")
    paper, paper_asked = info.get("paper"), options.get("paper", "auto")
    if paper_asked not in ("auto", paper):
        problems.append(f"drawn on {paper}, the job asked for {paper_asked}")
    unit_mm = uu.calculate_unit_scale(ifc) * 1000.0
    solids_ = {}

    def solid(el):
        if el.id() not in solids_:
            try:
                solids_[el.id()] = shape_mm(el)
            except Exception:
                solids_[el.id()] = (None, None)
        return solids_[el.id()]

    def shape(el):
        return solid(el)[0]

    def axes(group):
        m = np.array(json.loads(group.getAttribute("ifc:plane")))
        return m[:3, 0], m[:3, 1]

    drawn = [p for p in ifc.by_type("IfcProduct") if p.Representation and p.is_a() not in NOT_LOADED]
    sheet, layout = folder / "drawings.png", folder / "sheet_layout.json"
    gray, boxes = None, {}
    if sheet.is_file():
        import bpy
        img = bpy.data.images.load(str(sheet))
        iw, ih = img.size
        gray = np.array(img.pixels[:]).reshape(ih, iw, -1)[::-1, :, :3].mean(2)  # rows from the top
        if layout.is_file():
            at = json.loads(layout.read_text(encoding="utf-8"))
            boxes = {f_: np.array(bx) * iw / at["sheet_px"][0] for f_, bx in at["views"].items()}
    north = dc.model_north(ifc)  # read here from the model, not from what the drawings recorded
    swings = {}  # door GlobalId -> operation type, for the doors the job asked to swing
    for (f, fill), rec in zip(swing_jobs(), native.get("door_swings", [])):
        swings[rec["guid"]] = fill["operation_type"]
    # expected views
    if "plans" in wanted:
        storeys = [st for st in ifc.by_type("IfcBuildingStorey")
                   if any(e.Representation for e in ue.get_decomposition(st) if e.is_a("IfcElement"))]
        have = {x["storey"] for x in views if x["kind"] == "plan"}
        problems += [f"no plan for storey {st.Name!r}" for st in storeys if st.GlobalId not in have]
    if "elevations" in wanted:
        names = [x["name"] for x in views if x["kind"] == "elevation"]
        expected = [dc.compass_name(d, north)[0] + " elevation" for d in ((0, 1), (1, 0), (0, -1), (-1, 0))]
        problems += [f"no {n}" for n in expected if n not in names]
        if len(names) != len(set(names)):
            problems.append(f"elevations share a name: {sorted(names)}")
    if "sections" in wanted and not any(x["kind"] == "section" for x in views):
        problems.append("no section")

    project, pages_mm = ifc.by_type("IfcProject")[0], []

    def titled(root, view, sheet_no, scaled=True, on=None):
        said = {"project": getattr(project, "LongName", None) or project.Name, **options.get("title_block", {}),
                "sheet": f"{sheet_no} of {len(views)}", **({"scale": f"1:{scale}"} if scaled else {})}
        wrong = dc.sheet_problems(root, on or (None if paper == "fit" else paper)) + dc.title_problems(root, {k: x for k, x in said.items() if x})
        names = [t.firstChild.data for t in root.getElementsByTagName("text") if t.getAttribute("class") == "t1" and t.firstChild]
        if names != [view["name"]]:
            wrong.append(f"titled {names}, recorded as {view['name']!r}")
        if not options.get("title_block", {}).get("date") and not re.fullmatch(r"\d{4}-\d\d-\d\d", dc.title_fields(root).get("date", "")):
            wrong.append("the title block has no date")
        pages_mm.append(dc.sheet_mm(root))
        return [f"{view['name']}: {p_}" for p_ in wrong]

    def pixel(root, file):
        """A paper point of a sheet -> its pixel on the rendered picture, or None."""
        if gray is None or file not in boxes:
            return None
        vx, vy, vw, _ = (float(t) for t in root.getAttribute("viewBox").split())
        left, top, wide, _ = boxes[file]
        return lambda q: (left + (q[0] - vx) * wide / vw, top + (q[1] - vy) * wide / vw)

    sheets.update(pixel=pixel, gray=gray, views=[], plans=[], schedules=[], isometrics=[], lists=[], scale=scale, expected=options.get("schedule", "plans" in wanted))
    for sheet_no, view in enumerate(views, 1):
        doc = minidom.parse(str(folder / view["file"]))
        if view["kind"] == "schedule":  # a table: c_schedule compares it with the model
            problems += titled(doc.documentElement, view, sheet_no, scaled=False)
            sheets["schedules"].append(doc.documentElement)
            rows.append({"view": view["name"], "file": view["file"]})
            continue
        if view["kind"] == "equipment":  # a table: c_equipment_names compares it with the model
            problems += titled(doc.documentElement, view, sheet_no, scaled=False)
            sheets["lists"].append(doc.documentElement)
            rows.append({"view": view["name"], "file": view["file"]})
            continue
        if view["kind"] == "isometric":  # not to scale: c_isometrics compares it with its line
            named = view.get("paper")
            problems += titled(doc.documentElement, view, sheet_no, scaled=False, on=named)
            if paper_asked in ("A4", "A3", "A2", "A1", "A0") and int(named[1]) > int(paper_asked[1]):
                problems.append(f"{view['name']} is on {named}, smaller than the {paper_asked} the job asked for")
            sheets["isometrics"].append({"name": view["name"], "line": view["line"], "root": doc.documentElement, "px": pixel(doc.documentElement, view["file"])})
            rows.append({"view": view["name"], "file": view["file"], "paper": named})
            continue
        tops = [g for g in doc.documentElement.childNodes if g.nodeType == 1 and g.tagName == "g"
                and g.getAttribute("class") in ("IfcBuildingStorey", "section")]
        if len(tops) != 1:
            problems.append(f"{view['file']} holds {len(tops)} views, expected 1")
            continue
        group = tops[0]
        problems += titled(doc.documentElement, view, sheet_no)
        if view["kind"] == "plan" and group.getAttribute("ifc:guid") != view["storey"]:
            problems.append(f"{view['file']}: drawn for storey {group.getAttribute('ifc:guid')}, recorded {view['storey']}")
        u, w = axes(group)
        plane = np.array(json.loads(group.getAttribute("ifc:plane")))
        row = {"view": view["name"], "file": view["file"]}
        if view["kind"] == "plan" and plane[2, 3] * 1000 <= placement_mm(ifc.by_guid(view["storey"]))[2, 3] + 1:
            problems.append(f"{view['name']}: cut {plane[2, 3]:.2f} m up, not above its own floor: it shows another one")
        if view["kind"] == "section":
            walls = [solid(e)[0] for e in ifc.by_type("IfcWall") if e.Representation and solid(e)[0] is not None and len(solid(e)[0])]
            if walls and not dc.through(plane, np.min([v.min(0) for v in walls], 0), np.max([v.max(0) for v in walls], 0)):
                problems.append(f"{view['name']}: it is cut beside the building, not through it")
        a, b, pieces = None, None, {}
        if view["kind"] == "plan":
            plan_height[view["storey"]] = plane[2, 3] * 1000
        if view["kind"] in ("plan", "section"):
            fits = []
            for g in group.getElementsByTagName("g"):
                guid = g.getAttribute("ifc:guid")
                if not guid or not g.getAttribute("class").startswith(FITTED):
                    continue
                el = ifc.by_guid(guid)
                paths = [p.getAttribute("d") for p in g.getElementsByTagName("path")]
                pts = [q for d in paths for q in dc.path_vertices(d)]
                verts, faces = solid(el)
                part = dc.cut(verts, faces, plane[:3, 3] * 1000, plane[:3, 2], u, w) if pts and verts is not None else None
                if part is None:  # drawn, but this view's plane doesn't cut it
                    continue
                (u0, w0), (u1, w1) = part["lo"] / scale, part["hi"] / scale  # paper mm, before the view's offset
                if el.is_a("IfcWall") or el.is_a("IfcColumn"):
                    pieces[guid] = part["ends"]
                pts = np.array(pts)
                fits.append((el, pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max(), u0, u1, w0, w1))
                want, got = part["area"] / scale ** 2, dc.drawn_area(paths)
                if abs(got - want) > max(0.02 * want, 0.5):  # mm2 of paper
                    problems.append(f"{view['name']}: {el.is_a()}/{el.Name} is drawn with the wrong outline ({got:.1f} mm² of "
                                    f"paper, its cut is {want:.1f})")
            def cut_here(el):
                return solid(el)[0] is not None and dc.cut(*solid(el), plane[:3, 3] * 1000, plane[:3, 2], u, w) is not None
            if not fits and view["kind"] == "section" and not any(cut_here(e) for c in FITTED for e in ifc.by_type(c)):
                # it runs between everything, as in a grid of columns: compare what stands beyond it instead
                beyond = [v for e in ifc.by_type("IfcElement") if not e.is_a("IfcFeatureElement") for v in [solid(e)[0]]
                          if v is not None and ((v - plane[:3, 3] * 1000) @ plane[:3, 2]).max() < 0]
                shown = np.array([q for p_ in group.getElementsByTagName("path") for q in dc.path_vertices(p_.getAttribute("d"))])
                if not beyond or not len(shown):
                    problems.append(f"{view['name']}: nothing to check")
                else:
                    flat = np.concatenate(beyond)
                    flat = np.stack([flat @ u, flat @ w], 1)
                    err = float(np.abs(np.ptp(shown, axis=0) * scale - np.ptp(flat, axis=0)).max())
                    row.update(checked=0, beyond=len(beyond), size_err_mm=round(err, 1))
                    if err > DRAW_TOL * scale:
                        problems.append(f"{view['name']}: drawn extent differs from the model by {err:.0f} mm")
                    a, b = float(shown[:, 0].min() - flat[:, 0].min() / scale), float(shown[:, 1].max() + flat[:, 1].min() / scale)
            elif not fits:
                problems.append(f"{view['name']}: no cut wall, column or slab to check")
            else:
                a = float(np.median([f[1] - f[5] for f in fits]))  # paper x = a + u/scale
                b = float(np.median([f[2] + f[8] for f in fits]))  # paper y = b - w/scale (y runs down the page)
                exact, outside = 0, []
                for el, x0, y0, x1, y1, u0, u1, w0, w1 in fits:
                    ex0, ex1, ey0, ey1 = a + u0, a + u1, b - w1, b - w0
                    err = max(abs(x0 - ex0), abs(x1 - ex1), abs(y0 - ey0), abs(y1 - ey1))
                    exact += err <= DRAW_TOL
                    if x0 < ex0 - DRAW_TOL or x1 > ex1 + DRAW_TOL or y0 < ey0 - DRAW_TOL or y1 > ey1 + DRAW_TOL:
                        outside.append(f"{el.is_a()}/{el.Name} off by {err * scale:.0f} mm")
                lo = np.array([[f[1], f[2]] for f in fits]).min(0)
                hi = np.array([[f[3], f[4]] for f in fits]).max(0)
                elo = np.array([[a + f[5], b - f[8]] for f in fits]).min(0)
                ehi = np.array([[a + f[6], b - f[7]] for f in fits]).max(0)
                span_err = float(np.abs(np.concatenate([lo - elo, hi - ehi])).max())
                row.update(checked=len(fits), exact=exact, span_err_mm=round(span_err * scale, 1))
                if outside:
                    problems.append(f"{view['name']}: " + "; ".join(outside[:5]))
                if span_err > DRAW_TOL:
                    problems.append(f"{view['name']}: drawn extent differs from the model by {span_err * scale:.0f} mm")
            if view["kind"] == "plan":
                arrow_problems, arrows = dc.north_arrows(doc.documentElement, u, w, north)
                problems += [f"{view['name']}: {p_}" for p_ in arrow_problems]
                if arrows:
                    row["north_arrow"] = arrows
                st = ifc.by_guid(view["storey"])
                doors = [d for d in ue.get_decomposition(st) if d.GlobalId in swings]
                if doors and a is not None:
                    point, direction = dc.to_paper(u, w, scale, a, b)
                    found = []
                    for d in doors:
                        groups = [g for g in group.getElementsByTagName("g") if g.getAttribute("ifc:guid") == d.GlobalId]
                        pts = [q for g in groups for p_ in g.getElementsByTagName("path")
                               for q in dc.path_vertices(p_.getAttribute("d"))]
                        local = shape_mm(d, world=False)[0]
                        hinge, close_dir, open_dir, radius = dc.door_swing(local.min(0), local.max(0), placement_mm(d),
                                                                            swings[d.GlobalId])
                        ok, info_ = dc.swing_match(pts, point(hinge), direction(close_dir), direction(open_dir),
                                                   radius / scale, SWING_TOL)
                        ink = None
                        if gray is not None and view["file"] in boxes:
                            vx, vy, vw, _ = (float(t) for t in doc.documentElement.getAttribute("viewBox").split())
                            left, top, wide, _ = boxes[view["file"]]
                            k = wide / vw
                            ink = dc.swing_ink(gray, lambda p_: (left + (p_[0] - vx) * k, top + (p_[1] - vy) * k),
                                               point(hinge), direction(close_dir), direction(open_dir), radius / scale)
                            if ink is not None and ink < 0.7:
                                problems.append(f"{view['name']}: door {d.Name!r}: its swing is in the drawing file but "
                                                f"not visible on the rendered sheet ({ink:.0%} of it shows)")
                        found.append({"door": d.Name, "ok": ok, "visible": None if ink is None else round(ink, 2), **info_})
                        if not ok:
                            problems.append(f"{view['name']}: door {d.Name!r} has no {swings[d.GlobalId]} swing at its "
                                            f"hinge ({info_['points_on_swing']} points on it, tip "
                                            f"{'found' if info_['tip_found'] else 'missing'})")
                    row["door_swings"] = found
                elif doors:
                    problems.append(f"{view['name']}: door swings not checked: no plan position to measure from")
                z = up.get_local_placement(st.ObjectPlacement)[2][3] * unit_mm
                tagged = {g.getAttribute("ifc:guid") for g in group.getElementsByTagName("g")}
                next_up = min((t for t in (placement_mm(o)[2, 3] for o in ifc.by_type("IfcBuildingStorey")) if t > z + 1), default=1e12)
                astray = [d.Name or d.GlobalId for d in ifc.by_type("IfcDoor") if d.GlobalId in tagged and shape(d) is not None
                          and (shape(d)[:, 2].max() <= z + 1 or shape(d)[:, 2].min() >= next_up - 1)]
                if astray:
                    problems.append(f"{view['name']}: shows doors of another storey: {', '.join(astray[:8])}")
                missing = []
                for el in ue.get_decomposition(st):
                    if el.is_a() in NOT_LOADED or not el.Representation or not el.is_a().startswith(DRAWN_IN_PLAN):
                        continue
                    verts = shape(el)
                    if verts is not None and verts[:, 2].min() <= z + 500 and verts[:, 2].max() >= z + 2000 and el.GlobalId not in tagged:
                        missing.append(f"{el.is_a()}/{el.Name}")
                if missing:
                    problems.append(f"{view['name']}: not drawn: " + ", ".join(missing[:8]))
                areas = []
                for g in group.getElementsByTagName("g"):
                    if g.getAttribute("class") != "IfcSpace" or not g.getElementsByTagName("text"):
                        continue
                    label = " ".join(t.toxml() for t in g.getElementsByTagName("tspan"))
                    m = re.search(r">([\d.]+)\s*m(?:²|&#178;|<)", label)
                    verts, tri = shape_mm(ifc.by_guid(g.getAttribute("ifc:guid")))
                    a_, b_, c_ = verts[tri[:, 0]], verts[tri[:, 1]], verts[tri[:, 2]]
                    nz = np.cross(b_ - a_, c_ - a_)[:, 2] / 2
                    footprint = float(nz[nz > 0].sum()) / 1e6
                    printed = float(m.group(1)) if m else None
                    good = printed is not None and abs(printed - footprint) <= 0.01 + 0.001 * footprint
                    areas.append({"space": g.getAttribute("ifc:name"), "printed_m2": printed, "model_m2": round(footprint, 3), "ok": good})
                    if not good:
                        problems.append(f"{view['name']}: space {g.getAttribute('ifc:name')} label says {printed} m², model {footprint:.2f} m²")
                if areas:
                    row["space_areas"] = areas
        else:  # elevation: no per-element groups; the whole drawing must be the model's size seen from that side
            back = np.array(json.loads(group.getAttribute("ifc:plane")))[:3, 2]  # view axis, pointing back at the camera
            # named from where its camera stands, measured against the model's own TrueNorth (+Y without one)
            face, facing = dc.compass_name(back[:2], north)
            row["camera_side_ok"] = bool(abs(back[2]) < 0.01 and view["name"] == f"{face} elevation")
            row["facing_deg"] = round(facing, 2)
            if not row["camera_side_ok"]:
                problems.append(f"{view['name']}: its camera stands on the {face.lower()} side (axis "
                                f"{back.round(2).tolist()}, bearing {facing:.0f} degrees)")
            pts = []
            for p in group.getElementsByTagName("path"):
                pts += dr.path_points(p.getAttribute("d")) or []
            allv = np.concatenate([x for x in (shape(e) for e in drawn) if x is not None])
            pts = np.array(pts)
            got = pts.max(0) - pts.min(0)
            want = np.array([np.ptp(allv @ u), np.ptp(allv @ w)]) / scale
            err = float(np.abs(got - want).max())
            row.update(paper_mm=[round(x, 1) for x in got], model_mm=[round(x * scale) for x in want], size_err_mm=round(err * scale, 1))
            if err > 2 * DRAW_TOL:
                problems.append(f"{view['name']}: drawn {got[0] * scale:.0f} x {got[1] * scale:.0f} mm, model {want[0] * scale:.0f} x {want[1] * scale:.0f} mm")
            a, b = float(pts[:, 0].min() - (allv @ u).min() / scale), float(pts[:, 1].max() + (allv @ w).min() / scale)
        if a is not None:
            sheets["views"].append({"name": view["name"], "kind": view["kind"], "group": group, "px": pixel(doc.documentElement, view["file"]), "plane": plane,
                                    "place": lambda q, a=a, b=b: np.array([a + q[0] / scale, b - q[1] / scale]),
                                    "back": lambda p_, a=a, b=b: np.stack([(p_[..., 0] - a) * scale, (b - p_[..., 1]) * scale], -1)})
        if view["kind"] == "plan" and a is not None:
            sheets["plans"].append({"name": view["name"], "storey": view["storey"], "root": doc.documentElement, "group": group,
                                    "px": pixel(doc.documentElement, view["file"]), "cut": plane[2, 3] * 1000,
                                    "place": lambda q, a=a, b=b, u=u, w=w: np.array([a + q @ u / scale, b - q @ w / scale])})
        if options.get("dimensions", True) and a is not None:
            shown = np.array([q for p_ in group.getElementsByTagName("path") for q in dc.path_vertices(p_.getAttribute("d"))])
            heights, across = ((b - shown[:, 1].max()) * scale, (b - shown[:, 1].min()) * scale), None
            if view["kind"] == "elevation":
                flat = [shape(e) @ u for e in ifc.by_type("IfcWall") if e.Representation and shape(e) is not None] or [allv @ u]
                across = (min(x.min() for x in flat), max(x.max() for x in flat))
            elif view["kind"] == "section" and not any(ifc.by_guid(g_).is_a("IfcWall") for g_ in pieces):
                across = ((shown[:, 0].min() - a) * scale, (shown[:, 0].max() - a) * scale)
            px = None
            if gray is not None and view["file"] in boxes:
                vx, vy, vw, _ = (float(t) for t in doc.documentElement.getAttribute("viewBox").split())
                left, top, wide, _ = boxes[view["file"]]
                def px(q, k=wide / vw, vx=vx, vy=vy, left=left, top=top): return left + (q[0] - vx) * k, top + (q[1] - vy) * k
            holes_cut = []
            for guid in pieces if view["kind"] == "plan" else ():
                for rel in getattr(ifc.by_guid(guid), "HasOpenings", None) or ():
                    verts, faces = solid(rel.RelatedOpeningElement)
                    part = None if verts is None else dc.cut(verts, faces, plane[:3, 3] * 1000, plane[:3, 2], u, w)
                    if part is not None:
                        inside = [r.RelatedBuildingElement for r in rel.RelatedOpeningElement.HasFillings]
                        holes_cut.append(((inside[0] if inside else rel.RelatedOpeningElement).Name or "an opening", guid, part["ends"]))
            count, rooms, wrong = sheet_dimensions(doc.documentElement, view["kind"], view["storey"], pieces, (*heights, across),
                                            lambda q, a=a, b=b: (a + q[0] / scale, b - q[1] / scale), solid, gray if px else None, px, scale, holes_cut, dc.drawn_lines(group))
            row["dimensions"] = count
            if rooms is not None:
                row["rooms"] = rooms
            problems += [f"{view['name']}: {p_}" for p_ in wrong]
        rows.append(row)

    render_err = folder / "render_error.json"
    if render_err.is_file():
        problems.append("rendering: " + json.loads(render_err.read_text(encoding="utf-8"))["error"])
    pdf = folder / "drawings.pdf"
    rendered = {}
    if gray is not None:
        ink = float((gray < 0.6).mean())
        rendered["sheet_px"] = [gray.shape[1], gray.shape[0]]
        rendered["sheet_ink"] = round(ink, 4)
        if ink < 0.002:
            problems.append("drawings.png is blank")
    else:
        problems.append("no drawings.png")
    if pdf.is_file():
        pages = len(re.findall(rb"/Type\s*/Page(?![s\w])", pdf.read_bytes()))
        rendered["pdf_pages"] = pages
        if pages != len(views):
            problems.append(f"drawings.pdf has {pages} pages for {len(views)} views")
        printed = dc.pdf_pages_mm(pdf.read_bytes())
        if len(printed) == len(pages_mm) and any(abs(p_ - q) > 0.6 for a_, b_ in zip(printed, pages_mm) for p_, q in zip(a_, b_)):
            problems.append(f"drawings.pdf pages are {[tuple(round(x) for x in p_) for p_ in printed][:3]} mm, the sheets {pages_mm[:3]}")
        rendered["pdf_page_mm"] = [round(x) for x in printed[0]] if printed else None
    else:
        problems.append("no drawings.pdf")
    return not problems and bool(views), {"scale": f"1:{scale}", "paper": paper, "views": len(views), "problems": problems[:12],
                                          "rendered": rendered, "rows": rows}


sheets = {}  # what c_drawings read, for c_schedule


def c_schedule():
    """The door and window schedule against the model: every door and window listed once under a mark with its measured size,
    sill and storey, the sheet saying what schedule.csv says, and the same mark in a tag beside each one on the plans."""
    import drawcheck as dc
    import pipeplancheck as pk
    import schedulecheck as sd
    els = {}
    for cls, kind in (("IfcDoor", "door"), ("IfcWindow", "window")):
        for el in ifc.by_type(cls):
            if el.Representation and len(shape_mm(el, world=False)[0]):
                els[el.GlobalId] = (kind, el)
    listed_at, wanted = folder / "schedule.csv", bool(sheets["expected"] and els)
    if not wanted:
        extra = bool(sheets["schedules"] or listed_at.is_file())
        return not extra, {"doors_and_windows": len(els), "problems": ["there is a schedule, but nothing to list"] if extra else []}
    if not sheets["schedules"] or not listed_at.is_file():
        return False, {"doors_and_windows": len(els), "problems": ["no schedule sheet" if listed_at.is_file() else "no schedule.csv"]}
    import ifcopenshell.util.unit as uu
    unit_mm, own, model, corners, spans = uu.calculate_unit_scale(ifc) * 1000.0, own_ids(), {}, {}, {}
    for guid, (kind, el) in els.items():
        (lo, hi), at = (f(shape_mm(el, world=False)[0], axis=0) for f in (np.min, np.max)), placement_mm(el)
        host = next((v_.RelatingBuildingElement for r in el.FillsVoids for v_ in r.RelatingOpeningElement.VoidsElements), None)
        sizes = [(hi[0] - lo[0], hi[1] - lo[1] if host and host.is_a("IfcSlab") else hi[2] - lo[2])]  # in a roof it lies on its back
        if own is not None and el.id() not in own and el.OverallWidth and el.OverallHeight:
            sizes.insert(0, (el.OverallWidth * unit_mm, el.OverallHeight * unit_mm))  # an imported one may have casings
        st = storey_of(el) or (storey_of(host) if host else None)
        world = shape_mm(el)[0]
        spans[guid] = (world[:, 2].min(), world[:, 2].max())
        model[guid] = {"kind": kind, "sizes": sizes, "sill": spans[guid][0] - (placement_mm(st)[2, 3] if st else 0),
                       "storey": (st.Name or "Storey") if st else "-", "storey_guid": st.GlobalId if st else None,
                       "in_wall": bool(host and host.is_a("IfcWall"))}
        corners[guid] = [at[:3, :3] @ [x, y, lo[2]] + at[:3, 3] for x, y in ((lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]))]
    listed = sd.read_csv(listed_at)
    problems = sd.schedule_problems(sd.printed(sheets["schedules"]), listed, model)
    marks, count = {g: m for m, r in listed.items() for g in r["guids"]}, 0
    for plan in sheets["plans"] if sheets["scale"] <= 200 else ():  # no room for tags at a smaller scale
        drawn = {g.getAttribute("ifc:guid") for g in plan["group"].getElementsByTagName("g") if g.getElementsByTagName("path")}
        here = {g: (marks.get(g, "?"), np.array([plan["place"](c) for c in corners[g]])) for g, m in model.items()
                if g in drawn or m["storey_guid"] == plan["storey"] and m["in_wall"]}
        found = sd.tags(plan["root"])
        wrong, _ = sd.tag_problems(found, here, [d["box"] for d in dc.dims(plan["root"])] + dc.room_labels(plan["group"])
                                      + [t["box"] for k in ("pipe", "valve", "height", "equipment") for t in pk.labels(plan["root"], k)])
        count += len(found)
        faint = [t["mark"] for t in found if plan["px"] and sd.ring_ink(sheets["gray"], plan["px"], t) < (0.4 if t["high"] else 0.8)]
        if faint:
            wrong.append(f"the tags {', '.join(faint[:6])} are in the file but not visible on the rendered sheet")
        problems += [f"{plan['name']}: {p_}" for p_ in wrong]
    return not problems, {"doors_and_windows": len(model), "marks": len(listed), "tags": count, "sheets": len(sheets["schedules"]),
                          "problems": problems[:12]}


def c_ids():
    import ifctester.ids
    spec = ifctester.ids.open(str(folder / "inputs" / f"{v['ids']}.ids"))
    spec.validate(ifc)
    failed = [s.name for s in spec.specifications if not s.status]
    return not failed, {"specifications": len(spec.specifications), "failed": failed[:10]}


_scene = {}


def scene():
    """Every solid element once: {"tree": for clearance queries, "mesh": {id: (world verts mm, faces)}}."""
    if not _scene:
        import multiprocessing
        els = [e for e in ifc.by_type("IfcElement") if e.Representation and e.is_a() not in NOT_LOADED
               and not e.is_a("IfcFeatureElement")]
        tree, meshes = ifcopenshell.geom.tree(backend="opencascade.trianglebvh"), {}
        if els:
            it = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), ifc, multiprocessing.cpu_count(), include=els)
            if it.initialize():
                while True:
                    sh = it.get()
                    tree.add_element(sh)
                    m = np.array(sh.transformation.matrix).reshape(4, 4).T
                    local = np.array(sh.geometry.verts).reshape(-1, 3)
                    if len(local):
                        meshes[sh.id] = ((local @ m[:3, :3].T + m[:3, 3]) * 1000, np.array(sh.geometry.faces).reshape(-1, 3))
                    if not it.next():
                        break
        _scene.update(tree=tree, mesh=meshes, elements=[e for e in els if e.id() in meshes])
    return _scene


def storey_of(el):
    c = ue.get_container(el)
    while c is not None and not c.is_a("IfcBuildingStorey"):
        c = ue.get_aggregate(c)
    return c


def own_ids():
    """Entity ids of what this job made or moved (everything, for a new model)."""
    if job["document_type"] != "ifc_edit":
        return None
    base = ifcopenshell.open(str(folder / "inputs" / f"{job['features'][0]['dependency']}.ifc"))
    before = {e.GlobalId for e in base.by_type("IfcRoot")}
    own = {e.id() for e in ifc.by_type("IfcElement") if e.GlobalId not in before}
    for f in job["features"]:
        if f["op"] == "place":
            try:
                own.add(res.element(f["element"]).id())
            except ValueError:
                pass  # placed something that a later feature removed
    return own | moved_ids


def of_kind(op):
    """The job's features of this op; "curved_wall" is a wall with through_mm."""
    return [f for f in job["features"] if f["op"] == op or (op == "curved_wall" and f["op"] == "wall" and "through_mm" in f)]


def built(op):
    """(feature, element) for every feature of this op, in job order."""
    want, got = of_kind(op), native.get("built", {}).get(op, [])
    if len(want) != len(got):
        raise ValueError(f"the job has {len(want)} {op} feature(s), the worker recorded {len(got)}")
    return [(f, ifc.by_guid(g)) for f, g in zip(want, got)]


def numbers(f, field):
    """A feature's list of parts (landings, wings) with its *_mm values worked out and named without the unit."""
    return [{k.removesuffix("_mm"): float(res.value(x)) if k.endswith("_mm") or k == "after" else x for k, x in p.items()}
            for p in f.get(field, [])]


def value(f, key, default=0.0):
    return float(res.value(f[key])) if key in f else float(default)


def frame(f, at, turn):
    """World mm -> the feature's own axes, worked out from the job: origin at `at` on its storey + base_mm."""
    x, y = (float(res.value(c)) for c in f[at])
    a = np.radians(value(f, turn))
    turned = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    origin = np.array([x, y, placement_mm(res.element(f["container"]))[2, 3] + value(f, "base_mm")])
    return lambda verts: (verts - origin) @ turned


def solids(el, local, without=()):
    """All of an element's parts (but those) as one mesh in its own axes, and their entity ids."""
    parts = [p for p in (ue.get_parts(el) or [el]) if p.id() in scene()["mesh"] and p.GlobalId not in without]
    vs, fs, n = [], [], 0
    for p in parts:
        verts, tri = scene()["mesh"][p.id()]
        vs.append(local(verts))
        fs.append(tri + n)
        n += len(verts)
    return np.vstack(vs), np.vstack(fs), {p.id() for p in parts}


def c_stairs():
    """Each stair as the job describes it: every step's and landing's height, length and width, clear headroom over every
    one of them (the stair's own upper flights count too). Hard-to-walk proportions and a top with no floor are warnings."""
    import elementcheck as ec
    rows, problems, warnings = [], [], []
    for f, el in built("stair"):
        name, height, width, going = f["name"], value(f, "height_mm"), value(f, "width_mm"), value(f, "going_mm", 280)
        turn, aside = frame(f, "start_mm", "direction_deg"), {"left": width / 2, "right": -width / 2}.get(f.get("align"), 0.0)
        def local(verts, turn=turn, aside=aside): return turn(verts) - [0, aside, 0]
        verts, tri, own = solids(el, local)
        flights = [p for p in ue.get_parts(el) if p.is_a("IfcStairFlight")]
        said = [getattr(p, "NumberOfRisers", None) or getattr(p, "NumberOfRiser", None) or 0 for p in flights]
        risers, landings = sum(said), numbers(f, "landings")
        asked = int(value(f, "risers")) if "risers" in f else int(np.ceil(height / 180 - 1e-9))
        if risers != asked:
            problems.append(f"{name}: the model says {risers} risers, expected {asked}")
        if landings:
            m = ec.stair_walk(verts, tri, asked, height, going, width, landings)
            marks = [0, *(int(p["after"]) for p in landings), asked]
            if sorted(said) != sorted(b - a for a, b in zip(marks, marks[1:])):
                problems.append(f"{name}: the model says its flights have {said} risers")
        else:
            m = ec.stair(verts, tri, asked, height, going, width)
        problems += [f"{name}: {p}" for p in m.pop("problems")]
        points, others = ec.stair_points(asked, height, going, width, landings), {}
        lo_x, hi_x = min(p["x"] for p in points) - 100, max(p["x"] for p in points) + 100
        lo_y, hi_y = min(p["y"] for p in points) - 100, max(p["y"] for p in points) + 100
        for e in scene()["elements"]:
            if e.id() not in own and not e.is_a("IfcRailing"):  # its own rails are beside the treads, not over them
                w = local(scene()["mesh"][e.id()][0])
                lo, hi = w.min(0), w.max(0)
                if hi[0] > lo_x and lo[0] < hi_x and hi[1] > lo_y and lo[1] < hi_y and hi[2] > 1:
                    others[e.Name or e.GlobalId] = (w, scene()["mesh"][e.id()][1])
        over = {**others, f"{name} itself": (verts, tri)} if landings else others
        room, least = ec.headroom_at(points, over), value(f, "min_headroom_mm", 2000)
        low = ec.too_low(room, least)
        room.pop("by_tread")
        if low:
            along = "" if landings else f" ({(low[0] - 1) * going:.0f} to {low[1] * going:.0f} mm along the stair)"
            problems.append(f"{name}: less than {least:.0f} mm of headroom over treads {low[0]} to {low[1]} of {asked - 1}"
                            f"{along}; the least is {room['min_mm']:.0f} mm, under {room['over']!r}: "
                            + ("move the landings or make the stair longer" if room["over"] == f"{name} itself" else
                               "open it there with slab_opening, or move the stair"))
        _, _, end, way = ec.stair_path(asked, going, width, landings)
        last = {}  # what is around the top, in the last flight's own axes
        for k, (w, faces) in others.items():
            q = (w[:, 0] + 1j * w[:, 1] - end) / way
            last[k] = (np.stack([q.real, q.imag, w[:, 2]], 1), faces)
        floor = ec.arrives(0.0, height, width, last)
        if floor is None:
            ends = f"{end.real:.0f} mm along" if not landings else f"{end.real:.0f} mm along and {end.imag:.0f} mm to the left of its start"
            warnings.append(f"{name}: no floor level with the top of the stair just past its end ({height:.0f} mm up, {ends})")
        warnings += [f"{name}: {w}" for w in ec.comfort(height / asked, going)]
        rows.append({"stair": name, "risers": risers, **m, **({"landings": len(landings)} if landings else {
            "length_mm": round((asked - 1) * going, 1)}), "headroom": room, "arrives_at": floor})
    return not problems, {"stairs": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def ramp_asked(f):
    """What a ramp feature asks for, as rampcheck takes it, and world mm -> the axes of its first run."""
    import rampcheck as rp
    asked = {"height": value(f, "height_mm"), "width": value(f, "width_mm"), "slope": value(f, "slope_1_in", 12), "landings": numbers(f, "landings") if "landings" in f else None,
             "thickness": value(f, "thickness_mm") if "thickness_mm" in f else None, "top": value(f, "top_landing_mm")}
    if "end_mm" in f:
        end = rp.path(**asked)[2]
        turn, off = frame(f, "end_mm", "direction_deg"), np.array([end.real, end.imag, 0])
    else:
        turn, off = frame(f, "start_mm", "direction_deg"), np.array([0, -{"left": asked["width"] / 2, "right": -asked["width"] / 2}.get(f.get("align"), 0.0), 0])
    return asked, lambda verts: turn(verts) + off


def c_ramps():
    """Each ramp as the job describes it: the slope, width and thickness of every run, every landing's height and size, and clear
    headroom over all of it. A ramp that is hard with a wheelchair, or whose top meets no floor or only part of its door, is a warning."""
    import elementcheck as ec
    import rampcheck as rp
    rows, problems, warnings = [], [], []
    rails = {}
    for f, el in built("railing"):
        if "on" in f:
            rails.setdefault(res.element(f["on"]).GlobalId, set()).add(f["side"])
    for f, el in built("ramp"):
        name, (asked, local) = f["name"], ramp_asked(f)
        verts, tri, own = solids(el, local)
        m = rp.walk(verts, tri, **asked)
        parts = ue.get_parts(el)
        if sum(p.is_a("IfcRampFlight") for p in parts) != m["runs"] or sum(p.is_a("IfcSlab") and p.PredefinedType == "LANDING" for p in parts) != m["landings"]:
            m["problems"].append(f"the model doesn't hold {m['runs']} run(s) and {m['landings']} landing(s)")
        problems += [f"{name}: {p}" for p in m.pop("problems")]
        for p in (p for p in parts if p.is_a("IfcRampFlight") and job["outputs"].get("quantities") is True):
            stored = quantities_si(ifc, p).get("Qto_RampFlightBaseQuantities", {})
            for k, x in rp.sizes(*scene()["mesh"][p.id()]).items():
                if k not in stored or abs(stored[k][0] - x) > 0.002 * x:
                    problems.append(f"{p.Name}: its {k} is {stored[k][0]:.3f} in the model, {x:.3f} measured" if k in stored else f"{p.Name}: the model doesn't say its {k}")
        points, others, doors, ifc_walls = rp.points(**asked), {}, {}, {}
        lo, hi = (np.array([g(p[k] for p in points) for k in "xy"]) for g in (min, max))
        for e in scene()["elements"]:
            if e.id() in own or e.is_a("IfcRailing") or e.is_a("IfcSpace"):
                continue
            w = local(scene()["mesh"][e.id()][0])
            if np.all(w.max(0)[:2] > lo - 900) and np.all(w.min(0)[:2] < hi + 900):
                called = f"{e.Name or e.is_a()} ({e.GlobalId})" if (e.Name or e.is_a()) in {**others, **doors} else e.Name or e.is_a()
                (doors if e.is_a("IfcDoor") else others)[called] = (w, scene()["mesh"][e.id()][1])
                ifc_walls[called] = e.is_a("IfcWall")
        room, least = ec.headroom_at(points, {**{k: x for k, x in others.items() if x[0][:, 2].max() > 1}, f"{name} itself": (verts, tri)}), value(f, "min_headroom_mm", 2000)
        low = ec.too_low(room, least)
        room.pop("by_tread")
        if low:
            problems.append(f"{name}: less than {least:.0f} mm of headroom over {rp.part(low[0], m['runs'])}" + (f" to {rp.part(low[1], m['runs'])}" if low[1] != low[0] else "")
                            + (f"; {rp.part(room.pop('tread'), m['runs'])} runs into {room['over']!r}: move the ramp" if room["min_mm"] == 0 else
                               f"; the least is {room['min_mm']:.0f} mm, under {room['over']!r}"))
        room.pop("tread", None)
        to = rp.arrival(others, doors, **asked)
        if to["floor"] is None and to["door"] is None:
            warnings.append(f"{name}: no floor or door level with its top within 600 mm of it ({asked['height']:.0f} mm up)")
        elif to["floor"] is None:
            warnings.append(f"{name}: no floor behind {to['door']} is level with its top ({asked['height']:.0f} mm up)")
        closed = None if to["door"] else rp.blocked({k: x for k, x in others.items() if ifc_walls.get(k)}, **asked)
        if closed:
            warnings.append(f"{name}: it ends at {closed}, which has no door there")
        if to["door"] and to["in_front_mm"] < to["of_mm"] - 5:
            warnings.append(f"{name}: only {to['in_front_mm']} of the {to['of_mm']} mm of {to['door']} are in front of its top")
        warnings += [f"{name}: {w}" for w in rp.hard_going(**asked, rails=len(rails.get(el.GlobalId, ())))]
        rows.append({"ramp": name, **m, "headroom": room, "leads_to": to})
    return not problems, {"ramps": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def c_ramp_plans():
    """Ramps on the plans: every run on its own storey's plan has an arrow straight up its slope that says how steep it is, visibly."""
    import pipeplancheck as pk
    import rampcheck as rp
    runs = [e for e in [*ifc.by_type("IfcRampFlight"), *(r for r in ifc.by_type("IfcRamp") if r.Representation)] if e.id() in scene()["mesh"]]
    problems, rows = [], []
    for plan in sheets["plans"]:
        mine = {e.GlobalId: (e.Name or e.is_a(), scene()["mesh"][e.id()]) for e in runs if getattr(storey_of(e), "GlobalId", None) == plan["storey"] and sloping(scene()["mesh"][e.id()])}
        found = rp.arrows(plan["root"])
        wrong = rp.arrow_problems(found, mine, plan["place"], plan["cut"])
        if plan["px"]:
            wrong += [f"{mine[g][0]}: its arrow is in the file but not visible on the rendered sheet" for g, a in found.items() if g in mine
                      and pk.ink(sheets["gray"], plan["px"], [a["line"][0] + (a["line"][1] - a["line"][0]) * t for t in (*np.linspace(0.02, 0.2, 9), *np.linspace(0.8, 0.98, 9))]) < 0.6]
        rows.append({"view": plan["name"], "arrows": len(found)})
        problems += [f"{plan['name']}: {p_}" for p_ in wrong]
    return not problems, {"rows": rows, "problems": problems[:12], "found": len(problems)}


def sloping(mesh):
    """Does the top of this climb like a ramp's (between 1 in 125 and 1 in 3)?"""
    t = mesh[0][mesh[1]]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    tilt = np.hypot(n[:, 0], n[:, 1]) / np.maximum(n[:, 2], 1e-9)
    return bool(np.any((n[:, 2] > 1) & (tilt > 0.0081) & (tilt < 0.299)))


def c_columns():
    """Each column as the job describes it: where it stands, its height, its section and which way it is turned."""
    return members("column", lambda f: (frame(f, "at_mm", "rotation_z_deg"), value(f, "height_mm"), None))


def c_beams():
    """Each beam as the job describes it: its line, the height of its top, its section, and what its ends rest on (told, not
    judged: a cantilever's end is free)."""
    def where(f):
        a, b = (np.array([*(float(res.value(c)) for c in f[k]), 0.0]) for k in ("start_mm", "end_mm"))
        floor = placement_mm(res.element(f["container"]))[2, 3]
        a[2], b[2] = floor + value(f, "top_mm"), floor + value(f, "end_top_mm" if "end_top_mm" in f else "top_mm")
        flat, long = float(np.hypot(*(b - a)[:2])), float(np.linalg.norm(b - a))
        along = (b - a) / long
        left = np.array([-along[1], along[0], 0.0]) * long / flat
        up = np.cross(along, left)
        plumb = f.get("cut", "plumb" if f.get("kind") == "rafter" else "square") == "plumb"
        lean = float(b[2] - a[2]) / flat if plumb else 0.0
        return (lambda verts: (verts - a) @ np.stack([left, up, along], 1)), long, {
            "start": a, "along": along, "length": long, "lean": lean, "down": lambda deep: np.array([0, 0, -deep * long / flat]) if plumb else -up * deep}
    return members("beam", where)


def members(op, where):
    import framecheck as fc
    rows, problems, loose = [], [], []
    made = built(op)
    boxes = {i: (m[0].min(0), m[0].max(0)) for i, m in scene()["mesh"].items()} if op == "beam" else {}
    for f, el in made:
        verts, tri = scene()["mesh"][el.id()]
        said = f["profile"] if isinstance(f["profile"], str) else {k.removesuffix("_mm"): x if k == "shape" else float(res.value(x))
                                                                    for k, x in f["profile"].items()}
        local, long, line = where(f)
        depth = fc.expected(said)[1]
        m = fc.member(local(verts) + ([0, depth / 2, 0] if line else [0, 0, 0]), tri, said, long, line["lean"] if line else 0.0)
        kind = f.get("kind", op).upper()
        if not el.is_a({"RAFTER": "IfcMember", "BRACE": "IfcMember"}.get(kind, f"Ifc{op.capitalize()}")) or ue.get_predefined_type(el) != kind:
            m["problems"].append(f"is {el.is_a()} {ue.get_predefined_type(el)}, not a {kind.lower()}")
        if "material" in f and f["material"] not in [x.Name for x in ue.get_materials(el) if x]:
            m["problems"].append(f"isn't of {f['material']}")
        if job["outputs"].get("quantities"):
            stored = quantities_si(ifc, el).get(f"Qto_{el.is_a()[3:]}BaseQuantities", {}).get("Length")
            if stored and abs(stored[0] * 1000 - m["length_mm"]) > 1:
                m["problems"].append(f"its length is stored as {stored[0]:.3f} m, measured {m['length_mm'] / 1000:.3f} m")
        if line:
            lo, hi = (g(axis=0) for g in (verts.min, verts.max))
            near = {i: scene()["mesh"][i] for i, (a, b) in boxes.items()
                    if i != el.id() and np.all(a <= hi + 20) and np.all(b >= lo - 20)}
            held = [ifc.by_id(i).Name or ifc.by_id(i).is_a() if i is not None else None
                    for i in fc.ends({**line, "down": line["down"](depth), "width": fc.expected(said)[0], "depth": depth}, near)]
            m["rests_on"] = held
            loose += [f"{f['name']} ({end})" for end, h in zip(("start", "end"), held) if h is None]
        problems += [f"{f['name']} {p}" for p in m.pop("problems")]
        rows.append({op: f["name"], "profile": f["profile"], **m})
    return not problems, {f"{op}s": rows[:60], "checked": len(made), "problems": problems[:12], **({"free_ends": loose[:20]} if loose else {})}


def c_railings():
    """Each railing as the job describes it: its rail's height all along it, no wide gap, and every post and baluster
    standing on a step or a floor."""
    import railcheck as rl
    rows, problems = [], []
    stairs, ramps = ({el.GlobalId: f for f, el in built(k)} for k in ("stair", "ramp"))
    for f, el in built("railing"):
        verts, tri = scene()["mesh"][el.id()]
        rail, gap = value(f, "height_mm", 1000), value(f, "gap_mm", 100)
        if "on" in f and res.element(f["on"]).GlobalId in ramps:
            import rampcheck as rp
            asked, local = ramp_asked(ramps[res.element(f["on"]).GlobalId])
            m = rp.railing(local(verts), tri, f["side"], rail, gap, f.get("leave_top_landing_open", False), **asked)
        elif "on" in f:
            s = stairs[res.element(f["on"]).GlobalId]
            height, width = value(s, "height_mm"), value(s, "width_mm")
            risers = int(value(s, "risers")) if "risers" in s else int(np.ceil(height / 180 - 1e-9))
            aside = {"left": width / 2, "right": -width / 2}.get(s.get("align"), 0.0)
            m = rl.on_stair(frame(s, "start_mm", "direction_deg")(verts) - [0, aside, 0], tri, risers, height, value(s, "going_mm", 280),
                            width, numbers(s, "landings"), f["side"], rail, gap)
        else:
            floor = placement_mm(res.element(f["container"]))[2, 3] + value(f, "base_mm")
            path = [[float(res.value(c)) for c in p] for p in f["path_mm"]]
            m = rl.along_path(verts - [0, 0, floor], tri, path, f.get("closed", False), rail, gap)
            bare = rl.unsupported(verts, tri, {e.id(): scene()["mesh"][e.id()] for e in scene()["elements"] if e.id() != el.id()})
            if bare:
                m["problems"].append(f"{len(bare)} of its posts and balusters stand on nothing, the first at ({bare[0][0]}, {bare[0][1]}): "
                                     "move path_mm onto the floor, 50 mm or more from its edge")
        if job["outputs"].get("quantities"):
            stored = quantities_si(ifc, el).get("Qto_RailingBaseQuantities", {}).get("Length")
            if stored is None and job["outputs"]["quantities"] is True:
                m["problems"].append("its length is missing from the quantities")
            elif stored and abs(stored[0] * 1000 - m["length_mm"]) > 0.02 * m["length_mm"] + 5:
                m["problems"].append(f"its length is stored as {stored[0]:.3f} m, measured {m['length_mm'] / 1000:.3f} m")
        problems += [f"{f['name']}: {p}" for p in m.pop("problems")]
        rows.append({"railing": f["name"], **m})
    return not problems, {"railings": rows, "problems": problems[:12]}


def c_roofs():
    """Each roof as the job describes it: one slab thickness over every point of the building, at the asked pitch,
    thickness and overhang. Anything that sticks through it is a warning."""
    import elementcheck as ec
    import shapely
    rows, problems, warnings = [], [], []
    rings, of_dormers = dormer_rings(), dormer_parts()
    for f, el in built("roof"):
        local = frame(f, "corner_mm", "rotation_z_deg")
        verts, tri, own = solids(el, local, without=of_dormers)
        changed = shapely.union_all([shapely.Polygon(local(np.array([[*p, 0.0] for p in ring]))[:, :2]).buffer(8) for _, ring in rings]) if rings else None  # measured there by c_dormers
        length, width = (float(res.value(c)) for c in f["size_mm"])
        m = ec.roof(verts, tri, f["shape"], length, width, value(f, "pitch_deg"), value(f, "thickness_mm"),
                    value(f, "overhang_mm"), ridge=f.get("ridge"), low_side=f.get("low_side"), wings=numbers(f, "wings"),
                    skip=(lambda x, y: changed.contains(shapely.Point(x, y))) if rings else None)  # noqa: B023
        problems += [f"{f['name']}: {p}" for p in m.pop("problems")]
        mine, rest = [e for e in scene()["elements"] if e.id() in own], [e for e in scene()["elements"] if e.id() not in own and e.GlobalId not in of_dormers]
        hits = scene()["tree"].clash_intersection_many(mine, rest, tolerance=0.001, check_all=True) if rest else []
        through = sorted({ifc.by_id(i).Name or str(i) for h in hits for i in (h.a.id(), h.b.id()) if i not in own})
        if through:
            warnings.append(f"{f['name']}: these stick into the roof: {', '.join(through[:8])}")
        if job["outputs"].get("quantities"):  # sizes along the slope, as the mesh has them
            for p in (p for p in ue.get_parts(el) if p.GlobalId not in of_dormers):
                qto = {k: q[0] for k, q in quantities_si(ifc, p).get("Qto_SlabBaseQuantities", {}).items()}
                if not qto:
                    continue  # outputs.quantities selected other elements
                pv, pt = scene()["mesh"][p.id()]
                n = np.cross(pv[pt[:, 1]] - pv[pt[:, 0]], pv[pt[:, 2]] - pv[pt[:, 0]]) / 2e6
                size = np.linalg.norm(n, axis=1)
                top = n[:, 2] > 0.01 * np.maximum(size, 1e-12)
                faces = n / np.maximum(size, 1e-12)[:, None]
                top &= np.abs(faces @ faces[np.argmax(size)]) > 0.999  # the low edge of a hole cut square through it faces up too
                want = {"NetArea": float(size[top].sum())}
                if want["NetArea"] and not p.HasOpenings:
                    want["GrossArea"] = want["NetArea"]
                    want["Depth"] = value(f, "thickness_mm") / 1000
                    want["Perimeter"] = ec.rim(pv, pt[top]) / 1000
                    if f["shape"] != "hip" and not f.get("wings"):  # a rectangle
                        want["Length"] = want["GrossArea"] / max(qto.get("Width", 0), 1e-9)
                bad = {k: (round(qto.get(k, 0), 3), round(w, 3)) for k, w in want.items() if abs(qto.get(k, 0) - w) > 0.005 * w}
                if bad:
                    problems.append(f"{p.Name}: quantities don't fit its sloping surface (stored, measured): {bad}")
        rows.append({"roof": f["name"], "planes": len(own), **m})
    return not problems, {"roofs": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def slab_under(host, at):
    """The host's sloping slab (or the host itself) that lies over this point on plan."""
    import dormercheck as dk
    import elementcheck as ec
    for p in ue.get_parts(host) or [host]:
        mesh = fine(p, openings=False)
        if p.is_a("IfcSlab") and len(mesh[1]) and len(ec.vertical_hits(*mesh, at[0] + 0.11, at[1] + 0.13)) >= 2 and dk.sloping(*mesh):
            return p
    raise ValueError(f"no sloping slab of {host.Name} at {at}")


def dormer_asked(f):
    """A dormer feature as dormercheck takes it."""
    return {"at": [float(res.value(c)) for c in f["at_mm"]], "shape": f.get("shape", "gable"), "width": value(f, "width_mm"), "glass": (value(f, "window_width_mm"), value(f, "window_height_mm")),
            "sill": value(f, "sill_mm", 150), "head": value(f, "head_mm", 100), "wall": value(f, "wall_mm", 150), "overhang": value(f, "overhang_mm", 150),
            "pitch": value(f, "pitch_deg") if "pitch_deg" in f else None}


def dormer_rings():
    """[(the slab it is in, its outline on plan in world mm)] of every dormer and roof window the job asks for."""
    import dormercheck as dk
    out = []
    for op in ("dormer", "roof_window"):
        for f, _ in built(op):
            at = [float(res.value(c)) for c in f["at_mm"]]
            slab = slab_under(res.element(f["host"]), at)
            mesh = fine(slab, openings=False)
            out.append((slab, dk.footprint(mesh, **dormer_asked(f)) if op == "dormer" else dk.window_footprint(mesh, at, value(f, "width_mm"), value(f, "height_mm"))))
    return out


def dormer_parts():
    """{GlobalId: what it is} of everything the job's dormers are made of."""
    return {g: k for d in native.get("dormers", {}).values() if "roofs" in d for k, v_ in d.items() if k not in ("slab", "hole") for g in (v_ if isinstance(v_, list) else [v_])} | {
        el.GlobalId: "front" for _, el in built("dormer")}


def c_dormers():
    """Each dormer as the job describes it: one layer of roof everywhere, its own slopes over it and the main one round it, walls that close it against
    both, its window where it belongs. What still runs through its hole (rafters, a wall below) is a warning."""
    import dormercheck as dk
    rows, problems, warnings = [], [], []
    slopes = {e.GlobalId: fine(e) for e in ifc.by_type("IfcSlab") if e.id() in scene()["mesh"] and dk.sloping(*scene()["mesh"][e.id()])}
    mine = set(dormer_parts())
    for f, front in built("dormer"):
        asked, made, name = dormer_asked(f), native["dormers"][front.GlobalId], f["name"]
        slab = slab_under(res.element(f["host"]), asked["at"])
        whole = fine(slab, openings=False)
        row, wrong = dk.dormer(whole, slopes, {"front": fine(front), "left": fine(ifc.by_guid(made["left"])), "right": fine(ifc.by_guid(made["right"]))},
                               fine(ifc.by_guid(made["window"])), **asked)
        problems += [f"{name}: {p}" for p in wrong]
        rest = {(e.Name or e.is_a()): fine(e) for e in scene()["elements"] if e.GlobalId not in mine and e != slab and not e.is_a("IfcSpace")}
        cut = dk.crossing(whole, asked["at"], rest, dk.footprint(whole, **{**asked, "overhang": 0}), asked["sill"] + asked["glass"][1])
        warnings += [f"{name}: {', '.join(cut[:6])} still run{'s' if len(cut) == 1 else ''} through it"] if cut else []
        rows.append({"dormer": name, "in": slab.Name, **row})
    warnings += [f"{n} has quantities from another program that are from before the hole" for n in native.get("old_quantities", [])]
    return not problems, {"dormers": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def c_roof_windows():
    """Each roof window lies in its slope, where and as large as asked, in a hole of its own size."""
    import dormercheck as dk
    rows, problems, warnings = [], [], []
    for f, el in built("roof_window"):
        at, size, name = [float(res.value(c)) for c in f["at_mm"]], (value(f, "width_mm"), value(f, "height_mm")), f["name"]
        slab = slab_under(res.element(f["host"]), at)
        whole = fine(slab, openings=False)
        row, wrong = dk.roof_window(fine(slab), fine(el), at, *size)
        problems += [f"{name}: {p}" for p in wrong]
        rest = {(e.Name or e.is_a()): fine(e) for e in scene()["elements"] if e not in (slab, el) and not e.is_a("IfcSpace")}
        cut = dk.crossing(whole, at, rest, dk.window_footprint(whole, at, *size))
        warnings += [f"{name}: {', '.join(cut[:6])} still run{'s' if len(cut) == 1 else ''} through its hole"] if cut else []
        rows.append({"roof_window": name, "in": slab.Name, **row})
    return not problems, {"roof_windows": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def c_curved_walls():
    """Each curved wall as the job describes it: both faces' radii, where it starts and stops, its height, and open exactly
    where the job's openings go; its quantities along the curve."""
    import elementcheck as ec
    rows, problems = [], []
    for f, el in built("curved_wall"):
        verts, tri = scene()["mesh"][el.id()]
        verts = verts - [0, 0, placement_mm(res.element(f["container"]))[2, 3] + value(f, "base_mm")]
        line = [[float(res.value(c)) for c in f[k]] for k in ("start_mm", "through_mm", "end_mm")]
        size = (value(f, "thickness_mm"), value(f, "height_mm"), f.get("align", "center"))
        m = ec.curved_wall(verts, *line, *size)
        holes = [{"name": o["name"], "offset": value(o, "offset_mm"), "width": value(o, "width_mm"), "sill": value(o, "sill_mm"),
                  "height": value(o, "height_mm")} for o in job["features"] if o["op"] == "opening" and res.element(o["host"]) == el]
        found = m.pop("problems") + ec.curved_openings(verts, tri, *line, *size, holes)
        qto = {k: q[0] for k, q in quantities_si(ifc, el).get("Qto_WallBaseQuantities", {}).items()} if job["outputs"].get("quantities") else {}
        want = {"Length": m["length_mm"] / 1000, "Width": size[0] / 1000, "Height": size[1] / 1000}
        want["GrossVolume"], want["GrossSideArea"] = want["Length"] * want["Width"] * want["Height"], want["Length"] * want["Height"]
        bad = {k: (round(qto[k], 3), round(w, 3)) for k, w in want.items() if k in qto and abs(qto[k] - w) > 0.005 * w}
        if bad:
            found.append(f"quantities don't follow its curve (stored, measured): {bad}")
        problems += [f"{f['name']}: {p}" for p in found]
        rows.append({"wall": f["name"], **m, "openings": len(holes)})
    return not problems, {"curved_walls": rows, "problems": problems[:12]}


def c_slab_openings():
    """Each slab opening goes right through: nothing of its host left anywhere inside the outline."""
    import elementcheck as ec
    rows, problems = [], []
    for f, el in built("slab_opening"):
        mesh = scene()["mesh"][res.element(f["host"]).id()]
        ring = np.array([[float(res.value(c)) for c in p] for p in f["outline_mm"]])
        lo, hi, tested, blocked = ring.min(0), ring.max(0), 0, 0
        for i in range(12):
            for j in range(12):
                x, y = lo + (hi - lo) * [(i + 0.43) / 12, (j + 0.57) / 12]
                a, b = ring, np.roll(ring, -1, axis=0)
                span = (a[:, 1] > y) != (b[:, 1] > y)
                cross = a[span, 0] + (y - a[span, 1]) * (b[span, 0] - a[span, 0]) / (b[span, 1] - a[span, 1])
                if np.sum(cross > x) % 2:
                    tested += 1
                    blocked += len(ec.vertical_hits(*mesh, x, y)) > 0
        rows.append({"opening": f["name"], "points": tested, "blocked": blocked})
        if blocked or not tested:
            problems.append(f"{f['name']}: {blocked} of {tested} points inside it are still solid")
    return not problems, {"openings": rows, "problems": problems[:12]}


def pipe_lines():
    """Every line of pipe in the model, with its valves: {its system's GlobalId, "" without one: [elements]}."""
    lines = {}
    for el in ifc.by_type("IfcElement"):
        of = ue.get_type(el)
        if el.Representation and any(el.is_a(f"Ifc{k}") or of is not None and of.is_a(f"Ifc{k}Type") for k in ("PipeSegment", "PipeFitting", "Valve")):
            system = next((r.RelatingGroup.GlobalId for r in el.HasAssignments if r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem")), "")
            lines.setdefault(system, []).append(el)
    return lines


def c_equipment():
    """Tanks, pumps, pipework and furniture on plans, elevations and sections: what a view cuts of them isn't filled while walls, slabs,
    columns and beams are, and round faces made of flat strips have their outlines and corners and no lines between the strips."""
    import re

    import equipmentcheck as ec
    import highcheck as hc
    kinds, filled = ("IfcDistributionElement", "IfcFurnishingElement", "IfcTransportElement", "IfcBuildingElementProxy"), ("IfcWall", "IfcSlab", "IfcColumn", "IfcBeam")
    in_stair = {e.id() for st in [*ifc.by_type("IfcStair"), *ifc.by_type("IfcRamp")] for e in ue.get_decomposition(st)}
    els = {e.id(): e for e in scene()["elements"]}
    machines = [i for i, e in els.items() if any(e.is_a(k) for k in kinds)]
    names = {i: f"{e.Name or e.is_a()} ({e.GlobalId})" for i, e in els.items()}

    def flat_faces(e):
        items = [i for r in e.Representation.Representations if r.RepresentationIdentifier == "Body" for i in r.Items]
        items += [i for m in items if m.is_a("IfcMappedItem") for i in m.MappingSource.MappedRepresentation.Items]
        return any(re.search("Faceted|FaceSet|SurfaceModel", i.is_a()) for i in items)
    size = lambda i: float(np.ptp(scene()["mesh"][i][0], axis=0).max())  # noqa: E731
    round_ones = sorted((i for i in machines if flat_faces(els[i])), key=lambda i: -size(i))
    problems, rows = [], []
    for view in sheets["views"]:
        turn = view["plane"][:3, :3]
        depth = np.array([0.0, 0.0, view["plane"][:3, 3] @ turn[:, 2] * 1000])  # across and up are the model's own, as the drawing is placed by them
        parts = {names[i]: (v @ turn - depth, f) for i, (v, f) in scene()["mesh"].items() if i in names}
        filled_ones = 0
        gaps = [r for d in hc.read(view["group"]).values() for r in d["gap"]] if view["kind"] == "plan" else []  # c_high_windows judges these
        for i, e in els.items() if view["kind"] != "elevation" and view["px"] else ():
            wall = any(e.is_a(k) for k in filled) and i not in in_stair
            if not wall and i not in machines:
                continue
            spots = ec.material(*parts[names[i]], sheets["scale"], 12)
            if wall and gaps and len(spots):
                on = np.array([view["place"](q) for q in spots], float)[:, :2]
                spots = spots[~np.any([hc.inside(on, np.stack([r[:-1], r[1:]], 1)) for r in gaps], axis=0)]
            if len(spots) < 4:
                continue
            filled_ones += 1
            dark = float(np.mean([sheets["gray"][min(max(int(round(y)), 0), sheets["gray"].shape[0] - 1), min(max(int(round(x)), 0), sheets["gray"].shape[1] - 1)] < 0.7
                                  for x, y in (view["px"](view["place"](q)) for q in spots)]))
            if wall and dark < 0.5:
                problems.append(f"{view['name']}: {e.Name} is cut but not filled")
            if not wall and dark > 0.4:
                problems.append(f"{view['name']}: {e.Name} is filled in like a wall")
        pieces = [p_ for g in view["group"].getElementsByTagName("g") if g.getAttribute("class") == "projection" for q in g.getElementsByTagName("path")
                  for run in q.getAttribute("d").split("M")[1:] for v in [[tuple(map(float, c.split(","))) for c in re.findall(r"[-\d.e]+,[-\d.e]+", run)]] for p_ in zip(v, v[1:])]
        lines = view["back"](np.array(pieces, float).reshape(-1, 2, 2))
        for i in round_ones[:40]:
            problems += [f"{view['name']}: {p_}" for p_ in ec.line_problems(names[i], parts, lines, sheets["scale"])]
        rows.append({"view": view["name"], "cut_parts": filled_ones})
    extra = {"warnings": [f"only the 40 largest of {len(round_ones)} parts made of flat faces were looked at for stray lines"]} if len(round_ones) > 40 else {}
    return not problems, {"parts": len(machines), "of_flat_faces": len(round_ones), "views": rows, "problems": problems[:12], "found": len(problems), **extra}


def loose_members():
    """The beams, rafters and braces that aren't part of a curtain wall, a railing, a stair or the like."""
    def whole(e):
        while (e := next((r.RelatingObject for r in e.Decomposes), None)) is not None:
            yield e
    return [e for e in scene()["elements"] if (e.is_a("IfcBeam") or e.is_a("IfcMember")) and not
            any(w.is_a(k) for w in whole(e) for k in ("IfcCurtainWall", "IfcRailing", "IfcStair", "IfcRamp", "IfcDoor", "IfcWindow"))]


def c_beam_plans():
    """Beams, rafters and braces on the plans: between a plan's cut and the next floor each is dashed where it is and nowhere else, visibly."""
    import pipeplancheck as pk
    members = {e.GlobalId: (e.Name or e.is_a(), fine(e)) for e in loose_members()}
    levels = sorted(placement_mm(st)[2, 3] for st in ifc.by_type("IfcBuildingStorey"))
    problems, rows = [], []
    for plan in sheets["plans"]:
        floor = placement_mm(ifc.by_guid(plan["storey"]))[2, 3]
        top = min((z for z in levels if z > floor + 1), default=np.inf)
        drawn = pk.beams(plan["root"])
        wrong = [f"{name} {p_}" for g, (name, mesh) in members.items() if len(mesh[1]) for p_ in pk.outline_problems(drawn.get(g), [mesh], plan["cut"], top, plan["place"], cap=None)]
        wrong += ["a dashed outline belongs to no beam" for g in drawn if g not in members]
        if plan["px"]:
            wrong += [f"{members[g][0]}: its dashed outline is in the file but not visible on the rendered sheet" for g, r in drawn.items()
                      if g in members and pk.ink(sheets["gray"], plan["px"], pk.along(r)[0]) < 0.4]
        rows.append({"view": plan["name"], "dashed": len(drawn)})
        problems += [f"{plan['name']}: {p_}" for p_ in wrong]
    return not problems, {"beams": len(members), "rows": rows, "problems": problems[:12], "found": len(problems)}


def c_high_windows():
    """Windows and doors above a plan's cut: each has a gap of its own size through its wall and is dashed in it, visibly, and nothing else is."""
    import highcheck as hc
    openings = {}
    for el in (e for k in ("IfcWindow", "IfcDoor") for e in ifc.by_type(k) if e.Representation):
        host = next((v_.RelatingBuildingElement for r in el.FillsVoids for v_ in r.RelatingOpeningElement.VoidsElements), None)
        mesh = fine(el)
        if len(mesh[1]):
            openings[el.GlobalId] = {"name": el.Name or el.is_a(), "window": mesh, "wall": fine(host) if host and host.Representation else None}
    levels = sorted(placement_mm(st)[2, 3] for st in ifc.by_type("IfcBuildingStorey"))
    problems, rows = [], []
    for plan in sheets["plans"]:
        floor = placement_mm(ifc.by_guid(plan["storey"]))[2, 3]
        top = min((z for z in levels if z > floor + 1), default=np.inf)
        drawn = hc.read(plan["root"])
        wrong = hc.problems(drawn, openings, plan["cut"], top, plan["place"])
        if plan["px"]:
            wrong += [f"{openings[g]['name']}: {w}" for g, d in drawn.items() if g in openings for w in hc.unseen(d, sheets["gray"], plan["px"])]
        rows.append({"view": plan["name"], "dashed": len(drawn)})
        problems += [f"{plan['name']}: {p_}" for p_ in wrong]
    return not problems, {"doors_and_windows": len(openings), "rows": rows, "problems": problems[:12], "found": len(problems)}


def pipe_runs():
    """What the names of pipes and valves should say: ({a line's guid: {"text", "els", "meshes", "wanted"}}, {a valve's guid: the same})."""
    import pipecheck as pc
    asked, runs, valves = {s.GlobalId: f["size"] for f, s in built("pipe")}, {}, {}
    for guid, els in pipe_lines().items():
        across = [m["od"] for e in els if e.is_a("IfcPipeSegment") or e.is_a("IfcFlowSegment") for m in pc.mouths(*fine(e))[:1]][:1]
        size = asked.get(guid) or next((f"DN{dn}" for dn, (od, _) in pc.PIPES.items() if across and abs(od - across[0]) < 0.5), "?")
        name = " ".join((ifc.by_guid(guid).Name or "").split())[:34] if guid else "pipes without a system"
        wanted = guid in asked and sheets["scale"] <= 200
        runs[guid] = {"text": f"{name} {size}", "els": els, "meshes": [m for m in map(fine, els) if len(m[1])], "wanted": wanted}
        valves.update({e.GlobalId: {"text": " ".join((e.Name or "").split())[:40], "els": [e], "meshes": [fine(e)], "wanted": wanted}
                       for e in els if e.is_a("IfcValve") or (of := ue.get_type(e)) is not None and of.is_a("IfcValveType")})
    return runs, valves


def mixed_up(pipes, valves):
    """Names of pipes and names of valves on one sheet that are drawn over each other."""
    import pipeplancheck as pk
    return [f"the labels {t['text']!r} and {o['text']!r} are drawn over each other" for t in pipes for o in valves if pk.meet(t["box"], o["box"])]


def c_dxf():
    """The DXF of every sheet: read back on its own and compared with the sheet it was made from and with how that looks."""
    from xml.dom import minidom

    import dxfcheck as dk
    problems, rows, error = [], [], folder / "dxf_error.json"
    if error.is_file():
        problems.append("writing the DXF files failed: " + json.loads(error.read_text(encoding="utf-8"))["error"])
    placed = {v["name"]: v for v in sheets["views"]}
    for view in native["drawings"]["views"]:
        file = folder / Path(view["file"]).with_suffix(".dxf").name
        if not file.is_file():
            problems.append(f"{view['name']} has no DXF")
            continue
        root, flat = minidom.parse(str(folder / view["file"])).documentElement, view["kind"] in ("schedule", "isometric", "equipment")
        if not flat and view["name"] not in placed:
            problems.append(f"{view['name']}: its place in the model isn't known, so its DXF can't be checked")
            continue
        read = dk.read(file)
        problems += [f"{view['name']}: {p_}" for p_ in dk.problems(root, read, None if flat else placed[view["name"]]["place"], 1.0 if flat else sheets["scale"],
                                                                   sheets["gray"], sheets["pixel"](root, view["file"]))]
        rows.append({"file": file.name, "entities": len(read["entities"]), "layers": sorted({e["layer"] for e in read["entities"]} - {"Viewport", "VIEWPORTS"})})
    return not problems, {"rows": rows, "problems": problems[:40], "found": len(problems)}


def c_pipe_views():
    """Pipes on elevations and sections: every line and every valve the job made that shows there has its name once, beside a part of it that
    can be seen; what is hidden has none; all of it readable on the rendered sheet and clear of other words."""
    import drawcheck as dc
    import pipeplancheck as pk
    runs, valves = pipe_runs()
    problems, rows = [], []
    for view in sheets["views"] if runs else ():
        if view["kind"] == "plan":
            continue
        hi = 0.0 if view["kind"] == "section" else np.inf
        (parts, seen), wrong, row = view_sight(view, runs), [], {"view": view["name"]}
        sheet = view["group"].parentNode
        dims, found = dc.dims(sheet), {k: pk.labels(sheet, k) for k in ("pipe", "valve")}
        words, lines = [d["box"] for d in dims] + dc.room_labels(view["group"]), [piece for d in dims for piece in zip(d["line"], d["line"][1:])]
        for kind, all_ in (("pipe", runs), ("valve", valves)):
            shown = {}
            for g, r in all_.items():
                tri = [seen[e.id()] for e in r["els"] if e.id() in seen]
                tri = np.concatenate(tri) if tri else None
                wanted = r["wanted"] and tri is not None and np.ptp(tri.reshape(-1, 2), axis=0).max() >= 3
                if wanted and kind == "valve":  # a corner of a valve behind a wall may go without
                    alone = pk.sight({i: parts[i] for i in [r["els"][0].id()]}, view["place"], hi)
                    wanted = pk.area(tri) > 0.5 * sum(map(pk.area, alone.values()))
                shown[g] = {"text": r["text"], "seen": tri, "wanted": wanted}
            wrong += pk.label_problems(found[kind], shown, None, None, None, words, lines)
            row[f"{kind}s"] = [t["text"] for t in found[kind]]
        wrong += mixed_up(found["pipe"], found["valve"])
        if view["px"]:
            wrong += [f"the label {t['text']!r} can't be read on the rendered sheet" for k in found for t in found[k]
                      if not 0.04 < pk.word_ink(sheets["gray"], view["px"], t["box"]) < 0.7]
        rows.append(row)
        problems += [f"{view['name']}: {p_}" for p_ in wrong]
    return not problems, {"rows": rows, "problems": problems[:12], "found": len(problems)}


def view_sight(view, runs):
    """What a view shows of every part, painted once for the checks that ask."""
    import pipeplancheck as pk
    if "seen" not in view:
        shapes = {e.id(): scene()["mesh"][e.id()] for e in scene()["elements"]}
        shapes.update({e.id(): fine(e) for r in runs.values() for e in r["els"]})
        turn, at = view["plane"][:3, :3], view["plane"][:3, 3] * 1000
        depth = np.array([0.0, 0.0, at @ turn[:, 2]])
        view["parts"] = {i: (v @ turn - depth, f) for i, (v, f) in shapes.items()}
        view["seen"] = pk.sight(view["parts"], view["place"], np.inf if view["kind"] == "elevation" else 0.0)
    return view["parts"], view["seen"]


def c_pipe_heights():
    """The heights of pipes: on plans, elevations and sections every stretch of a line that stays at one height and shows there has the height
    of its centre above its floor beside it once, equal to the measured one, readable and clear of other words, and nothing else has one."""
    import drawcheck as dc
    import pipecheck as pc
    import pipeplancheck as pk
    import schedulecheck as sd
    runs, _ = pipe_runs()
    levels, stretches = sorted(placement_mm(st)[2, 3] for st in ifc.by_type("IfcBuildingStorey")) or [0.0], []
    for guid, r in runs.items():
        meshes = {e.id(): fine(e) for e in r["els"]}
        pieces = {e.id(): (pc.mouths(*meshes[e.id()]), e.is_a("IfcPipeSegment") or (of := ue.get_type(e)) is not None and of.is_a("IfcPipeSegmentType")) for e in r["els"]}
        for z, keys in pk.levels(pieces) if r["wanted"] else ():
            stretches.append({"line": guid, "name": r["text"], "z": z, "keys": keys, "meshes": [meshes[k] for k in keys],
                              "above": z - max((f for f in levels if f <= z + 1), default=levels[0])})
    problems, warnings, rows = [], [], []
    for view in [{**p_, "kind": "plan"} for p_ in sheets["plans"]] + [v for v in sheets["views"] if v["kind"] != "plan"]:
        sheet, kept = view["group"].parentNode, next((v.get("no_height", []) for v in native["drawings"]["views"] if v["name"] == view["name"]), [])
        found, dims = pk.labels(sheet, "height"), dc.dims(sheet)
        words = [d["box"] for d in dims] + dc.room_labels(view["group"]) + [t["box"] for k in ("pipe", "valve") for t in pk.labels(sheet, k)]
        words += [(t["at"], t["r"], t["r"], np.array([1.0, 0.0])) for t in sd.tags(sheet)]
        lines, want, floor, top = [piece for d in dims for piece in zip(d["line"], d["line"][1:])], {}, None, None
        if view["kind"] == "plan":
            floor = placement_mm(ifc.by_guid(view["storey"]))[2, 3]
            top = min((z for z in levels if z > floor + 1), default=np.inf)
        for n, s in enumerate(stretches):
            if view["kind"] == "plan":
                if not floor - 1 <= s["z"] < top:
                    continue
                shape = {"meshes": s["meshes"]}
                paper = np.array([view["place"](q) for v, _ in s["meshes"] for q in v])
            else:
                seen = view_sight(view, runs)[1]
                tri = [seen[k] for k in s["keys"] if k in seen]
                shape = {"seen": np.concatenate(tri) if tri else None}
                paper = np.concatenate(tri).reshape(-1, 2) if tri else np.zeros((1, 2))
            half = abs(s["above"] % 1 - 0.5) < 0.1  # half a millimetre may be written either way
            said = next((t["text"] for t in found if half and t["text"] in (f"CL {int(np.floor(s['above']))}", f"CL {int(np.ceil(s['above']))}")), f"CL {round(s['above'])}")
            long = np.ptp(paper, axis=0).max() >= 10  # mm of paper; the drawing gives one from 8
            left_out = [s["line"], said] in kept
            if long and left_out:
                warnings.append(f"{view['name']}: no room for the height of {s['name']} ({said})")
            want[n] = {"text": said, "wanted": long and not left_out, **shape}
        wrong = pk.label_problems(found, want, floor, top, view["place"], words, lines)
        if view["px"]:
            wrong += [f"the height {t['text']!r} can't be read on the rendered sheet" for t in found if not 0.04 < pk.word_ink(sheets["gray"], view["px"], t["box"]) < 0.7]
        rows.append({"view": view["name"], "heights": [t["text"] for t in found]})
        problems += [f"{view['name']}: {p_}" for p_ in wrong]
    return not problems, {"stretches": len(stretches), "rows": rows, "problems": problems[:12], "found": len(problems), **({"warnings": warnings[:12]} if warnings else {})}


def c_pipe_plans():
    """Pipes on the plans: between a plan's cut and the next floor each line is dashed where its pipes are, and nowhere else; each run the
    job made has its name and size beside it on its storey, and each valve its name; all of it visible on the rendered sheet and clear of other words."""
    import drawcheck as dc
    import pipeplancheck as pk
    import schedulecheck as sd
    (runs, valves), problems, warnings, rows = pipe_runs(), [], [], []
    levels = sorted(placement_mm(st)[2, 3] for st in ifc.by_type("IfcBuildingStorey"))
    for plan in sheets["plans"]:
        floor = placement_mm(ifc.by_guid(plan["storey"]))[2, 3]
        top = min((z for z in levels if z > floor + 1), default=np.inf)
        outlines, found = pk.read(plan["root"])
        wrong = [f"{runs[g]['text']} {p_}" for g in runs for p_ in pk.outline_problems(outlines.get(g), runs[g]["meshes"], plan["cut"], top, plan["place"])]
        wrong += ["a dashed outline belongs to no pipe" for g in outlines if g not in runs]
        dims = dc.dims(plan["root"])
        words = [d["box"] for d in dims] + dc.room_labels(plan["group"]) + [(t["at"], t["r"], t["r"], np.array([1.0, 0.0])) for t in sd.tags(plan["root"])]
        lines, on_valves = [piece for d in dims for piece in zip(d["line"], d["line"][1:])], pk.labels(plan["root"], "valve")
        wrong += pk.label_problems(found, runs, floor, top, plan["place"], words, lines) + mixed_up(found, on_valves)
        wrong += pk.label_problems(on_valves, valves, floor, top, plan["place"], words, lines)
        warnings += [f"{plan['name']}: the pipe {t!r} points at is hidden by something" for t in
                     pk.pointing_at_nothing(found, runs, floor, top, plan["place"], dc.drawn_lines(plan["group"]))]
        if plan["px"]:
            wrong += [f"{runs[g]['text']}: its dashed outline is in the file but not visible on the rendered sheet" for g, r in outlines.items()
                      if g in runs and pk.ink(sheets["gray"], plan["px"], pk.along(r)[0]) < 0.4]
            wrong += [f"the label {t['text']!r} can't be read on the rendered sheet" for t in found + on_valves
                      if not 0.04 < pk.word_ink(sheets["gray"], plan["px"], t["box"]) < 0.7]
        rows.append({"view": plan["name"], "dashed": len(outlines), "labels": [t["text"] for t in found], "valves": [t["text"] for t in on_valves]})
        problems += [f"{plan['name']}: {p_}" for p_ in wrong]
    return not problems, {"rows": rows, "problems": problems[:12], "found": len(problems), **({"warnings": warnings[:12]} if warnings else {})}


def machines():
    """The tanks, pumps and other equipment that the drawings should name and list: {guid: {"name", "els"}}."""
    spec = job["outputs"]["drawings"]
    asked = spec.get("equipment") if isinstance(spec, dict) else None
    kinds, out = ("IfcDistributionElement", "IfcFurnishingElement", "IfcTransportElement", "IfcBuildingElementProxy"), {}
    if asked is False:
        return out
    put = [f for f in job["features"] if f["op"] in ("insert_step", "insert_assembly")]
    if len(put) != len(native.get("placed", [])):
        raise ValueError(f"the job inserts {len(put)} thing(s), the worker recorded {len(native.get('placed', []))}")

    def pipework(e):
        piped = any(rel.is_a("IfcRelAssignsToGroup") and rel.RelatingGroup.is_a("IfcSystem") for rel in e.HasAssignments)
        return e.is_a("IfcFlowSegment") or e.is_a("IfcFlowFitting") or e.is_a("IfcFlowController") and piped
    for e in ifc.by_type("IfcElement"):
        if e.Decomposes or not asked and e.GlobalId not in native.get("placed", []):
            continue
        els = [p for rel in e.IsDecomposedBy for p in rel.RelatedObjects] if e.is_a("IfcElementAssembly") else [e]
        els = [p for p in els if p.is_a("IfcElement") and p.Representation and p.id() in scene()["mesh"]]
        if any(any(p.is_a(k) for k in kinds) and not pipework(p) for p in els):
            out[e.GlobalId] = {"name": " ".join((e.Name or "").split()), "els": els, "whole": e.is_a("IfcElementAssembly")}
    return out


def c_equipment_names():
    """Tanks, pumps and other equipment the job placed: each has its name once in every view where it shows, in or beside a part that can be
    seen, readable and clear of other words, and what is hidden has none; and each is once in the equipment list, with its measured size and place."""
    import drawcheck as dc
    import equipnamecheck as nc
    import pipeplancheck as pk
    import schedulecheck as sd
    mine, problems, warnings, rows = machines(), [], [], []
    runs = pipe_runs()[0] if pipe_lines() else {}
    recorded = {v["name"]: v.get("no_name", []) for v in native["drawings"]["views"]}
    for view in sheets["views"]:
        (parts, seen), sheet, hi = view_sight(view, runs), view["group"].parentNode, np.inf if view["kind"] == "elevation" else 0.0
        found, dims, cuts, want = pk.labels(sheet, "equipment"), dc.dims(sheet), {}, {}
        if hi == 0:
            cuts = {i: nc.cut_outline(v, f, view["place"]) for i, (v, f) in parts.items() if len(v) and v[:, 2].max() > 0 > v[:, 2].min()}
        floor = placement_mm(ifc.by_guid(view["group"].getAttribute("ifc:guid")))[2, 3] if view["kind"] == "plan" else -np.inf
        for g, m in mine.items():
            ids = [e.id() for e in m["els"]]
            tri = [nc.uncovered(seen[i], [cuts[k] for k in ids if k in cuts], [c for k, c in cuts.items() if k not in ids]) for i in ids if i in seen]
            tri = np.concatenate(tri) if tri and sum(map(len, tri)) else None
            wanted = bool(m["name"]) and sheets["scale"] <= 200 and tri is not None and np.ptp(tri.reshape(-1, 2), axis=0).max() >= 3.5
            wanted = wanted and max(scene()["mesh"][i][0][:, 2].max() for i in ids) > floor + 2
            if wanted:  # a corner of something behind a wall may go without
                alone = pk.sight({i: parts[i] for i in ids}, view["place"], hi)
                wanted = pk.area(tri) > 0.5 * sum(map(pk.area, alone.values()))
            if wanted and g in recorded.get(view["name"], []):
                wanted = False
                warnings.append(f"{view['name']}: no room for the name of {m['name']}")
            want[g] = {"text": m["name"][:40], "seen": tri, "wanted": wanted}
        words = [d["box"] for d in dims] + dc.room_labels(view["group"]) + [t["box"] for k in ("pipe", "valve", "height") for t in pk.labels(sheet, k)]
        words += [(t["at"], t["r"], t["r"], np.array([1.0, 0.0])) for t in sd.tags(sheet)]
        wrong = pk.label_problems(found, want, None, None, None, words, [piece for d in dims for piece in zip(d["line"], d["line"][1:])], from_words=True)
        if view["px"]:
            wrong += [f"the name {t['text']!r} can't be read on the rendered sheet" for t in found if not 0.04 < pk.word_ink(sheets["gray"], view["px"], t["box"]) < 0.7]
        rows.append({"view": view["name"], "names": [t["text"] for t in found]})
        problems += [f"{view['name']}: {p_}" for p_ in wrong]
    real = {}
    for g, m in mine.items():
        verts, st = np.concatenate([scene()["mesh"][e.id()][0] for e in m["els"]]), ue.get_container(ifc.by_guid(g), ifc_class="IfcBuildingStorey")
        lo, top = verts.min(0), verts.max(0)
        real[g] = {"name": m["name"] or "-", "size": tuple(top - lo), "x": (lo[0] + top[0]) / 2, "y": (lo[1] + top[1]) / 2, "parts": len(m["els"]) if m["whole"] else None,
                   "base": lo[2] - (placement_mm(st)[2, 3] if st else 0.0), "storey": (st.Name or "Storey") if st else "-"}
    if (folder / "equipment.csv").is_file():
        listed, twice = nc.read_csv(folder / "equipment.csv")
        problems += nc.problems(nc.printed(sheets["lists"]), listed, twice, real)
    elif real and sheets["views"]:
        problems.append("there is no equipment.csv")
    return not problems, {"equipment": len(mine), "rows": rows, "problems": problems[:12], "found": len(problems), **({"warnings": warnings[:12]} if warnings else {})}


def c_isometrics():
    """Each line of pipe has its isometric, and the sheet says what the line's solids say: every piece joined to the right ones and running
    the right way, every length, height, end, support and quantity; nothing covered, and all of it visible on the rendered picture."""
    import drawcheck as dc
    import isocheck as ic
    import pipeplancheck as pk
    lines, problems, rows = pipe_lines(), [], []
    drawn, left = {}, (native.get("drawings") or {}).get("isometrics_left_out", {})
    for s in sheets["isometrics"]:
        drawn.setdefault(s["line"], []).append(s)
    asked = (job["outputs"]["drawings"] if isinstance(job["outputs"]["drawings"], dict) else {}).get("isometrics")
    wanted = {s.GlobalId for _, s in built("pipe")} if asked is None else {g for g in lines if g} if asked else set()
    others = [e for e in scene()["elements"] if not e.is_a("IfcDiscreteAccessory")]
    north = dc.model_north(ifc)
    box = lambda e: (fine(e)[0].min(0), fine(e)[0].max(0))  # noqa: E731
    rough = {i: (m.min(0) - 10, m.max(0) + 10) for i, (m, _) in scene()["mesh"].items() if len(m)}
    valves = {v_["name"]: v_["kind"] for f in of_kind("pipe") for v_ in f.get("valves", [])}
    for guid in wanted | set(drawn):
        name = " ".join((ifc.by_guid(guid).Name or "Pipe").split())
        if guid not in drawn:
            if name not in left:
                problems.append(f"{name} has no isometric")
            continue
        if len(drawn[guid]) > 1 or drawn[guid][0]["name"] != f"{name} isometric":
            problems.append(f"{name} has {len(drawn[guid])} isometrics, the first called {drawn[guid][0]['name']!r}")
        sheet, els = drawn[guid][0], lines.get(guid, [])
        mine = {e.id() for e in els}
        near = lambda at: [e for e in others if e.id() not in mine and e.id() in rough and (at > rough[e.id()][0]).all() and (at < rough[e.id()][1]).all()]  # noqa: B023,E731
        held = [e for e in ifc.by_type("IfcDiscreteAccessory") if (e.Name or "").startswith(f"{ifc.by_guid(guid).Name} support ")]
        line = ic.measure(els, held, {n: k for n, k in valves.items() if n in {e.Name for e in els}}, fine, lambda m: ic.whose(m, near(m["at"]), fine, box))  # noqa: B023
        w, h = dc.sheet_mm(sheet["root"])
        inside, block = dc.frame_and_block(sheet["root"])
        wrong = ic.problems(sheet["root"], line, inside, block, (0.0, 1.0) if north is None else north)
        if sheet["px"]:
            wrong += ic.unseen(sheet["root"], lambda pts: pk.ink(sheets["gray"], sheet["px"], pts), lambda b: pk.word_ink(sheets["gray"], sheet["px"], b),  # noqa: B023
                               lambda b: ic.shade(sheets["gray"], sheet["px"], b))  # noqa: B023
        rows.append({"line": name, "pieces": len(line["pieces"]), "supports": len(line["supports"]), "ends": [e["to"] for e in line["ends"]], "sheet_mm": [round(w), round(h)]})
        problems += [f"{name} isometric: {p}" for p in wrong]
    warnings = [f"{n} has no isometric: {why}" for n, why in left.items()]
    return not problems, {"rows": rows, "problems": problems[:12], "found": len(problems), **({"warnings": warnings[:12]} if warnings else {})}


def c_pipes():
    """Every pipe run as the job describes it: its pieces are open, true to size and meet; each end sits on its nozzle, in its tee or
    where the job left it open; the moves are followed; it runs into nothing; ports, lengths and pipes.csv say the same. Going through
    a wall, floor or roof is a warning, or a fault when the job asked for holes: those are measured too. Supports
    touch their pipe and what holds them, run into nothing, and are no further apart than asked."""
    import ifcopenshell.util.system as us
    import pipecheck as pc
    rows, problems, warnings, runs, measured, loose_ends = [], [], [], {}, {}, []

    made = built("pipe")
    arcs, props = {}, set()  # arcs: each bend's length along its middle; props: the supports
    open_at, styles, faces, valves = {}, {}, {}, {}  # styles: of the reducers; faces: the flanges' standards; valves: their meshes
    sizes = {s.id(): (f["size"], value(f, "wall_mm") if "wall_mm" in f else None) for f, s in made}
    for f, system in made:
        od, wall = pc.expected(f["size"], value(f, "wall_mm") if "wall_mm" in f else None)
        m = {"pipes": [], "bends": [], "tees": 0, "flanges": 0, "flange_sizes": [], "reducers": [], "valves": []}
        els = [e for rel in system.IsGroupedBy for e in rel.RelatedObjects if e.is_a("IfcElement")]
        for el in els:
            mesh, kind = fine(el), ue.get_predefined_type(el)
            open_at[el.id()] = pc.mouths(*mesh)
            if (of := ue.get_type(el)) is not None and of.is_a("IfcValveType"):  # measured below, once it is known what it is bolted to
                valves[el.id()] = mesh
                continue
            if kind == "BEND":
                got = pc.bend(*mesh, od, wall)
                m["bends"].append(got["angle"])
                arcs[el.id()] = math.radians(got["angle"]) * got["radius_mm"]
                want = pc.BENDS[int("".join(c for c in f["size"] if c.isdigit()))]
                if not got["problems"] and abs(got["radius_mm"] - want) > 1:
                    got["problems"].append(f"bends at {got['radius_mm']:g} mm, expected {want}")
            elif kind == "JUNCTION":
                got = pc.tee(open_at[el.id()], od, wall)
                m["tees"] += 1
            elif kind == "TRANSITION":
                got = pc.reducer(*mesh, {int(f["size"].upper().replace("DN", "")): wall})
                styles[el.id()] = got["style"]
                m["reducers"].append(f"{str(got['style']).split('_')[0]} {' x '.join(got['sizes'])}")
                if not got["problems"] and f["size"].upper() not in got["sizes"]:
                    got["problems"].append(f"joins {' and '.join(got['sizes'])}, but the pipe is {f['size']}")
            elif kind == "CONNECTOR":  # next to a reducer it has the nozzle's size; joints() shows it fits what it is welded to
                neck = next((x["od"] for x in open_at[el.id()] if not x["bolts"]), od)
                dn = min(pc.PIPES, key=lambda d: abs(pc.PIPES[d][0] - neck)) if any("reducer" in f[w] for w in ("from", "to")) else None
                size = f"DN{dn}" if dn else f["size"]
                got = pc.flange(*mesh, *((od, wall) if size.upper() == f["size"].upper() else pc.expected(size)), size)
                m["flanges"] += 1
                m["flange_sizes"].append(size)
                faces[el.id()] = got["standard"]
            else:
                got = pc.straight(*mesh, od, wall)
                m["pipes"].append(got["length_mm"])
                if job["outputs"].get("quantities"):
                    stored = quantities_si(ifc, el).get("Qto_PipeSegmentBaseQuantities", {}).get("Length")
                    if stored and abs(stored[0] * 1000 - got["length_mm"]) > 1:
                        got["problems"].append(f"its length is stored as {stored[0]:.3f} m, measured {got['length_mm'] / 1000:.3f} m")
            if "material" in f and f["material"] not in [x.Name for x in ue.get_materials(el) if x]:
                got["problems"].append(f"isn't of {f['material']}")
            problems += [f"{el.Name} {p}" for p in got["problems"]]
        runs[system.id()] = {e.id() for e in els}
        measured[f["name"]] = m
    pairs, loose = pc.joints(open_at)
    joined = {frozenset(p) for p in pairs}
    for a, b in pairs:  # what meets is connected in the model's own terms too
        linked = {us.get_port_element(q) for p in us.get_ports(ifc.by_id(a)) for q in [us.get_connected_port(p)] if q}
        if ifc.by_id(b) not in linked:
            problems.append(f"{ifc.by_id(a).Name} and {ifc.by_id(b).Name} meet but their ports aren't connected")
        far = [np.linalg.norm(placement_mm(p)[:3, 3] - placement_mm(q)[:3, 3]) for p in us.get_ports(ifc.by_id(a)) for q in [us.get_connected_port(p)]
               if q and us.get_port_element(q) == ifc.by_id(b)]
        if far and max(far) > pc.MEET:
            problems.append(f"{ifc.by_id(a).Name} and {ifc.by_id(b).Name} are connected through ports {max(far):.0f} mm apart")
    for f, system in made:
        mine, floor = runs[system.id()], placement_mm(res.element(f["container"]))[2, 3]
        ends, held = [m for i, m in loose if i in mine], []
        for which in ("from", "to"):
            e = f[which]
            say = f"{f['name']} ({which})"
            if "on" not in e:
                at, way = np.array([float(res.value(c)) for c in e["at_mm"]]) + [0, 0, floor], np.eye(3)["xyz".index(e["facing"][1])] * (1 if e["facing"][0] == "+" else -1)
                hit = [m for m in ends if np.linalg.norm(m["at"] - at) <= 1 and m["facing"] @ way > 0.9999]
                if not hit:
                    problems.append(f"{say}: isn't open at {[round(float(c)) for c in at]} facing {e['facing']}")
                held.append({which: "open end"})
            elif (target := res.element(e["on"])).id() in runs:
                main = runs[target.id()]
                joint = [(b if a in mine else a, a if a in mine else b) for a, b in map(tuple, joined) if len({a, b} & mine) == 1 and len({a, b} & main) == 1]
                near = np.array([float(res.value(c)) for c in e["near_mm"]]) + [0, 0, floor]
                way = np.eye(3)["xyz".index(e["facing"][1])] * (1 if e["facing"][0] == "+" else -1)
                hit = False
                for t, _ in joint:
                    if ue.get_predefined_type(ifc.by_id(t)) == "JUNCTION" and len(open_at[t]) == 3:
                        got = pc.tee(open_at[t], *pc.expected(*sizes[target.id()]))
                        if got["way"] is not None and got["branch"]["facing"] @ way > 0.999 and abs((got["branch"]["at"] - near) @ got["way"]) <= 1:
                            hit = True
                if not hit:
                    problems.append(f"{say}: isn't joined to a tee in {target.Name} at that place")
                held.append({which: f"tee in {target.Name}"})
                continue
            else:
                parts = [p for p in [target, *ue.get_decomposition(target)] if getattr(p, "Representation", None)]
                nozzles = [m for p in parts for m in pc.mouths(*fine(p))]
                tried = sorted(((pc.meets(m, nozzles), k) for k, m in enumerate(ends)), key=lambda r: (len(r[0]["problems"]), r[0].get("gap_mm", 1e9), r[1]))
                got = tried[0][0] if tried else {"problems": ["the run has no open end left"]}
                problems += [f"{say}: {p}" for p in got["problems"][:2]]
                held.append({which: target.Name, **{k: x for k, x in got.items() if k != "problems"}})
                hit = [ends[tried[0][1]]] if tried and not got["problems"] else []
            if "reducer" in e and hit:  # it is the piece at the nozzle, or the one behind the flange there
                last = next(i for i, m in loose if m is hit[0])
                near = [styles[i] for i in mine if i in styles and (i == last or frozenset((i, last)) in joined)]
                if e["reducer"] not in near:
                    problems.append(f"{say}: has {'a reducer that is ' + str(near[0]) if near else 'no reducer'} there, expected {e['reducer']}")
                held[-1]["reducer"] = near[0] if near else None
            ends = [m for m in ends if not any(m is h for h in hit)]
        for m in ends:
            loose_ends.append(f"{f['name']} is open at {[round(float(c)) for c in m['at']]}, where nothing joins it")
        mesh_of = {ifc.by_id(i).Name: i for i in mine if i in valves}
        standards = {faces[i] for i, _ in loose if i in mine and faces.get(i)} or {"PN16"}
        od, wall = pc.expected(*sizes[system.id()])
        for v in f.get("valves", []):
            el = mesh_of.pop(v["name"], None)
            if el is None:
                problems.append(f"{f['name']} has no valve {v['name']}")
                continue
            measured_as = next((n for n in pc.FACES for m in open_at[el][:1] if m["bolts"] and abs(pc.FACES[n][int(f['size'].upper()[2:])][1] - m["bolts"][0]) < 1.5), None)
            want = {"kind": v["kind"], "standard": v.get("flange") or (measured_as if measured_as in standards else min(standards)),
                    **{k: value(v, f"{k}_mm") for k in ("length", "height") if f"{k}_mm" in v}}
            along = open_at[el][0]["facing"] if open_at[el] else np.eye(3)[0]
            if "stem" in v:
                want["stem"] = np.eye(3)["xyz".index(v["stem"][1])] * (1 if v["stem"][0] == "+" else -1)
            else:
                up = np.eye(3)[2 if abs(along[2]) < 0.9 else 0]
                want["stem"] = (up - (up @ along) * along) / np.linalg.norm(up - (up @ along) * along)
            got = pc.valve(*valves[el], od, wall, f["size"], want)
            if ue.get_predefined_type(ifc.by_id(el)) != pc.USES[v["kind"]]:
                got["problems"].append(f"is a {ue.get_predefined_type(ifc.by_id(el))} valve in the model, expected {pc.USES[v['kind']]}")
            if sum(el in p for p in joined) != 2:
                got["problems"].append(f"is bolted to {sum(el in p for p in joined)} flanges, expected 2")
            near = np.array([float(res.value(c)) for c in v["near_mm"]]) + [0, 0, floor]
            if got["way"] is not None:
                off = abs((got["at"] - near) @ got["way"])
                if off > 1:
                    got["problems"].append(f"sits {off:.0f} mm along the pipe from where the job puts it")
                nearest = min((pc.away(near, [m["at"] for m in open_at[i]]) for i in mine if len(open_at[i]) == 2 and i not in styles and i not in faces
                               and i not in valves and ue.get_predefined_type(ifc.by_id(i)) != "BEND"), default=np.inf)
                if np.linalg.norm(got["at"] - near) > nearest + 1:
                    got["problems"].append("isn't on the straight nearest to where the job puts it")
            problems += [f"{v['name']} {p}" for p in got["problems"]]
            measured[f["name"]]["valves"].append(f"{v['name']} {v['kind']} {got['standard']} {got['length_mm']:g} mm {f['size'].upper()}")
        problems += [f"{f['name']} has a valve {n} the job doesn't ask for" for n in mesh_of]
        moves = [{k.removesuffix("_mm"): [float(res.value(c)) + (floor if i == 2 else 0) for i, c in enumerate(x)] if k == "at_mm"
                  else x if k == "diagonal" else float(res.value(x)) + (floor if k == "z_mm" else 0) for k, x in m.items()} for m in f.get("via", [])]
        asked = sum("reducer" in f[w] for w in ("from", "to"))
        if asked != sum(i in styles for i in mine):
            problems.append(f"{f['name']} has {sum(i in styles for i in mine)} reducers, expected {asked}")
        missed = pc.moves_missed([m for i in mine for m in open_at[i]], moves, pc.BENDS[int(f["size"].upper().replace("DN", ""))])
        problems += [f"{f['name']} doesn't follow its move {x}" for x in missed]
        m = measured[f["name"]]
        warnings += [f"{f['name']} has a bend of {a} degrees: no standard fitting has that, so it must be cut from a 90 degree one" for a in pc.odd_bends(m["bends"])]
        rows.append({"pipe": f["name"], "size": f["size"], "pipe_m": round(sum(m["pipes"]) / 1000, 3), "bends": len(m["bends"]), "tees": m["tees"],
                     "flanges": m["flanges"], **{k: m[k] for k in ("reducers", "valves") if m[k]}, "ends": held})
    every = set().union(*runs.values())
    group = {i: s for s, ids in runs.items() for i in ids}
    links = {i: {i} for i in every}
    for a, b in map(tuple, joined):  # what hangs together
        whole = links[a] | links[b]
        for i in whole:
            links[i] = whole
    for s, ids in runs.items():
        if ids and len({frozenset(links[i]) for i in ids}) > 1:
            problems.append(f"{ifc.by_id(s).Name} is in {len({frozenset(links[i]) for i in ids})} separate pieces")
    margins = {s.GlobalId: (f, s, value(f, "hole_margin_mm")) for f, s in made if "hole_margin_mm" in f}
    for f, s, margin in margins.values():
        straights = [[x["at"] for x in open_at[i]] for i in runs[s.id()] if len(open_at[i]) == 2 and ifc.by_id(i).is_a("IfcFlowSegment")]
        cut = [(rel.RelatingBuildingElement, rel.RelatedOpeningElement) for rel in ifc.by_type("IfcRelVoidsElement")
               if rel.RelatedOpeningElement.Name == f"Hole for {f['name']}"]
        next(r for r in rows if r["pipe"] == f["name"])["holes"] = sorted(host.Name or host.is_a() for host, _ in cut)
        for host, op in cut:
            problems += [f"{f['name']}: its hole in {host.Name or host.is_a()} {x}" for x in
                         pc.hole(shape_mm(op)[0], straights, pc.expected(f["size"], value(f, "wall_mm") if "wall_mm" in f else None)[0], margin)]
    others = [e for e in scene()["elements"]]
    for f, s in made:
        els = [e for e in others if e.is_a("IfcDiscreteAccessory") and (e.Name or "").startswith(f"{f['name']} support ")]
        props |= {e.id() for e in els}
        if "supports" not in f:
            problems += [f"{e.Name} isn't asked for" for e in els]
            continue
        mine, name = runs[s.id()], f["name"]
        od, dn = pc.expected(*sizes[s.id()])[0], int(f["size"].upper().replace("DN", ""))
        spacing = value(f["supports"], "spacing_mm") if "spacing_mm" in f["supports"] else pc.SPANS[dn]
        if spacing > pc.SPANS[dn]:
            warnings.append(f"{name}: supports up to {spacing:g} mm apart, more than the usual {pc.SPANS[dn]} mm for steel pipe of this size with water")
        straights = [i for i in mine if len(open_at[i]) == 2 and ifc.by_id(i).is_a("IfcFlowSegment")]
        way = pc.way_along({i: ("bend" if i in arcs else "other", [x["at"] for x in open_at[i]], arcs.get(i)) for i in mine}, list(map(tuple, joined)))
        near = scene()["tree"].clash_clearance_many(els, others, clearance=0.002, check_all=True) if els else []
        into = scene()["tree"].clash_intersection_many(els, others, tolerance=0.001, check_all=True) if els else []
        spots, found = [], []
        for e in els:
            got = pc.support(*fine(e), [[x["at"] for x in open_at[i]] for i in straights], od)
            problems += [f"{e.Name} {p}" for p in got["problems"]]
            pipe = straights[got["on"]] if got["on"] is not None else None
            meets = lambda hits: {h.b.id() if h.a.id() == e.id() else h.a.id() for h in hits if e.id() in (h.a.id(), h.b.id())} - {e.id(), pipe}  # noqa: B023,E731
            touched = [ifc.by_id(i) for i in meets(near) | meets(into)]
            kinds = {"above"} if got["over"] else {"floor", "wall"}
            holds = {"above": ("IfcSlab", "IfcRoof", "IfcBeam"), "floor": ("IfcSlab", "IfcFooting", "IfcBeam"), "wall": ("IfcWall",)}
            kind = next((k for k in ("above", "floor", "wall") if k in kinds and any(t.is_a(c) for t in touched for c in holds[k])), None)
            if kind is None:
                problems.append(f"{e.Name} touches no floor, wall, roof or beam that could hold it")
            elif f["supports"].get("from", kind) != kind:
                problems.append(f"{e.Name} is held from {kind}, expected {f['supports']['from']}")
            found.append(kind)
            problems += [f"{e.Name} runs into {ifc.by_id(i).Name or ifc.by_id(i).is_a()}" for i in meets(into)]
            if got["problems"] or kind is None or meets(into):
                flagged.add(e.id())
            if pipe is not None:
                spots.append(pc.station(way, pipe, got["at"]))
        held = ["on" in f["from"], "on" in f["to"]]
        if held[0] != held[1]:  # which end of the way is the open one?
            e = f["to" if held[0] else "from"]
            free = np.array([float(res.value(c)) for c in e["at_mm"]]) + [0, 0, placement_mm(res.element(f["container"]))[2, 3]]
            held = [np.linalg.norm(way["order"][0][2] - free) > 1, np.linalg.norm(way["order"][-1][3] - free) > 1]
        problems += [f"{name}: {p}" for p in pc.far_apart(spots, way["long"], held, spacing)]
        measured[name]["supports"] = [k or "held by nothing" for k in found]
        next(r for r in rows if r["pipe"] == name)["supports"] = measured[name]["supports"]
    hits = scene()["tree"].clash_intersection_many([ifc.by_id(i) for i in every], others, tolerance=0.001, check_all=True) if every else []
    seen = set()
    for h in hits:
        a, b = h.a.id(), h.b.id()
        a, b = (a, b) if a in every else (b, a)
        if a == b or b in props or frozenset((a, b)) in joined or frozenset((a, b)) in seen:
            continue
        seen.add(frozenset((a, b)))
        name, other = ifc.by_id(group[a]).Name, ifc.by_id(b)
        if b not in every and any(other.is_a(c) for c in ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcCurtainWall")):
            say = f"{name} goes through {other.Name or other.is_a()}: "
            if ifc.by_id(group[a]).GlobalId in margins:  # the job asked for its holes to be cut
                problems += [say + "no hole is cut there, or it is too small"] if say + "no hole is cut there, or it is too small" not in problems else []
            else:
                warnings += [say + "it needs an opening there"] if say + "it needs an opening there" not in warnings else []
        else:
            problems.append(f"{ifc.by_id(a).Name} runs into {other.Name or other.is_a()} ({h.distance * 1000:.0f} mm)")
            flagged.add(a)
    problems = ways_round(problems) + problems
    problems += pc.list_problems(pc.read_list(folder / "pipes.csv"), measured)
    problems += loose_ends  # last: mostly what follows from the faults above
    return not problems, {"pipes": rows, "joints": len(pairs), "problems": problems[:12], "found": len(problems), **({"warnings": warnings[:12]} if warnings else {})}


def ways_round(problems):
    """What the worker suggests for the runs these problems are about: untested here, the next run of the job is measured like any other."""
    return [f"{name}: {say}" for name, say in native.get("ways_round", {}).items() if any(p.startswith(f"{name} ") for p in problems)]


def c_clearance():
    """The free space the job asks for beside equipment: nothing in the way, other than what `ignore` names."""
    import pipecheck as pc
    rows, ok = [], True
    for item in v["clearance"]:
        el = res.element(item["around"])
        parts = [p for p in [el, *ue.get_decomposition(el)] if p.id() in scene()["mesh"]]
        if not parts:
            raise ValueError(f"{item['around']} has no geometry to keep space around")
        m = placement_mm(el)
        if abs(m[2, 2] - 1) > 1e-6:
            raise ValueError(f"{el.Name}: space can only be kept beside something that stands upright")
        own = lambda verts: (verts - m[:3, 3]) @ m[:3, :3]  # noqa: E731
        verts = np.vstack([own(scene()["mesh"][p.id()][0]) for p in parts])
        st = storey_of(el)
        floor = (placement_mm(st)[2, 3] if st else 0) - m[2, 3]
        skip = {p.id() for p in parts} | ({e.id() for e in sel.filter_elements(ifc, item["ignore"])} if "ignore" in item else set())
        for zone in pc.zones(verts.min(0), verts.max(0), item["sides"], item["distance_mm"], floor, item.get("height_mm", 2000)):
            there = []
            for e in scene()["elements"]:
                if e.id() not in skip:
                    far = pc.reaches(own(scene()["mesh"][e.id()][0]), scene()["mesh"][e.id()][1], zone["lo"], zone["hi"])
                    if far:
                        there.append((far, e.Name or e.is_a()))
                        flagged.add(e.id())
            ok &= not there
            rows.append({"around": el.Name, "side": zone["side"], "distance_mm": item["distance_mm"], "ok": not there,
                         **({"in_the_way": [f"{n} ({s:.0f} mm of it)" for s, n in sorted(there, reverse=True)[:8]]} if there else {})})
    ways = ways_round([t for r in rows for t in r.get("in_the_way", [])])
    return ok, {"zones": rows, **({"problems": ways} if ways else {})}


flagged = set()  # entity ids the layout check points at: red in the previews


def c_layout():
    """Floating, wrong storey, outside the building, far away (layoutcheck.py), for what this job made or moved."""
    from layoutcheck import TOUCH_MM, findings
    want = v.get("layout")
    s = scene()
    skip = {e.id() for e in sel.filter_elements(ifc, want["ignore"])} if want is not None and want.get("ignore") else set()
    storeys = {st.id(): float(placement_mm(st)[2, 3]) for st in ifc.by_type("IfcBuildingStorey")}
    items = []
    for el in s["elements"]:
        verts = s["mesh"][el.id()][0]
        st, whole = storey_of(el), ue.get_aggregate(el)
        items.append({"id": el.id(), "name": el.Name or el.GlobalId, "class": el.is_a(), "lo": verts.min(0), "hi": verts.max(0),
                      "storey": st.id() if st else None,
                      "group": whole.id() if whole is not None and whole.is_a("IfcElement") else None})
    contacts = []
    if len(items) > 1:
        every, tree = s["elements"], s["tree"]
        near = tree.clash_clearance_many(every, every, clearance=TOUCH_MM / 1000, check_all=True)
        into = tree.clash_intersection_many(every, every, tolerance=0.0, check_all=True)  # clearance skips these
        contacts = list({(h.a.id(), h.b.id()) for h in (*near, *into) if h.a.id() != h.b.id()})
    for rel in ifc.by_type("IfcRelFillsElement"):  # a door or window is held by the wall its opening is in
        hosts = [r.RelatingBuildingElement.id() for r in rel.RelatingOpeningElement.VoidsElements]
        contacts += [(rel.RelatedBuildingElement.id(), h) for h in hosts]
    own = own_ids()
    only = ({it["id"] for it in items} if own is None else own) - skip
    found = findings(items, contacts, storeys, only)
    flagged.update(f.pop("id") for f in found)
    return want is None or len(found) <= want.get("max", 0), {  # {} asks for none at all
        "elements": len(items), "warnings" if want is None else "findings": found[:20], "found": len(found)}


def c_bonsai_and_preview():
    import bpy
    t = time.time()
    for o in list(bpy.data.objects):  # drop the startup scene (cube, light, camera)
        bpy.data.objects.remove(o, do_unlink=True)
    enable_bonsai()
    bpy.ops.bim.load_project(filepath=str(model_path))
    loaded = {}
    for o in bpy.data.objects:
        props = getattr(o, "BIMObjectProperties", None)
        if props and props.ifc_definition_id:
            loaded[props.ifc_definition_id] = o
    need = [p for p in ifc.by_type("IfcProduct") if p.Representation and p.is_a() not in NOT_LOADED]
    missing = [f"{p.is_a()}/{p.Name}" for p in need if p.id() not in loaded]
    detail = {"products_with_geometry": len(need), "loaded": len(need) - len(missing), "missing": missing[:10],
              "seconds": round(time.time() - t, 1)}
    checks["bonsai_loads"] = {"ok": not missing, **detail}
    previews = {}
    if job["outputs"].get("preview", True):
        shown = [loaded[p.id()] for p in need if p.id() in loaded]
        tint({loaded[p.id()]: f"{p.is_a()} {getattr(p, 'PredefinedType', None) or ''}" for p in need if p.id() in loaded}, {loaded[i] for i in flagged if i in loaded})
        ok, why = render_preview(folder / "preview.png", shown)
        previews["preview.png"] = {"ok": ok, "detail": why, "frames": "whole model"}
        named = [e for k, e in aliases.items() if k not in ("project", "site", "building", "body") and e.is_a("IfcProduct")]
        named += [p for e in aliases.values() if e.is_a("IfcSystem") for r in e.IsGroupedBy for p in r.RelatedObjects]  # a pipe run's pieces
        named += [p for e in named if not getattr(e, "Representation", None) for p in (ue.get_parts(e) or [])]  # assemblies: their parts
        focus_ids = {e.id() for e in named if getattr(e, "Representation", None)}
        focus = [loaded[i] for i in focus_ids if i in loaded]
        if focus and len(focus) < len(shown):
            ok2, why2 = render_preview(folder / "preview_focus.png", focus, isolate=True)
            previews["preview_focus.png"] = {"ok": ok2, "detail": why2, "frames": "elements this job named, others hidden"}
        if shown:
            floors = [placement_mm(st)[2, 3] / 1000 for st in ifc.by_type("IfcBuildingStorey")]
            ok3, why3 = render_sheet(folder / "preview_sheet.png", shown, min(floors, default=None))
            previews["preview_sheet.png"] = {"ok": ok3, "detail": why3, "frames": "whole model from four sides"}
        checks["preview"] = {"ok": all(p["ok"] for p in previews.values()), "files": previews}


try:
    check("schema_valid", c_schema)
    check("aliases_present", c_aliases)
    if job["document_type"] == "ifc_edit":
        check("base_preserved", c_base_preserved)
    if any(f["op"] == "move_wall" for f in job["features"]):
        check("moves", c_moves)
    if any(f["op"] == "add_storey" for f in job["features"]):
        check("new_storey", c_new_storey)
    if any(f["op"] == "remove_wall" for f in job["features"]):
        check("taken_out", c_taken_out)
    if any(f["op"] == "split_room" for f in job["features"]):
        check("split_room", c_split_room)
    if any(f["op"] == "change_opening" for f in job["features"]):
        check("openings", c_openings)
    if ifc.by_type("IfcRelFillsElement"):
        check("doors_and_windows", c_doors_and_windows)
    for key, fn in (("expect_counts", c_counts), ("expect_props", c_props), ("expect_bbox_mm", c_bbox),
                    ("step_match", c_step_match), ("expect_quantities", c_quantities), ("clash", c_clash), ("clearance", c_clearance), ("ids", c_ids)):
        if key in v:
            check(key, fn)
    if any(f["op"] in ("insert_step", "insert_assembly") for f in job["features"]):
        check("step_parts", c_step_parts)
    if job["outputs"].get("quantities"):
        check("quantities_csv", c_quantities_csv)
    if job["outputs"].get("step"):
        check("step_export", c_step_export)
    if swing_jobs() or native.get("door_swings"):
        check("door_swings", c_door_swings)
    for op, name, fn in (("column", "columns", c_columns), ("beam", "beams", c_beams), ("stair", "stairs", c_stairs), ("ramp", "ramps", c_ramps), ("railing", "railings", c_railings), ("roof", "roofs", c_roofs), ("dormer", "dormers", c_dormers), ("roof_window", "roof_windows", c_roof_windows), ("slab_opening", "slab_openings", c_slab_openings),
                         ("curved_wall", "curved_walls", c_curved_walls), ("pipe", "pipes", c_pipes)):
        if native.get("built", {}).get(op) or of_kind(op):
            check(name, fn)
    if job["outputs"].get("drawings"):
        check("drawings", c_drawings)
        if sheets:
            check("schedule", c_schedule)
            check("dxf", c_dxf)
        if sheets.get("views") and any(e.is_a(k) for e in scene()["elements"] for k in ("IfcDistributionElement", "IfcFurnishingElement", "IfcTransportElement", "IfcBuildingElementProxy")):
            check("equipment", c_equipment)
        if sheets and (machines() or sheets["lists"]):
            check("equipment_names", c_equipment_names)
        if sheets.get("plans") and loose_members():
            check("beam_plans", c_beam_plans)
        if sheets.get("plans") and (ifc.by_type("IfcRampFlight") or ifc.by_type("IfcRamp")):
            check("ramp_plans", c_ramp_plans)
        if sheets.get("plans") and (ifc.by_type("IfcWindow") or ifc.by_type("IfcDoor")):
            check("high_windows", c_high_windows)
        if sheets.get("plans") and pipe_lines():
            check("pipe_plans", c_pipe_plans)
        if any(v["kind"] != "plan" for v in sheets.get("views", ())) and pipe_lines():
            check("pipe_views", c_pipe_views)
        if sheets.get("views") and pipe_lines():
            check("pipe_heights", c_pipe_heights)
        if "isometrics" in sheets and (sheets["isometrics"] or of_kind("pipe") or (native.get("drawings") or {}).get("isometrics_left_out")):
            check("isometrics", c_isometrics)
    check("layout", c_layout)
    progress("verify", "bonsai_and_preview")
    try:
        c_bonsai_and_preview()
    except Exception as exc:
        checks.setdefault("bonsai_loads", {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    failed = [k for k, c in checks.items() if not c["ok"]]
    write_json(folder / "evidence.json", {"status": "PASS" if not failed else "FAIL", "failed": failed, "checks": checks,
                                          "seconds": round(time.time() - START, 2)})
    progress("done", "PASS" if not failed else "FAIL " + ",".join(failed))
except Exception:
    write_json(folder / "evidence.json", {"status": "ERROR", "failed": ["verifier"], "checks": checks,
                                          "error": traceback.format_exc()[-1500:]})
    raise SystemExit(1)
