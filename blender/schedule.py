"""The door and window schedule: every door and window of the model grouped into numbered types (D1, W1), a table of them on
its own sheet, schedule.csv, and a tag with the number beside each one on the plans.

Same size, same way of opening and same IFC type = one mark. Marks are worked out for the drawings; the model isn't changed
(an imported file's own Tag values are left alone). The verifier reads tables, tags and CSV back with schedulecheck.py,
which shares no code with this.
"""
import csv
import math

import numpy as np

TAG_TEXT = 2.0  # mm of paper
LETTER, DIGIT = 0.8 * TAG_TEXT, 0.556 * TAG_TEXT
FINEST_WITHOUT_TAGS = 200  # at a smaller scale than 1:200 there is no room for tags
REACH = 18.0  # paper: how far from its opening a tag may stand
CLEAR = 2.0  # paper: between a tag and a door's swing
LEADER_FROM = 3.5  # paper: farther than this from its opening, a tag gets a line to it
CSV_HEAD = ["Mark", "Kind", "Type", "Width_mm", "Height_mm", "Sill_mm", "Quantity", "Storeys", "GlobalIds"]
CSS = """
.blender-mcp-tag path, .blender-mcp-tag circle { fill: #fff; stroke: #000; stroke-width: 0.2; }
.blender-mcp-tag path.leader { fill: none; stroke-width: 0.13; }
.blender-mcp-tag.high path, .blender-mcp-tag.high circle { stroke-dasharray: 0.9 0.5; }
.blender-mcp-tag text { font-size: 2px; font-weight: bold; text-anchor: middle; }
.blender-mcp-schedule path { stroke: #000; stroke-width: 0.13; fill: none; }
.blender-mcp-schedule path.head { stroke-width: 0.35; }
.blender-mcp-schedule text { font-size: 2.5px; text-anchor: start; }
.blender-mcp-schedule text.heading { font-size: 3.5px; font-weight: bold; }
.blender-mcp-schedule text.head { font-size: 2px; fill: #555; }
"""
HEIGHT = {"heading": 7.0, "head": 5.0, "row": 6.0, "gap": 6.0}
COLUMNS = {  # (key, heading, width in mm of paper)
    "door": (("mark", "Mark", 14), ("words", "Type", 74), ("width", "Width", 16), ("height", "Height", 16), ("where", "Where", 40), ("quantity", "Quantity", 16)),
    "window": (("mark", "Mark", 14), ("words", "Type", 52), ("width", "Width", 16), ("height", "Height", 16), ("sills", "Sill above floor", 22),
               ("where", "Where", 40), ("quantity", "Quantity", 16))}
WIDE = 176.0  # both tables
WORDS = {"SINGLE_SWING_LEFT": "Single swing, hinged left", "SINGLE_SWING_RIGHT": "Single swing, hinged right"}


# ---- what there is

