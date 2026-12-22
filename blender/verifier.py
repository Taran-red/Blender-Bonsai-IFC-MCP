"""Generic verifier: a fresh Blender process reopens the saved model and checks it. Writes evidence.json.

Always checked: schema validity, every named element present, (ifc_edit) every base element kept unless removed by the
job, Bonsai loads every product that has geometry, preview renders and is not blank.
From the job's `validation` block: expect_counts, expect_props, expect_bbox_mm, step_match, clash, ids.
From the job itself: door_swings (every door the job gave an operation_type), drawings (outputs.drawings).
stairs, roofs and slab_openings (every one the job made, measured with elementcheck.py).
Always reported: layout (floating, in the wrong storey, outside or far away). It only fails the job when the job's
validation asks it to; otherwise its findings are warnings.
"""
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (Resolver, cli, enable_bonsai, progress, quantities_si, render_preview, render_sheet,  # noqa: E402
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


def shape_mm(el, world=True):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", world)
    # Measuring, not drawing: the default 0.5 rad mesh undercuts small curved parts (a D114 pipe measured 113.2 mm).
    s.set("mesher-angular-deflection", 0.05)
    s.set("mesher-linear-deflection", 0.0001)
    sh = ifcopenshell.geom.create_shape(s, el)
    verts = np.array(sh.geometry.verts).reshape(-1, 3) * 1000.0
    faces = np.array(sh.geometry.faces).reshape(-1, 3)
    return verts, faces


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
    unexpected = sorted(gone_products - set(native.get("removed", [])))
    allowed = v.get("allow_removed", 0)
    return not unexpected and len(gone_products) <= allowed, {
        "base_products": sum(1 for e in base.by_type("IfcProduct")), "removed_products": len(gone_products),
        "allowed": allowed, "unexpected_missing": unexpected[:10]}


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


def c_step_match():
    rows, ok = [], True
    for item in v["step_match"]:
        top = res.element(item["element"])
        facts = json.loads((folder / "inputs" / f"{item['dependency']}.facts.json").read_text(encoding="utf-8"))
        # An IfcElementAssembly from insert_assembly: check every part against its own solid.
        targets = [top] if ue.get_pset(top, "BlenderMCP_Source") else (ue.get_parts(top) or [top])
        for el in targets:
            source = ue.get_pset(el, "BlenderMCP_Source") or {}
            pick = item["solid"] if "solid" in item and len(targets) == 1 else source.get("Solid", 0)
            solid = facts["solids"][pick]
            faceted = source.get("Geometry") == "faceted"
            surf = {}
            for fc in (x for x in ifc.traverse(el.Representation) if x.is_a("IfcAdvancedFace")):
                k = {"IfcPlane": "PLANE", "IfcCylindricalSurface": "CYLINDER", "IfcConicalSurface": "CONE",
                     "IfcSphericalSurface": "SPHERE", "IfcToroidalSurface": "TORUS"}.get(fc.FaceSurface.is_a(), "BSPLINE" if "BSpline" in fc.FaceSurface.is_a() else fc.FaceSurface.is_a())
                surf[k] = surf.get(k, 0) + 1
            want_faces = {("BSPLINE" if "BSPLINE" in k or "BEZIER" in k else k): n for k, n in solid["face_types"].items()}
            verts, tri = shape_mm(el, world=False)
            vol = abs(np.einsum("ij,ij->i", verts[tri[:, 0]], np.cross(verts[tri[:, 1]], verts[tri[:, 2]])).sum() / 6)
            rel = abs(vol - solid["volume_mm3"]) / solid["volume_mm3"]
            size = (verts.max(0) - verts.min(0)).tolist()
            bb_err = max(abs(x - y) for x, y in zip(sorted(size), sorted(solid["bbox_mm"])))
            # A faceted solid (IFC2X3 target, or a surface 0.8 can't write exactly) has no exact faces to compare.
            good = (faceted or surf == want_faces) and rel <= item.get("volume_rel_tol", 0.01) and bb_err <= item.get("bbox_tol_mm", 0.5)
            ok &= good
            rows.append({"element": str(item["element"]) if len(targets) == 1 else el.Name, "ok": good, "geometry": "faceted" if faceted else "exact",
                         "part": source.get("SourcePart"), "exact_faces": surf, "want_faces": want_faces,
                         "volume_mm3": round(vol, 1), "want_volume_mm3": round(solid["volume_mm3"], 1), "volume_rel_err": round(float(rel), 5),
                         "bbox_mm": [round(x, 2) for x in size], "want_bbox_mm": solid["bbox_mm"]})
    return ok, {"rows": rows}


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


def c_step_export():
    """The worker's STEP file, read back by OpenCASCADE in the sidecar: one part per exported element (matched by
    the GlobalId in its name), each with the IFC element's volume and size as measured here."""
    import re
    import uuid
    import ifcopenshell.guid
    exported = native.get("step_export") or {}
    path = folder / "step_readback.json"
    if not path.is_file():
        return False, {"error": "no step_readback.json: the STEP file could not be read back"}
    back = json.loads(path.read_text(encoding="utf-8"))
    by_guid = {}
    for p in back["parts"]:
        m = re.match(r"product-([0-9a-f-]{36})-body", p["label"] or "")
        if m:
            by_guid.setdefault(ifcopenshell.guid.compress(uuid.UUID(m.group(1)).hex), []).append(p)
    rows, missing, worst = [], [], 0.0
    for guid in exported.get("guids", []):
        parts = by_guid.get(guid)
        el = ifc.by_guid(guid)
        if not parts:
            missing.append(el.Name or guid)
            continue
        verts, tri = shape_mm(el)
        vol = abs(np.einsum("ij,ij->i", verts[tri[:, 0]], np.cross(verts[tri[:, 1]], verts[tri[:, 2]])).sum() / 6)
        got_vol = sum(p["volume_mm3"] for p in parts)
        size = (verts.max(0) - verts.min(0)).tolist()
        lo = [min(p["min_mm"][i] for p in parts) for i in range(3)]
        hi = [max(p["min_mm"][i] + p["bbox_mm"][i] for p in parts) for i in range(3)]
        rel = abs(got_vol - vol) / max(vol, 1e-9)
        size_err = max(abs((h - l) - s_) for h, l, s_ in zip(hi, lo, size))
        worst = max(worst, rel)
        good = rel <= 0.01 and size_err <= 1.0
        rows.append({"element": el.Name, "ok": good, "volume_rel_err": round(rel, 5), "size_err_mm": round(size_err, 3),
                     "faces": sum(p["faces"] for p in parts)})
    ok = bool(rows) and not missing and all(r["ok"] for r in rows) and len(back["parts"]) == sum(len(v) for v in by_guid.values())
    return ok, {"file": back["file"], "unit": exported.get("unit"), "parts": len(back["parts"]), "elements": len(rows),
                "missing": missing[:10], "max_volume_rel_err": round(worst, 5), "rows": [r for r in rows if not r["ok"]][:10] or rows[:5]}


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
        wall_x = hm[:3, 0] / np.linalg.norm(hm[:3, 0])
        wall_left = np.cross([0.0, 0.0, 1.0], wall_x)
        open_dir = dm[:3, 1] / np.linalg.norm(dm[:3, 1])
        side = "left" if open_dir @ wall_left > 0.99 else "right" if open_dir @ wall_left < -0.99 else "neither"
        row["opens_to"] = side
        if side != fill.get("opens_to", "left"):
            problems.append(f"door {name!r} opens to the wall's {side} side, the job asked for {fill.get('opens_to', 'left')}")
        left = fill["operation_type"] == "SINGLE_SWING_LEFT"
        hinge_local = np.array([lo[0] if left else hi[0], 0.0, 0.0, 1.0])
        hinge_along = float((dm @ hinge_local)[:3] @ wall_x - hm[:3, 3] @ wall_x)
        along = float(res.value(f["offset_mm"]))
        far = (not left) != (fill.get("opens_to", "left") == "right")  # hinge on the jamb farther from the wall's start
        expect = along + width if far else along
        row["hinge_along_wall_mm"] = round(hinge_along, 1)
        if abs(hinge_along - expect) > 1:
            problems.append(f"door {name!r}: hinge {hinge_along:.0f} mm along its wall, expected {expect:.0f} mm")
        rows.append(row)
    return not problems and bool(want), {"doors": rows, "problems": problems[:12]}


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
    unit_mm = uu.calculate_unit_scale(ifc) * 1000.0
    shapes = {}

    def shape(el):
        if el.id() not in shapes:
            try:
                shapes[el.id()] = shape_mm(el)[0]
            except Exception:
                shapes[el.id()] = None
        return shapes[el.id()]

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

    for view in views:
        doc = minidom.parse(str(folder / view["file"]))
        tops = [g for g in doc.documentElement.childNodes if g.nodeType == 1 and g.tagName == "g"
                and g.getAttribute("class") in ("IfcBuildingStorey", "section")]
        if len(tops) != 1:
            problems.append(f"{view['file']} holds {len(tops)} views, expected 1")
            continue
        group = tops[0]
        titles = [t.firstChild.data for t in doc.getElementsByTagName("text")
                  if t.getAttribute("class") == "t1" and t.firstChild]
        if titles != [view["name"]]:
            problems.append(f"{view['file']}: titled {titles}, recorded as {view['name']!r}")
        if view["kind"] == "plan" and group.getAttribute("ifc:guid") != view["storey"]:
            problems.append(f"{view['file']}: drawn for storey {group.getAttribute('ifc:guid')}, recorded {view['storey']}")
        u, w = axes(group)
        row = {"view": view["name"], "file": view["file"]}
        a = b = None
        if view["kind"] in ("plan", "section"):
            fits = []
            for g in group.getElementsByTagName("g"):
                guid = g.getAttribute("ifc:guid")
                if not guid or not g.getAttribute("class").startswith(FITTED):
                    continue
                el = ifc.by_guid(guid)
                pts = []
                for p in g.getElementsByTagName("path"):
                    pts += dr.path_points(p.getAttribute("d")) or []
                verts = shape(el)
                if not pts or verts is None:
                    continue
                pu, pw = verts @ u / scale, verts @ w / scale  # paper mm, before the view's offset
                pts = np.array(pts)
                fits.append((el, pts[:, 0].min(), pts[:, 1].min(), pts[:, 0].max(), pts[:, 1].max(), pu.min(), pu.max(), pw.min(), pw.max()))
            if not fits:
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
    else:
        problems.append("no drawings.pdf")
    return not problems and bool(views), {"scale": f"1:{scale}", "views": len(views), "problems": problems[:12],
                                          "rendered": rendered, "rows": rows}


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
    return own


def built(op):
    """(feature, element) for every feature of this op, in job order."""
    want, got = [f for f in job["features"] if f["op"] == op], native.get("built", {}).get(op, [])
    if len(want) != len(got):
        raise ValueError(f"the job has {len(want)} {op} feature(s), the worker recorded {len(got)}")
    return [(f, ifc.by_guid(g)) for f, g in zip(want, got)]


def value(f, key, default=0.0):
    return float(res.value(f[key])) if key in f else float(default)


def frame(f, at, turn):
    """World mm -> the feature's own axes, worked out from the job: origin at `at` on its storey + base_mm."""
    x, y = (float(res.value(c)) for c in f[at])
    a = np.radians(value(f, turn))
    turned = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    origin = np.array([x, y, placement_mm(res.element(f["container"]))[2, 3] + value(f, "base_mm")])
    return lambda verts: (verts - origin) @ turned


def solids(el, local):
    """All of an element's parts as one mesh in its own axes, and their entity ids."""
    parts = [p for p in (ue.get_parts(el) or [el]) if p.id() in scene()["mesh"]]
    vs, fs, n = [], [], 0
    for p in parts:
        verts, tri = scene()["mesh"][p.id()]
        vs.append(local(verts))
        fs.append(tri + n)
        n += len(verts)
    return np.vstack(vs), np.vstack(fs), {p.id() for p in parts}


def c_stairs():
    """Each stair as the job describes it: every step's height, its length and width, clear headroom over every tread.
    Hard-to-walk proportions and a top with no floor are warnings."""
    import elementcheck as ec
    rows, problems, warnings = [], [], []
    for f, el in built("stair"):
        name, height, width, going = f["name"], value(f, "height_mm"), value(f, "width_mm"), value(f, "going_mm", 280)
        turn, aside = frame(f, "start_mm", "direction_deg"), {"left": width / 2, "right": -width / 2}.get(f.get("align"), 0.0)
        def local(verts, turn=turn, aside=aside): return turn(verts) - [0, aside, 0]
        verts, tri, own = solids(el, local)
        flight = ue.get_parts(el)[0]
        risers = getattr(flight, "NumberOfRisers", None) or getattr(flight, "NumberOfRiser", None)
        asked = int(value(f, "risers")) if "risers" in f else int(np.ceil(height / 180 - 1e-9))
        if risers != asked:
            problems.append(f"{name}: the model says {risers} risers, expected {asked}")
        m = ec.stair(verts, tri, asked, height, going, width)
        problems += [f"{name}: {p}" for p in m.pop("problems")]
        run, others = (asked - 1) * going, {}
        for e in scene()["elements"]:
            if e.id() not in own:
                w = local(scene()["mesh"][e.id()][0])
                lo, hi = w.min(0), w.max(0)
                if hi[0] > 0 and lo[0] < run + 100 and hi[1] > -width / 2 and lo[1] < width / 2 and hi[2] > 1:
                    others[e.Name or e.GlobalId] = (w, scene()["mesh"][e.id()][1])
        room, least = ec.headroom(asked, height, going, width, others), value(f, "min_headroom_mm", 2000)
        low = ec.too_low(room, least)
        room.pop("by_tread")
        if low:
            problems.append(f"{name}: less than {least:.0f} mm of headroom over treads {low[0]} to {low[1]} of {asked - 1} "
                            f"({(low[0] - 1) * going:.0f} to {low[1] * going:.0f} mm along the stair); the least is "
                            f"{room['min_mm']:.0f} mm, under {room['over']!r}: open it there with slab_opening, or move the stair")
        floor = ec.arrives(run, height, width, others)
        if floor is None:
            warnings.append(f"{name}: no floor level with the top of the stair just past its end ({height:.0f} mm up, {run:.0f} mm along)")
        warnings += [f"{name}: {w}" for w in ec.comfort(height / asked, going)]
        rows.append({"stair": name, "risers": risers, **m, "length_mm": round(run, 1), "headroom": room, "arrives_at": floor})
    return not problems, {"stairs": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


def c_roofs():
    """Each roof as the job describes it: one slab thickness over every point of the building, at the asked pitch,
    thickness and overhang. Anything that sticks through it is a warning."""
    import elementcheck as ec
    rows, problems, warnings = [], [], []
    for f, el in built("roof"):
        verts, tri, own = solids(el, frame(f, "corner_mm", "rotation_z_deg"))
        length, width = (float(res.value(c)) for c in f["size_mm"])
        m = ec.roof(verts, tri, f["shape"], length, width, value(f, "pitch_deg"), value(f, "thickness_mm"),
                    value(f, "overhang_mm"), ridge=f.get("ridge"), low_side=f.get("low_side"))
        problems += [f"{f['name']}: {p}" for p in m.pop("problems")]
        mine, rest = [e for e in scene()["elements"] if e.id() in own], [e for e in scene()["elements"] if e.id() not in own]
        hits = scene()["tree"].clash_intersection_many(mine, rest, tolerance=0.001, check_all=True) if rest else []
        through = sorted({ifc.by_id(i).Name or str(i) for h in hits for i in (h.a.id(), h.b.id()) if i not in own})
        if through:
            warnings.append(f"{f['name']}: these stick into the roof: {', '.join(through[:8])}")
        if job["outputs"].get("quantities"):  # sizes along the slope, as the mesh has them
            for p in ue.get_parts(el):
                qto = {k: q[0] for k, q in quantities_si(ifc, p).get("Qto_SlabBaseQuantities", {}).items()}
                if not qto:
                    continue  # outputs.quantities selected other elements
                pv, pt = scene()["mesh"][p.id()]
                n = np.cross(pv[pt[:, 1]] - pv[pt[:, 0]], pv[pt[:, 2]] - pv[pt[:, 0]]) / 2e6
                size = np.linalg.norm(n, axis=1)
                want = {"GrossArea": float(size[n[:, 2] > 0.01 * np.maximum(size, 1e-12)].sum())}
                if want["GrossArea"]:
                    want["Depth"] = value(f, "thickness_mm") / 1000
                    if f["shape"] != "hip":  # a rectangle
                        want["Perimeter"] = 2 * (qto.get("Length", 0) + qto.get("Width", 0))
                        want["Length"] = want["GrossArea"] / max(qto.get("Width", 0), 1e-9)
                bad = {k: (round(qto.get(k, 0), 3), round(w, 3)) for k, w in want.items() if abs(qto.get(k, 0) - w) > 0.005 * w}
                if bad:
                    problems.append(f"{p.Name}: quantities don't fit its sloping surface (stored, measured): {bad}")
        rows.append({"roof": f["name"], "planes": len(own), **m})
    return not problems, {"roofs": rows, "problems": problems[:12], **({"warnings": warnings[:12]} if warnings else {})}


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
        named += [p for e in named if not e.Representation for p in (ue.get_parts(e) or [])]  # assemblies: their parts
        focus_ids = {e.id() for e in named if e.Representation}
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
    for key, fn in (("expect_counts", c_counts), ("expect_props", c_props), ("expect_bbox_mm", c_bbox),
                    ("step_match", c_step_match), ("expect_quantities", c_quantities), ("clash", c_clash), ("ids", c_ids)):
        if key in v:
            check(key, fn)
    if job["outputs"].get("quantities"):
        check("quantities_csv", c_quantities_csv)
    if job["outputs"].get("step"):
        check("step_export", c_step_export)
    if swing_jobs() or native.get("door_swings"):
        check("door_swings", c_door_swings)
    for op, name, fn in (("stair", "stairs", c_stairs), ("roof", "roofs", c_roofs), ("slab_opening", "slab_openings", c_slab_openings)):
        if native.get("built", {}).get(op) or any(f["op"] == op for f in job["features"]):
            check(name, fn)
    if job["outputs"].get("drawings"):
        check("drawings", c_drawings)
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
