"""Names of tanks, pumps and other equipment beside them on plans, elevations and sections, and the equipment list: a sheet and
equipment.csv with what each one is, its size and where it stands. pipeplan.py puts the names in place. The verifier finds out itself what
shows and measures the list again (equipnamecheck.py), sharing no code with this."""
import csv
import json
import math
import re

import numpy as np
import shapely

import equipment
import pipeplan
import pipeviews
import schedule

PLACED = set()  # GlobalIds of the STEP parts and assemblies this job put in
CSV_HEAD = ["Name", "Kind", "Size_x_mm", "Size_y_mm", "Size_z_mm", "X_mm", "Y_mm", "Base_mm", "Storey", "GlobalId"]
COLUMNS = (("name", "Name", 44), ("kind", "Kind", 36), ("size", "Size x, y, z", 32), ("x", "x", 14), ("y", "y", 14), ("base", "Base above floor", 20), ("storey", "Storey", 16))
NOTE = "Sizes and places in mm, along the model's x, y and z; x and y are the middle of each one."
SMALLEST = 3.0  # mm of paper: something that shows less than this has no name


def collect(ifc, model, every=False):
    """The equipment this job placed, or all there is: [{"guid", "text" (None without a name), "kind", "ids", "parts": [(verts, faces)], "lo",
    "hi" (world mm), "storey", "level"}], storey by storey, then by name. An assembly is one piece; pipework is no equipment."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up
    out = []
    for el in ifc.by_type("IfcElement"):
        if not every and el.GlobalId not in PLACED or ue.get_aggregate(el):
            continue
        parts = [p for p in ue.get_decomposition(el) if p.is_a("IfcElement") and p.Representation] if el.is_a("IfcElementAssembly") else [el]
        if not any(equipment.is_equipment(p) and not _pipework(p) for p in parts):
            continue
        meshes = [(p.id(), np.array(v, float), np.array(f, int)) for p in parts if p.Representation for v, f in [model.mesh(p)] if len(f)]
        if not meshes:
            continue
        verts = np.concatenate([v for _, v, _ in meshes])
        storey = ue.get_container(el, ifc_class="IfcBuildingStorey")
        kind = f"Assembly of {len(meshes)} part{'s' * (len(meshes) > 1)}" if el.is_a("IfcElementAssembly") else \
            "Equipment" if el.is_a("IfcBuildingElementProxy") else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", el.is_a()[3:]).capitalize()
        out.append({"guid": el.GlobalId, "text": " ".join((el.Name or "").split())[:pipeplan.MOST] or None, "name": " ".join((el.Name or "").split()), "kind": kind,
                    "ids": {i for i, _, _ in meshes}, "parts": [m[1:] for m in meshes], "lo": verts.min(0), "hi": verts.max(0),
                    "storey": (storey.Name or "Storey") if storey else "-",
                    "level": float(up.get_local_placement(storey.ObjectPlacement)[2][3]) * model.unit if storey else 0.0})
    natural = lambda name: [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", name) if t]  # noqa: E731
    return sorted(out, key=lambda e: (round(e["level"]), natural(e["name"])))


def _pipework(el):
    return any(el.is_a(k) for k in ("IfcFlowSegment", "IfcFlowFitting")) or el.is_a("IfcFlowController") and any(
        r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem") for r in el.HasAssignments)


# ---- names on a view

def names(doc, g, kind, storey, items, parts, scale, taken):
    """The names on one view as a group, or None. storey: (its floor, world mm) for a plan; parts: [(id, verts, faces)] of everything, world mm;
    taken: outlines of words and dimension lines. The names without room are written down in the view's group for make() to report."""
    from drawings import pieces_of
    plane, page = json.loads(g.getAttribute("ifc:plane")), json.loads(g.getAttribute("ifc:matrix3"))
    hi = math.inf if kind == "elevation" else 0.0
    spot = lambda q: (page[0][2] + q[0] / scale, page[1][2] - q[1] / scale)  # noqa: E731
    items = [e for e in items if e["text"] and (storey is None or e["hi"][2] > storey + 1)]
    if not items:
        return None
    blockers = pipeviews.Blockers([(i, pipeviews.turned(v, plane), f) for i, v, f in parts])
    runs = []
    for e in items:
        verts = np.concatenate([v for v, _ in e["parts"]])
        faces = np.concatenate([f + n for (_, f), n in zip(e["parts"], np.cumsum([0] + [len(v) for v, _ in e["parts"][:-1]]))])
        shows = pipeviews.box_of(e["ids"], (pipeviews.turned(verts, plane), faces), blockers, spot, hi, cut=True)
        if shows and max(shows[0][2] - shows[0][0], shows[0][3] - shows[0][1]) >= SMALLEST:
            runs.append({"text": e["text"], "guid": e["guid"], "line": e["guid"], "straights": [], "spots": [], "boxes": [shows[0]], "on": shows[1], "within": True,
                         "body": _shape(pipeviews.turned(verts, plane)[faces], spot, hi, shows[0])})
    solids, others = [], []
    for part in g.getElementsByTagName("g"):
        what = part.getAttribute("class")
        edges = [e for p in part.childNodes if p.nodeName == "path" for e in pieces_of(p.getAttribute("d"))]
        soft = "blender-mcp-equipment" in what or "blender-mcp-stair" in what or what.startswith(("IfcSpace", "IfcDoor", "IfcWindow", "IfcStair"))
        if part.getAttribute("ifc:guid") and not soft:
            solids.append(edges)
        elif not what.startswith("IfcSpace"):
            others += edges
    placed = pipeplan.place(runs, solids, others, taken)
    left_out = [r["guid"] for r, t in zip(runs, placed) if not t]
    if left_out:
        g.setAttribute("data-no-name", json.dumps(left_out))
    placed = [t for t in placed if t]
    return pipeplan.labels(doc, placed, "equipment") if placed else None