def collect(ifc, model):
    """Every door and window with a shape: {"guid", "kind", "width", "height", "sill" (mm), "words", "storey", "level",
    "storey_guid", "in_wall", "foot" (its outline on plan, world mm)}. model: dimensions.Model."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up
    out = []
    for kind, cls in (("door", "IfcDoor"), ("window", "IfcWindow")):
        for el in ifc.by_type(cls):
            verts = np.array(model.mesh(el)[0], float) if el.Representation else np.zeros((0, 3))
            if not len(verts):
                continue
            m = np.array(up.get_local_placement(el.ObjectPlacement), float)
            m[:3, 3] *= model.unit
            own = (verts - m[:3, 3]) @ m[:3, :3]
            lo, hi = own.min(0), own.max(0)
            wide, high = (v * model.unit if v else None for v in (el.OverallWidth, el.OverallHeight))
            host = next((r.RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement for r in el.FillsVoids
                         if r.RelatingOpeningElement.VoidsElements), None)
            storey = ue.get_container(el, ifc_class="IfcBuildingStorey") or (host and ue.get_container(host, ifc_class="IfcBuildingStorey"))
            level = float(up.get_local_placement(storey.ObjectPlacement)[2][3]) * model.unit if storey else 0.0
            corners = [(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1])]
            out.append({"guid": el.GlobalId, "kind": kind, "width": wide or float(hi[0] - lo[0]), "height": high or float(hi[2] - lo[2]),
                        "sill": float(verts[:, 2].min()) - level, "words": words(el, ue.get_type(el)), "level": level,
                        "storey": (storey.Name or "Storey") if storey else "-", "storey_guid": storey.GlobalId if storey else None,
                        "in_wall": bool(host and host.is_a("IfcWall")),
                        "foot": [(m[:3, :3] @ [x, y, lo[2]] + m[:3, 3])[:2].tolist() for x, y in corners]})
    return out


def words(el, el_type):
    """What a door or window is, from its operation and its type's name; "" when the model doesn't say."""
    op = next((v for v in (getattr(el, "OperationType", None), getattr(el_type, "OperationType", None)) if v not in (None, "NOTDEFINED", "USERDEFINED")), None)
    said = [WORDS.get(op, op.replace("_", " ").capitalize())] if op else []
    name = getattr(el_type, "Name", None)
    if name and name != f"Door {op}":  # the type that swing doors made here share is named after its operation
        said.append(name)
    return ", ".join(said)


def rows(items):
    """One row per type, numbered from the lowest storey up: {"mark", "kind", "words", "width", "height", "sills", "where",
    "quantity", "guids"}."""
    alike = {}
    for it in items:
        alike.setdefault((it["kind"], round(it["width"]), round(it["height"]), it["words"]), []).append(it)
    out = []
    for kind, letter in (("door", "D"), ("window", "W")):
        mine = sorted((k for k in alike if k[0] == kind), key=lambda k: (round(min(i["level"] for i in alike[k])), k[1:]))
        for n, key in enumerate(mine, 1):
            same, where = alike[key], {}
            for it in sorted(same, key=lambda i: i["level"]):
                where[it["storey"]] = where.get(it["storey"], 0) + 1
            out.append({"mark": f"{letter}{n}", "kind": kind, "words": key[3], "width": key[1], "height": key[2],
                        "sills": ", ".join(str(v) for v in sorted({round(i["sill"]) for i in same})) if kind == "window" else "",
                        "where": ", ".join(f"{s} {c}" for s, c in where.items()), "quantity": len(same), "guids": [i["guid"] for i in same]})
    return out


def write_csv(path, listed):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEAD)
        for r in listed:
            w.writerow([r["mark"], r["kind"], r["words"], r["width"], r["height"], r["sills"], r["quantity"], r["where"], " ".join(r["guids"])])


# ---- tags on a plan

def _off(points, p, q):
    """Distance from each point (n x 2) to each piece p-q (m x 2): n x m."""
    d = q - p
    long2 = np.maximum((d ** 2).sum(1), 1e-12)
    t = np.clip(((points[:, None] - p) * d).sum(2) / long2, 0, 1)
    return np.linalg.norm(points[:, None] - (p + t[..., None] * d), axis=2)


def _within(points, p, q):
    """Is each point inside the outline made of the pieces p-q?"""
    x, y = points[:, :1], points[:, 1:]
    hit = (p[:, 1] > y) != (q[:, 1] > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        at = p[:, 0] + (q[:, 0] - p[:, 0]) * (y - p[:, 1]) / (q[:, 1] - p[:, 1])
    return (hit & (x < at)).sum(1) % 2 == 1


def _pieces(edges):
    e = np.array(edges, float).reshape(-1, 2, 2)
    return e[:, 0], e[:, 1]


def _to(points, outline):
    """Distance from each point to a closed outline (its corners), 0 inside it."""
    p = np.array(outline, float)
    q = np.roll(p, -1, axis=0)
    return np.where(_within(points, p, q), 0.0, _off(points, p, q).min(1))


def _near(pieces, lo, hi):
    """Those of some pieces whose box meets the box lo-hi: all that a tag there can touch. A large plan has thousands."""
    p, q = pieces
    there = ((np.minimum(p, q) <= hi) & (np.maximum(p, q) >= lo)).all(1)
    return p[there], q[there]


def radius(mark):
    return max(2.2, (LETTER + DIGIT * (len(mark) - 1)) / 2 + 0.6)


def place(openings, solids, lines, taken, shapes=()):
    """Where each opening's tag goes, or None: [{"x", "y", "r", "leader": None or (from, to)}]. Paper mm.
    openings: {"mark", "quad": its corners}; solids: walls' and columns' outlines, each a list of (point, point); lines:
    dimension lines, better not covered; shapes: door swings, stairs and the like, covered only when nothing else is left; taken: outlines of words and numbers, never covered."""
    ways = np.radians(np.arange(0, 360, 15))
    ring = np.stack([np.cos(ways), np.sin(ways)], 1)
    soft = [(_pieces(s), each) for s, each in ((lines, 2.5), (shapes, 15.0)) if len(s)]  # what covering one costs
    solid = [_pieces(s) for s in solids if len(s)]
    box = lambda points: (np.min(points, axis=0), np.max(points, axis=0))  # noqa: E731
    reach = lambda boxes: tuple(np.array([b[k] for b in boxes], float).reshape(-1, 2) for k in (0, 1))  # noqa: E731
    solid_box, word_box = reach([box(np.concatenate(s)) for s in solid]), reach([box(np.array(t, float)) for t in taken])
    other_box = reach([box(np.array(o["quad"], float)) for o in openings])
    out = []
    for n, o in enumerate(openings):
        own, r = np.array(o["quad"], float), radius(o["mark"])
        middle = own.mean(0)
        far = np.linalg.norm(own - middle, axis=1).max() + REACH
        spots = np.concatenate([middle + ring * d for d in np.arange(r, far, 0.5)])
        gap = _to(spots, own) - r
        lo, hi = spots.min(0) - (REACH + r + 3), spots.max(0) + (REACH + r + 3)  # farther away than this, nothing below can count
        close = lambda b: np.flatnonzero(((b[0] <= hi) & (b[1] >= lo)).all(1))  # noqa: E731
        ok = (gap >= 0.4) & (gap <= REACH - r)
        for p, q in (solid[i] for i in close(solid_box)):
            ok &= (_off(spots, p, q).min(1) > r + 0.3) & ~_within(spots, p, q)
        for t in (taken[i] for i in close(word_box)):
            ok &= _to(spots, t) > r + 0.2
        for t in out:
            if t:
                ok &= np.linalg.norm(spots - (t["x"], t["y"]), axis=1) > r + t["r"] + 0.4
        led = gap > LEADER_FROM
        for i in close(other_box):
            if i != n:
                away = _to(spots, openings[i]["quad"])
                ok &= (away > r + 0.2) & (led | (away > gap + r + 0.5))
        if not ok.any():
            out.append(None)
            continue
        cost = gap + 3.0 * led + 0.02 * np.linalg.norm(spots - middle, axis=1)
        for some, each in soft:  # a swing or a stair needs a little clear paper beside it to be read
            some = _near(some, lo, hi)
            cost += each * np.minimum(3, (_off(spots, *some) < r + (0.2 if each < 10 else CLEAR)).sum(1))
        cost[~ok] = np.inf
        x, y = spots[int(np.argmin(cost))]
        leader = None
        if led[int(np.argmin(cost))]:
            d = middle - (x, y)
            start = np.array([x, y]) + d / np.linalg.norm(d) * r
            leader = (tuple(start), tuple(middle))
        out.append({"x": float(x), "y": float(y), "r": r, "leader": leader})
    return out


def _el(doc, tag, **attributes):
    e = doc.createElement(tag)
    for k, v in attributes.items():
        e.setAttribute({"cls": "class"}.get(k, k.replace("_", "-")), f"{v:.3f}" if isinstance(v, float) else str(v))
    return e


def _words(doc, x, y, said, **attributes):
    t = _el(doc, "text", x=float(x), y=float(y), **attributes)
    t.appendChild(doc.createTextNode(said))
    return t


def tags(doc, placed):
    """The tags as drawn: a circle for a door, a hexagon for a window, dashed when it is above the plan's cut."""
    g = _el(doc, "g", cls="blender-mcp-tags")
    for t in placed:
        one = _el(doc, "g", cls="blender-mcp-tag" + (" high" if t["high"] else ""), data_mark=t["mark"])
        x, y, r = t["x"], t["y"], t["r"]
        if t["leader"]:
            (a, b), (c, d) = t["leader"]
            one.appendChild(_el(doc, "path", cls="leader", d=f"M{a:.3f},{b:.3f} L{c:.3f},{d:.3f}"))
        if t["kind"] == "door":
            one.appendChild(_el(doc, "circle", cx=x, cy=y, r=r))
        else:
            points = " L".join(f"{x + r * math.cos(math.radians(a)):.3f},{y + r * math.sin(math.radians(a)):.3f}" for a in range(0, 360, 60))
            one.appendChild(_el(doc, "path", cls="shape", d=f"M{points} Z"))
        one.appendChild(_words(doc, x, y + 0.36 * TAG_TEXT, t["mark"]))
        g.appendChild(one)
    return g


# ---- the table

def pages(listed, room):
    """The schedule's lines, split into pages of at most `room` mm: [[{"what": heading/head/row/gap, "kind", "h", "row", "columns"}]]."""
    bare = {k for k in COLUMNS if not any(r["words"] for r in listed if r["kind"] == k)}  # nothing to say under Type
    line = lambda what, kind, row=None: {"what": what, "kind": kind, "h": HEIGHT[what], "row": row,  # noqa: E731
                                         "columns": [c for c in COLUMNS[kind] if c[0] != "words" or kind not in bare]}
    out, page, used = [], [], 0.0
    for kind in ("door", "window"):
        mine, first = [r for r in listed if r["kind"] == kind], True
        for r in mine:
            top = [line("heading", kind), line("head", kind)] if first else []
            if first and page:
                top = [line("gap", kind), *top]
            new = [*top, line("row", kind, r)]
            if page and used + sum(ln["h"] for ln in new) > room:
                out.append(page)
                page, used, new = [], 0.0, [line("heading", kind), line("head", kind), line("row", kind, r)]
            page += new
            used += sum(ln["h"] for ln in new)
            first = False
    return out + [page] if page else out


def fit(said, size, width):
    """Cut words short with an ellipsis when they'd run out of their column. Arial averages about 0.55 of its size a letter."""
    said = " ".join(str(said).split())
    most = max(2, int(width / (0.55 * size)))
    return said if len(said) <= most else said[:most - 1].rstrip() + "…"