def _shape(tri, spot, hi, box):
    """What a piece of equipment covers on paper, as far as the box around what shows of it."""
    tri = tri[tri[:, :, 2].min(1) < hi]
    flat = np.array([spot(q) for q in tri.reshape(-1, 3)], float).reshape(-1, 3, 2)
    a, b = flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
    flat = flat[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-6]  # seen on edge
    return shapely.union_all(shapely.polygons(flat), grid_size=0.001).intersection(shapely.box(*box)) if len(flat) else shapely.box(*box)


# ---- the list

def rows(items):
    whole = lambda v: int(round(float(v)))  # noqa: E731
    return [{"guid": e["guid"], "name": e["name"] or "-", "kind": e["kind"], "sizes": [whole(v) for v in e["hi"] - e["lo"]], "x": whole((e["lo"][0] + e["hi"][0]) / 2),
             "y": whole((e["lo"][1] + e["hi"][1]) / 2), "base": whole(e["lo"][2] - e["level"]), "storey": e["storey"]} for e in items]


def write_csv(path, listed):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEAD)
        for r in listed:
            w.writerow([r["name"], r["kind"], *r["sizes"], r["x"], r["y"], r["base"], r["storey"], r["guid"]])


def pages(listed, room):
    """The list split into pages of at most `room` mm of paper."""
    most = len(listed) if room == math.inf else max(1, int((room - schedule.HEIGHT["heading"] - schedule.HEIGHT["head"]) / schedule.HEIGHT["row"]))
    return [listed[i:i + most] for i in range(0, len(listed), most)]


def tall(page):
    return schedule.HEIGHT["heading"] + schedule.HEIGHT["head"] + schedule.HEIGHT["row"] * len(page)


def table(doc, page, x0, y0):
    """One page of the list, its top left corner at (x0, y0)."""
    g, y = schedule._el(doc, "g", cls="blender-mcp-schedule"), y0 + schedule.HEIGHT["heading"]
    g.appendChild(schedule._words(doc, x0, y - 2.2, "Equipment", cls="heading"))
    for r in [None, *page]:
        y += schedule.HEIGHT["row" if r else "head"]
        one, x = schedule._el(doc, "g", cls="blender-mcp-item" if r else "blender-mcp-head", **({"data_item": r["guid"]} if r else {})), x0
        for key, heading, wide in COLUMNS:
            said = heading if not r else " x ".join(map(str, r["sizes"])) if key == "size" else r[key]
            one.appendChild(schedule._words(doc, x + 1, y - 1.8, schedule.fit(said, 2.5 if r else 2.0, wide - 1.5), data_col=key, **({} if r else {"cls": "head"})))
            x += wide
        one.appendChild(schedule._el(doc, "path", d=f"M{x0:.3f},{y:.3f} L{x:.3f},{y:.3f}", **({} if r else {"cls": "head"})))
        g.appendChild(one)
    return g