def table(doc, page, x0, y0):
    """One page of the schedule, its top left corner at (x0, y0)."""
    g = _el(doc, "g", cls="blender-mcp-schedule")
    y = y0
    for ln in page:
        foot, columns = y + ln["h"], ln["columns"]
        if ln["what"] == "heading":
            g.appendChild(_words(doc, x0, foot - 2.2, {"door": "Doors", "window": "Windows"}[ln["kind"]], cls="heading"))
        elif ln["what"] in ("head", "row"):
            one = _el(doc, "g", cls=f"blender-mcp-{ln['what']}", **({"data_mark": ln["row"]["mark"]} if ln["row"] else {}))
            x = x0
            for key, heading, wide in columns:
                said = ln["row"][key] if ln["row"] else heading
                one.appendChild(_words(doc, x + 1, foot - 1.8, fit(said, 2.5 if ln["row"] else 2.0, wide - 1.5), data_col=key,
                                       **({} if ln["row"] else {"cls": "head"})))
                x += wide
            one.appendChild(_el(doc, "path", d=f"M{x0:.3f},{foot:.3f} L{x:.3f},{foot:.3f}", **({} if ln["row"] else {"cls": "head"})))
            g.appendChild(one)
        y = foot
    return g


def tall(page):
    return sum(ln["h"] for ln in page)
