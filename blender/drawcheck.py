"""Measurements for the drawings check (blender/verifier.py): TrueNorth read straight from the model, elevation names
worked out from each camera's own axis, the north arrow and door swings read back from the SVG paths.

Kept apart from drawings.py on purpose and sharing no code with it, so a mistake in how the drawings are made can't
also hide in how they are checked. Pure Python + numpy: no Blender, so the tests run it directly.
"""
import math
import re

import numpy as np

COMPASS = ("North", "North-east", "East", "South-east", "South", "South-west", "West", "North-west")
ARROW_TOL_DEG = 0.5
SWING_EDGE = math.sin(math.radians(30))  # swing points are counted 30-60 degrees open: clear of the jambs

_TOKEN = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def model_north(ifc):
    """The model's TrueNorth as a unit XY vector, or None. Model contexts before plan contexts; sub-contexts take
    theirs from their parent, so only top-level contexts are read."""
    contexts = sorted(ifc.by_type("IfcGeometricRepresentationContext", include_subtypes=False),
                      key=lambda c: c.ContextType != "Model")
    for c in contexts:
        if c.TrueNorth is None:
            continue
        v = np.array((list(c.TrueNorth.DirectionRatios) + [0.0, 0.0])[:2], dtype=float)
        n = float(np.hypot(*v))
        if n > 1e-9:
            return v / n
    return None


def compass_name(direction_xy, north_xy=None):
    """8-point compass name of a horizontal model direction; +Y is north when the model has no TrueNorth."""
    nx, ny = (0.0, 1.0) if north_xy is None else north_xy
    east = (ny, -nx)  # north turned a quarter clockwise
    dx, dy = direction_xy
    b = round(math.degrees(math.atan2(dx * east[0] + dy * east[1], dx * nx + dy * ny)), 6) % 360.0  # 22.5 is a tie
    return COMPASS[int(math.floor(b / 45.0 + 0.5)) % 8], b


def _arc_points(p0, rx, ry, phi_deg, large, sweep, p1, step_deg=2.0):
    """Points along an SVG elliptical arc (SVG 1.1 F.6.5, endpoint to centre form), end points included."""
    (x1, y1), (x2, y2) = p0, p1
    if rx == 0 or ry == 0 or (x1, y1) == (x2, y2):
        return [p1]
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx2 + sp * dy2, -sp * dx2 + cp * dy2
    rx, ry = abs(rx), abs(ry)
    lam = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    k = math.sqrt(max(0.0, num / den)) * (-1 if large == sweep else 1)
    cxp, cyp = k * rx * y1p / ry, -k * ry * x1p / rx
    cx, cy = cp * cxp - sp * cyp + (x1 + x2) / 2, sp * cxp + cp * cyp + (y1 + y2) / 2
    a1 = math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx)
    a2 = math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx)
    da = a2 - a1
    if sweep and da < 0:
        da += 2 * math.pi
    elif not sweep and da > 0:
        da -= 2 * math.pi
    n = max(2, int(abs(math.degrees(da)) / step_deg) + 1)
    out = []
    for i in range(1, n + 1):
        a = a1 + da * i / n
        x, y = rx * math.cos(a), ry * math.sin(a)
        out.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    return out


def path_vertices(d):
    """Every vertex of an SVG path (M, L, H, V, A, Z; absolute or relative), arcs sampled every 2 degrees. Curves
    (C, Q, S, T) give their end points only."""
    toks = _TOKEN.findall(d)
    pts, cur, start, cmd, i = [], (0.0, 0.0), (0.0, 0.0), None, 0
    sizes = {"M": 2, "L": 2, "H": 1, "V": 1, "A": 7, "C": 6, "Q": 4, "S": 4, "T": 2, "Z": 0}
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                cur = start
                pts.append(cur)
                continue
        if cmd is None:
            break
        up, rel = cmd.upper(), cmd.islower()
        n = sizes.get(up)
        if n is None or i + n > len(toks):
            break
        v = [float(t) for t in toks[i:i + n]]
        i += n
        ox, oy = cur if rel else (0.0, 0.0)
        if up == "H":
            nxt = (v[0] + (cur[0] if rel else 0.0), cur[1])
        elif up == "V":
            nxt = (cur[0], v[0] + (cur[1] if rel else 0.0))
        else:
            nxt = (v[-2] + ox, v[-1] + oy)
        if up == "A":
            pts += _arc_points(cur, v[0], v[1], v[2], int(v[3]), int(v[4]), nxt)
        else:
            pts.append(nxt)
        if up == "M":
            start = nxt
            cmd = "l" if rel else "L"  # extra pairs after M are lines
        cur = nxt
    return pts


def to_paper(u, w, scale, a, b):
    """World mm -> paper mm for a plan whose axes are u, w (paper x = a + p.u/scale, paper y = b - p.w/scale)."""
    u, w = np.asarray(u, float), np.asarray(w, float)

    def point(p):
        p = np.asarray(p, float)
        return np.array([a + p @ u / scale, b - p @ w / scale])

    def direction(v):
        v = np.asarray(v, float)
        d = np.array([v @ u, -(v @ w)])
        n = float(np.hypot(*d))
        return d / n if n > 1e-12 else d
    return point, direction


def north_arrows(svg_root, u, w, north_xy):
    """Every north arrow in one plan's SVG: its measured angle against true north on that paper. Returns
    (problems, rows). With no TrueNorth there must be no arrow."""
    groups = [g for g in svg_root.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-north"]
    if north_xy is None:
        return ([f"{len(groups)} north arrow(s) but the model has no TrueNorth"] if groups else []), []
    if not groups:
        return ["no north arrow"], []
    _, direction = to_paper(u, w, 1.0, 0.0, 0.0)
    want = direction([north_xy[0], north_xy[1], 0.0])
    problems, rows = [], []
    if len(groups) > 1:
        problems.append(f"{len(groups)} north arrows")
    for g in groups:
        axis = [p for p in g.getElementsByTagName("path") if p.getAttribute("class") == "blender-mcp-north-axis"]
        pts = path_vertices(axis[0].getAttribute("d")) if axis else []
        if len(pts) < 2:
            problems.append("north arrow has no axis line")
            continue
        tail, tip = np.array(pts[0]), np.array(pts[-1])
        got = tip - tail
        err = math.degrees(math.atan2(got[0] * want[1] - got[1] * want[0], got @ want))
        row = {"paper_deg": round(math.degrees(math.atan2(-got[1], got[0])), 3),
               "expected_deg": round(math.degrees(math.atan2(-want[1], want[0])), 3), "error_deg": round(err, 3)}
        if abs(err) > ARROW_TOL_DEG:
            problems.append(f"north arrow points {abs(err):.1f} degrees off true north")
        label = [t for t in g.getElementsByTagName("text") if t.firstChild and t.firstChild.data.strip() == "N"]
        if not label:
            problems.append("north arrow has no N")
        else:
            at = np.array([float(label[0].getAttribute("x")), float(label[0].getAttribute("y"))])
            row["n_beyond_tip"] = bool((at - tip) @ want > 0)
            if not row["n_beyond_tip"]:
                problems.append("the N is not at the arrow's north end")
        rows.append(row)
    return problems, rows


def door_swing(local_min, local_max, matrix_mm, operation_type):
    """Where a single-swing door's swing must be, in world mm, from the door's own geometry: the hinge on the jamb
    IFC names (left or right looking along the door's local +Y), at the middle of its depth; it closes along the
    opening and opens towards local +Y; the radius is the door's width. Returns (hinge, close_dir, open_dir, radius)."""
    m = np.asarray(matrix_mm, float)
    x0, y0, x1, y1 = local_min[0], local_min[1], local_max[0], local_max[1]
    left = operation_type == "SINGLE_SWING_LEFT"
    hinge_local = np.array([x0 if left else x1, (y0 + y1) / 2, 0.0, 1.0])
    hinge = (m @ hinge_local)[:3]
    close_dir = m[:3, :3] @ np.array([1.0 if left else -1.0, 0.0, 0.0])
    open_dir = m[:3, :3] @ np.array([0.0, 1.0, 0.0])
    return hinge, close_dir / np.linalg.norm(close_dir), open_dir / np.linalg.norm(open_dir), float(x1 - x0)


def swing_ink(gray, to_px, hinge, close_dir, open_dir, radius):
    """Share of the expected swing that is visible in the rendered sheet, or None when it is too small to measure.
    The path being in the SVG doesn't make it visible (a stylesheet can leave it without a line), so this looks at
    pixels: at 11 places 20-70 degrees open, the sheet must be darker on the arc than just inside and outside it.
    gray: rows from the top, 0 black to 1 white; to_px: paper mm -> (x, y) pixels."""
    h, c, o = np.asarray(hinge, float), np.asarray(close_dir, float), np.asarray(open_dir, float)
    px_per_mm = float(np.hypot(*(np.asarray(to_px(h + c)) - np.asarray(to_px(h)))))
    if radius * px_per_mm < 15:
        return None
    off = 5 / px_per_mm  # five pixels inside and outside the arc

    def darkest(p, reach):
        x, y = (int(math.floor(q)) for q in to_px(p))
        part = gray[max(y - reach, 0):y + reach + 1, max(x - reach, 0):x + reach + 1]
        return float(part.min()) if part.size else 1.0
    hits = 0
    angles = range(20, 71, 5)
    for a in angles:
        ray = math.cos(math.radians(a)) * c + math.sin(math.radians(a)) * o
        beside = min(darkest(h + (radius - off) * ray, 1), darkest(h + (radius + off) * ray, 1))
        hits += darkest(h + radius * ray, 1) < beside - 0.15
    return hits / len(angles)


def swing_match(points, hinge, close_dir, open_dir, radius, tol):
    """How many drawn points lie on each of the four possible swings of one door (paper mm): the expected one, the
    same hinge opening the other way, and the other jamb either way, counting points 30-60 degrees open (clear of the
    jambs and the wall). The expected swing must have at least 3 points and the open leaf's tip; each other one at
    most 1 (an arc about the other jamb crosses the right one once, at 60 degrees)."""
    pts = np.asarray(points, float).reshape(-1, 2)
    h, c, o = np.asarray(hinge, float), np.asarray(close_dir, float), np.asarray(open_dir, float)
    other = h + radius * c
    candidates = {"expected": (h, c, o), "opens_other_way": (h, c, -o),
                  "other_jamb": (other, -c, o), "other_jamb_other_way": (other, -c, -o)}
    counts = {}
    for key, (centre, cd, od) in candidates.items():
        rel = pts - centre
        dist = np.hypot(rel[:, 0], rel[:, 1])
        along, across = rel @ cd, rel @ od
        on = (np.abs(dist - radius) <= tol) & (along > radius * SWING_EDGE) & (across > radius * SWING_EDGE)
        counts[key] = int(on.sum())
    tip = h + radius * o
    tip_found = bool(len(pts) and np.hypot(*(pts - tip).T).min() <= tol)
    ok = counts["expected"] >= 3 and tip_found and all(v <= 1 for k, v in counts.items() if k != "expected")
    return ok, {"points_on_swing": counts["expected"], "tip_found": tip_found,
                "points_on_wrong_swings": {k: v for k, v in counts.items() if k != "expected"}}


def cut(verts, faces, origin, normal, u, w):
    """The cut a plane makes through a solid, in the paper's axes u and w: its corners {"lo", "hi"}, its {"area"} and its
    outline's pieces, two rows of {"ends"} each, from its triangles. None when the plane misses it."""
    side = (verts - origin) @ normal
    side = np.where(np.abs(side) < 1e-6, 1e-6, side)  # a corner on the plane counts as above it
    up = side[faces] > 0
    faces = faces[up.any(1) & ~up.all(1)]
    if not len(faces):
        return None
    flat, area, ends = np.stack([verts @ u, verts @ w], 1), 0.0, []
    out = np.cross(verts[faces[:, 1]] - verts[faces[:, 0]], verts[faces[:, 2]] - verts[faces[:, 0]])
    way = np.stack([out @ u, out @ w], 1)  # each triangle's outward direction, seen on the paper
    for tri, o in zip(faces, way):
        pts = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            a, b = side[tri[i]], side[tri[j]]
            if (a > 0) != (b > 0):
                pts.append(flat[tri[i]] + (flat[tri[j]] - flat[tri[i]]) * a / (a - b))
        p, q = pts
        if (q[1] - p[1]) * o[0] - (q[0] - p[0]) * o[1] < 0:  # solid on the left of every piece
            p, q = q, p
        area += (p[0] * q[1] - q[0] * p[1]) / 2
        ends += [p, q]
    ends = np.array(ends)
    return {"lo": ends.min(0), "hi": ends.max(0), "area": abs(area), "ends": ends}


def drawn_area(paths):
    """The filled area of SVG paths: outlines inside an odd number of others are holes."""
    rings = []
    for d in paths:
        for part in re.split(r"(?=[Mm])", d):
            pts = np.array(path_vertices(part))
            if len(pts) >= 3:
                rings.append(pts)
    total = 0.0
    for i, r in enumerate(rings):
        after = np.roll(r, -1, axis=0)
        size = abs(float(np.sum(r[:, 0] * after[:, 1] - after[:, 0] * r[:, 1]))) / 2
        at, depth = (r[0] + r[1]) / 2, 0
        for j, o in enumerate(rings):
            if j != i:
                nxt = np.roll(o, -1, axis=0)
                span = (o[:, 1] > at[1]) != (nxt[:, 1] > at[1])
                x = o[span, 0] + (at[1] - o[span, 1]) * (nxt[span, 0] - o[span, 0]) / (nxt[span, 1] - o[span, 1])
                depth += int(np.sum(x > at[0]) % 2)
        total += -size if depth % 2 else size
    return total


def _own_text(node):
    return "".join(c.data for t in node.getElementsByTagName("text") for c in t.childNodes if c.nodeType == 3)


def dims(root):
    """Every dimension on a sheet: the number it prints, its line's two ends, and the box its number takes ({"mm", "a", "b",
    "box": (middle, half length, half height, unit vector along the text)})."""
    out = []
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") != "blender-mcp-dim":
            continue
        line = next(p for p in g.getElementsByTagName("path") if p.getAttribute("class") == "line")
        a, b = (np.array(p) for p in path_vertices(line.getAttribute("d")))
        t, text = g.getElementsByTagName("text")[0], _own_text(g)
        turn = re.search(r"rotate\(([-\d.]+)", t.getAttribute("transform"))
        ang = math.radians(float(turn.group(1))) if turn else 0.0
        way = np.array([math.cos(ang), math.sin(ang)])
        foot = np.array([float(t.getAttribute("x")), float(t.getAttribute("y"))])
        out.append({"mm": float(text) if re.fullmatch(r"\d+", text) else None, "a": a, "b": b,
                    "box": (foot + np.array([way[1], -way[0]]) * 0.8, 0.61 * len(text), 0.8, way)})
    return out


def _boxes_meet(p, q):
    """Do two turned text boxes overlap? (separating axes)"""
    (c, w, h, d), (e, x, i, f) = p, q
    for axis in (d, np.array([-d[1], d[0]]), f, np.array([-f[1], f[0]])):
        reach = (w * abs(axis @ d) + h * abs(axis @ [-d[1], d[0]]) + x * abs(axis @ f) + i * abs(axis @ [-f[1], f[0]]))
        if abs((c - e) @ axis) >= reach:
            return False
    return True


def dim_problems(found, scale, edges):
    """What is wrong with a sheet's dimensions: a number that isn't its line's length, an end that isn't at a real edge,
    numbers on top of each other. edges: {paper direction (x, y): the places along it where something real begins or ends}."""
    problems = []
    for d in found:
        run = d["b"] - d["a"]
        size = float(np.linalg.norm(run))
        if d["mm"] is None or abs(size * scale - d["mm"]) > 1:
            problems.append(f"a dimension says {d['mm']} but its line is {size * scale:.0f} mm long")
            continue
        for way, places in edges.items():
            if abs(abs(run @ np.array(way)) - size) < 1e-3 * size:
                off = [min((abs(p @ np.array(way) - e) for e in places), default=9e9) * scale for p in (d["a"], d["b"])]
                if max(off) > 1.5:
                    problems.append(f"the dimension {d['mm']:.0f} ends {max(off):.0f} mm from any edge in the model")
                break
        else:
            problems.append(f"the dimension {d['mm']:.0f} runs in a direction nothing was measured in")
    for i, p in enumerate(found):
        for q in found[i + 1:]:
            if _boxes_meet(p["box"], q["box"]):
                problems.append(f"the numbers {p['mm']:.0f} and {q['mm']:.0f} are drawn over each other")
    return problems


HIDDEN = 0.6  # mm of paper: a line this close beside another reads as the same line
HATCHED = 1.5  # mm of paper: lines this close together leave no clear place between them


def drawn_lines(view):
    """Every straight piece of every outline under a view's group: [(paper point, paper point)]."""
    out = []
    for p in view.getElementsByTagName("path"):
        for part in p.getAttribute("d").split("M")[1:]:
            pts = [np.array(q, float) for q in path_vertices("M" + part)]
            if part.rstrip()[-1:] in ("Z", "z") and len(pts) > 2:
                pts.append(pts[0])
            out += [(a, b) for a, b in zip(pts, pts[1:]) if np.abs(b - a).max() > 1e-6]
    return out


def _alongside(a, b, p, q, reach):
    """Lines (p, q: n x 2) that run beside the line a-b: (how far off, where they start and end along it)."""
    size = float(np.linalg.norm(b - a))
    run = (b - a) / max(size, 1e-9)
    side = np.array([-run[1], run[0]])
    s, e = (p - a) @ run, (q - a) @ run
    off = ((p + q) / 2 - a) @ side
    lo, hi = np.clip(np.minimum(s, e), 0, size), np.clip(np.maximum(s, e), 0, size)
    near = (np.abs((q - p) @ side) < 0.02 * np.abs(e - s)) & (np.abs(off) < reach) & (hi - lo > 1e-3)
    return off[near], lo[near], hi[near]


def _covered(lo, hi):
    """Length that a set of intervals covers together."""
    total, end = 0.0, -math.inf
    for a, b in sorted(zip(lo, hi)):
        total += max(0.0, b - max(a, end))
        end = max(end, b)
    return total


def hidden_dims(found, lines):
    """Dimension lines nobody can tell from another line: one that runs along something drawn, or along another dimension, for a
    quarter of its length (3 mm at least). Not blamed in hatching so close (a stair's treads at a small scale) that every
    place is beside a line. found: dims(); lines: drawn_lines()."""
    problems = []
    p, q = (np.array([ln[k] for ln in lines], float).reshape(-1, 2) for k in (0, 1))
    for i, d in enumerate(found):
        least = max(3.0, 0.25 * float(np.linalg.norm(d["b"] - d["a"])))
        off, lo, hi = _alongside(d["a"], d["b"], p, q, HIDDEN + 2 * HATCHED)
        on = np.abs(off) < HIDDEN
        if _covered(lo[on], hi[on]) >= least:
            at = float(off[on][np.argmin(np.abs(off[on]))])
            above, below = off[off > at + 0.05] - at, at - off[off < at - 0.05]
            if not (len(above) and len(below) and max(above.min(), below.min()) < HATCHED):
                problems.append(f"the dimension {d['mm'] or 0:.0f} runs along a drawn line, where the two read as one")
        others = found[i + 1:]
        if others:
            off, lo, hi = _alongside(d["a"], d["b"], np.array([o["a"] for o in others]), np.array([o["b"] for o in others]), HIDDEN)
            if (hi - lo > 1.0).any():
                problems.append(f"the dimension {d['mm'] or 0:.0f} runs along another dimension's line")
    return problems


def level_marks(root):
    """[(storey name, metres, paper y)] of the level marks on a sheet."""
    out = []
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") == "blender-mcp-level":
            line = next(p for p in g.getElementsByTagName("path") if p.getAttribute("class") == "line")
            value, name = ("".join(c.data for c in t.childNodes) for t in g.getElementsByTagName("text"))
            out.append((name, float(value.replace("±", "")), path_vertices(line.getAttribute("d"))[0][1]))
    return out


def title_fields(root):
    """What a sheet's title block says, by field."""
    return {t.getAttribute("data-field"): "".join(c.data for c in t.childNodes) for t in root.getElementsByTagName("text")
            if t.getAttribute("data-field")}


def title_problems(root, want):
    """Fields that are missing or say something else (words cut short with an ellipsis count as the whole), and words that
    run into each other or out of the frame."""
    said, problems = title_fields(root), []
    for key, value in want.items():
        got, value = said.get(key), " ".join(str(value).split())
        if got is None:
            problems.append(f"the title block has no {key}")
        elif got != value and not (got.endswith("…") and len(got) > 4 and value.startswith(got[:-1])):
            problems.append(f"the title block's {key} says {got!r}, expected {value!r}")
    block = next((g for g in root.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-title"), None)
    if block is None:
        return problems + ["no title block"]
    frame = np.array([q for p in block.getElementsByTagName("path") if p.getAttribute("class") == "frame" for q in path_vertices(p.getAttribute("d"))])
    boxes = []
    for t in (t for t in block.childNodes if t.nodeName == "text"):
        words, size = "".join(c.data for c in t.childNodes), float(re.search(r"font-size:\s*([\d.]+)", t.getAttribute("style")).group(1))
        x, y, wide = float(t.getAttribute("x")), float(t.getAttribute("y")), 0.5 * size * len(words)
        boxes.append((words, x, y - 0.7 * size, x + wide, y))
    for i, (words, x0, y0, x1, y1) in enumerate(boxes):
        if x0 < frame[:, 0].min() or x1 > frame[:, 0].max() or y0 < frame[:, 1].min() or y1 > frame[:, 1].max():
            problems.append(f"{words!r} runs out of the frame")
        for other, a0, b0, a1, b1 in boxes[i + 1:]:
            if x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1:
                problems.append(f"{words!r} runs into {other!r}")
    return problems


def line_ink(gray, px, a, b, samples=40):
    """Share of a drawn line that is visible on the rendered sheet. px: paper point -> pixel."""
    a, b, seen = np.array(px(a), float), np.array(px(b), float), 0
    for k in range(samples):
        x, y = (int(round(v)) for v in a + (b - a) * (k + 0.5) / samples)
        near = gray[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
        seen += near.size > 0 and near.min() < 0.85
    return seen / samples


PAPER = {"A4": (210, 297), "A3": (297, 420), "A2": (420, 594), "A1": (594, 841), "A0": (841, 1189)}  # ISO 216, mm


def sheet_mm(root):
    return tuple(float(root.getAttribute(k).removesuffix("mm")) for k in ("width", "height"))


def paper_name(root):
    """The ISO size of a sheet, either way up, or None."""
    size = sorted(sheet_mm(root))
    return next((n for n, s in PAPER.items() if max(abs(a - b) for a, b in zip(size, s)) < 0.05), None)


def sheet_problems(root, paper):
    """What is wrong with a sheet: not the paper it should be (None: any size), drawn at another scale than its page, or lines
    outside its frame or over its title block."""
    problems, size = [], sheet_mm(root)
    x, y, w, h = (float(v) for v in root.getAttribute("viewBox").split())
    if paper and paper_name(root) != paper:
        problems.append(f"the sheet is {size[0]:.0f} x {size[1]:.0f} mm, not {paper}")
    if abs(w - size[0]) > 0.01 or abs(h - size[1]) > 0.01:
        problems.append(f"the page isn't at its scale ({w:.0f} x {h:.0f} drawn on {size[0]:.0f} x {size[1]:.0f} mm)")
    frame, ink = [], []
    for g in (n for n in root.childNodes if n.nodeName == "g"):
        title = g.getAttribute("class") == "blender-mcp-title"
        for p in g.getElementsByTagName("path"):
            if title and p.getAttribute("class") == "frame":
                frame.append(np.array(path_vertices(p.getAttribute("d"))))
            elif not title:
                ink += path_vertices(p.getAttribute("d"))
    if len(frame) != 2 or not ink:
        return problems + ["no frame" if len(frame) != 2 else "nothing is drawn"]
    ink = np.array(ink)
    (x0, y0), (x1, y1) = frame[0].min(0), frame[0].max(0)
    if x0 < x + 4.9 or y0 < y + 4.9 or x1 > x + w - 4.9 or y1 > y + h - 4.9:
        problems.append("the frame is too close to the paper's edge to print")
    if ink[:, 0].min() < x0 or ink[:, 0].max() > x1 or ink[:, 1].min() < y0 or ink[:, 1].max() > y1:
        problems.append("the drawing runs out of the frame")
    elif ink[:, 1].max() > frame[1][:, 1].min():
        problems.append("the drawing runs into the title block")
    return problems


def pdf_pages_mm(raw):
    """(width, height) in mm of every page of a PDF, from its page boxes."""
    boxes = re.findall(rb"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*\]", raw)
    return [tuple((float(b[i + 2]) - float(b[i])) * 25.4 / 72 for i in (0, 1)) for b in boxes]


def room_labels(view):
    """The boxes (as in dims) that a plan's room names take."""
    out = []
    for g in view.getElementsByTagName("g"):
        for t in g.getElementsByTagName("text") if g.getAttribute("class") == "IfcSpace" else ():
            rows = ["".join(c.data for c in r.childNodes if c.nodeType == 3) for r in t.getElementsByTagName("tspan")]
            if rows:
                at = np.array([float(t.getAttribute("x")), float(t.getAttribute("y"))])
                out.append((at, 0.25 * 2.5 * max(map(len, rows)), 1.1 * len(rows), np.array([1.0, 0.0])))
    return out


def _met(pieces, at, k):
    """Where the line at `at` crosses outlines, sorted. pieces: n x 2 points x 2; k: 0 along the first axis, 1 the second."""
    p, q = pieces[:, 0], pieces[:, 1]
    hit = (p[:, 1 - k] > at) != (q[:, 1 - k] > at)
    p, q = p[hit], q[hit]
    return np.sort(p[:, k] + (q[:, k] - p[:, k]) * (at - p[:, 1 - k]) / (q[:, 1 - k] - p[:, 1 - k]))


def _enclosed(shapes, lo, cell, size):
    """The spaces that outlines close off: a grid of numbers, 0 where it is solid or open to the outside. Every cell an outline
    passes through counts as solid, so a thin wall never leaks."""
    solid = np.zeros(size, bool)
    for s in shapes:
        for j in range(size[1]):
            x = _met(s, lo[1] + (j + 0.5) * cell, 0)
            for a, b in zip(x[::2], x[1::2]):
                solid[max(0, math.ceil((a - lo[0]) / cell - 0.5)):max(0, math.floor((b - lo[0]) / cell - 0.5) + 1), j] = True
        for a, b in s:
            n = int(np.abs(b - a).max() / cell * 2) + 2
            i = ((a + (b - a) * np.linspace(0, 1, n)[:, None] - lo) / cell).astype(int)
            solid[np.clip(i[:, 0], 0, size[0] - 1), np.clip(i[:, 1], 0, size[1] - 1)] = True
    room, free, n = np.zeros(size, int), ~solid, 0
    w, h = size
    for start in zip(*np.nonzero(free)):
        if room[start]:
            continue
        n += 1
        room[start], todo = n, [start]
        while todo:
            i, j = todo.pop()
            for a, b in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if 0 <= a < w and 0 <= b < h and free[a, b] and not room[a, b]:
                    room[a, b] = n
                    todo.append((a, b))
    room[room == room[0, 0]] = 0  # the grid has a free edge all round
    return room


def room_problems(found, walls, holes, ways, scale, labels):
    """The dimensions inside a plan's rooms: (rooms, what is wrong). The rooms are found here from the cut walls with their
    openings closed. Each needs its clear size between every two faces that a strip of it runs between (both arms of an L),
    unless one is curved or slanting or it is too small to print; an opening between two rooms needs its width and its
    place. No such dimension runs through a wall, and its number is on no room label or other line.
    walls, holes: outlines as pieces on the paper, n x 2 points x 2; labels: boxes as in dims."""
    if not walls:
        return 0, []
    axes = np.array(ways, float).T  # paper -> along each way
    walls, holes = [np.asarray(s, float) @ axes * scale for s in walls], [np.asarray(s, float) @ axes * scale for s in holes]
    corners = np.concatenate([s.reshape(-1, 2) for s in walls])
    cell = max(40.0, float(np.ptp(corners, axis=0).max()) / 400)
    lo = corners.min(0) - 2.5 * cell
    room = _enclosed([*walls, *holes], lo, cell, tuple((np.ptp(corners, axis=0) / cell).astype(int) + 6))
    everything, problems, inside = np.concatenate(walls), [], {}
    for d in found:
        a, b = d["a"] @ axes * scale, d["b"] @ axes * scale
        k = 0 if abs(a[0] - b[0]) > abs(a[1] - b[1]) else 1
        spot = ((a + b) / 2 - lo) / cell
        i, j = (int(v) for v in spot)
        own = {n for n in room[max(i - 1, 0):i + 2, max(j - 1, 0):j + 2].flat if n} if 0 <= i < room.shape[0] and 0 <= j < room.shape[1] else set()
        ends = sorted((a[k], b[k]))
        between = _met(everything, a[1 - k], k)
        crossed = bool(np.any((between > ends[0] + 2) & (between < ends[1] - 2)))
        within = own or bool(len(between) and ends[0] > between[0] + 2 and ends[1] < between[-1] - 2)
        if not within:
            continue
        if crossed:
            problems.append(f"the dimension {d['mm']:.0f} in a room runs through a wall")
        sides = [_met(everything, v, 1 - k) for v in np.linspace(ends[0], ends[1], 23)[1:-1]]
        if np.mean([len(s) > 0 and np.abs(s - a[1 - k]).min() < 1.5 * scale for s in sides]) > 0.4:
            problems.append(f"the dimension {d['mm']:.0f} in a room runs along a wall, where it can't be read")
        for n in own:
            inside.setdefault((n, k), []).append((*ends, a[1 - k]))
        if any(_boxes_meet(d["box"], t) for t in labels):
            problems.append(f"the number {d['mm']:.0f} is drawn over a room label")
        c, w, h, way = d["box"]
        for o in found:
            run = o["b"] - o["a"]
            near = o["a"] + run * np.clip((c - o["a"]) @ run / max(run @ run, 1e-9), 0, 1) - c
            if o is d or near @ near > (w + h) ** 2:
                continue
            along = o["a"] + run * np.linspace(0, 1, 400)[:, None] - c
            if np.any((np.abs(along @ way) < w) & (np.abs(along @ np.array([-way[1], way[0]])) < 0.8 * h)):
                problems.append(f"a dimension line runs through the number {d['mm']:.0f}")
    count, rows_met, large = 0, {}, set()
    spots_of = np.argwhere(room)
    numbers = room[tuple(spots_of.T)]
    spots_of = spots_of[np.argsort(numbers, kind="stable")]
    starts = np.searchsorted(np.sort(numbers), np.arange(1, int(room.max(initial=0)) + 2))
    for n, (first, last) in enumerate(zip(starts, starts[1:]), 1):
        spots = spots_of[first:last]
        if len(spots) * cell ** 2 < 1.5e6:
            continue
        count += 1
        large.add(n)
        tight = bool(labels) and np.ptp(spots, axis=0).min() * cell / scale < 20
        for k in (0, 1):
            strips, last = [], []  # [ends, how many rows running]
            for row in np.unique(spots[:, 1 - k]):
                own = np.sort(spots[spots[:, 1 - k] == row][:, k])
                at, here = lo[1 - k] + (row + 0.5) * cell, []
                if (row, k) not in rows_met:
                    rows_met[row, k] = _met(everything, at, k)
                met = rows_met[row, k]
                for part in np.split(own, np.nonzero(np.diff(own) > 1)[0] + 1):
                    mid = lo[k] + (part[len(part) // 2] + 0.5) * cell
                    after = int(np.searchsorted(met, mid))
                    if 0 < after < len(met) and met[after] - met[after - 1] < (len(part) + 4) * cell:  # else it ends in a doorway
                        ends = met[after - 1:after + 1]
                        strip = next((s for s in last if np.abs(s[0] - ends).max() < 0.5), None)
                        if strip is None:
                            strips.append(strip := [ends, 0, row])
                        strip[1] += 1
                        here.append(strip)
                last = here
            if tight or not strips:
                continue
            longest = max(s[0][1] - s[0][0] for s in strips)
            missing = set()
            for ends, many, row in strips:
                size, main = float(ends[1] - ends[0]), ends[1] - ends[0] > longest - 1
                if many * cell < (max(600, 7 * scale) if main else max(800, 10 * scale)) or size / scale < (8 if main else 12):
                    continue
                if not main and any(_near(t, axes, scale, k, ends, lo[1 - k] + row * cell, lo[1 - k] + (row + many) * cell) for t in labels):
                    continue  # its label may leave no space
                if not any(max(abs(d[0] - ends[0]), abs(d[1] - ends[1])) < 2.5 for d in inside.get((n, k), ())):
                    missing.add(round(size))
            problems += [f"a room has no dimension of {size}" for size in sorted(missing)]

    def room_at(k, along, across):
        i, j = (int((v - o) / cell) for v, o in zip((along, across) if k == 0 else (across, along), lo))
        return int(room[i, j]) if 0 <= i < room.shape[0] and 0 <= j < room.shape[1] else 0
    for hole in holes:
        run = np.abs(hole[:, 1] - hole[:, 0])
        if np.any(run.min(1) > 1):
            continue  # not square to the plan's directions
        low, high = hole.reshape(-1, 2).min(0), hole.reshape(-1, 2).max(0)
        for k in (0, 1):
            a, b, centre = low[k], high[k], (low[1 - k] + high[1 - k]) / 2
            sides = []  # the wall's two faces, seen just beside the opening
            for beside in (a - 30, b + 30):
                met = _met(everything, beside, 1 - k)
                after = int(np.searchsorted(met, centre))
                if after % 2:
                    sides.append((met[after] - met[after - 1], met[after - 1], met[after]))
            if not sides:
                continue
            _, under, over = min(sides)
            both = [(under, -1), (over, 1)]
            if not all(room_at(k, (a + b) / 2, f + s * 2 * cell) in large for f, s in both):
                continue
            fits, rows = False, []
            for face, s in both:
                met = _met(everything, (a + b) / 2, 1 - k)
                depth = min((s * (m - face) for m in met if s * (m - face) > 1), default=0)
                beyond = sorted((face, face + s * 14 * scale))
                met = _met(everything, face + s * 5 * scale, k)
                fits |= depth > 15 * scale and not any(_near(t, axes, scale, k, (met[0], met[-1]), *beyond) for t in labels)
                rows += [d for d in inside.get((room_at(k, (a + b) / 2, face + s * 2 * cell), k), ()) if 0 < s * (d[2] - face) < 12 * scale]
            width = [d for d in rows if abs(d[0] - a) < 2.5 and abs(d[1] - b) < 2.5]
            corner = any(abs(d[0] - b) < 2.5 or abs(d[1] - a) < 2.5 for w in width for d in rows if abs(d[2] - w[2]) < 1)
            at_wall = any(np.abs(_met(everything, w[2], k) - e).min(initial=9e9) < 2.5 for w in width for e in (a, b))
            if fits and not width:
                problems.append(f"an inner door or window has no dimension of its width, {b - a:.0f}")
            elif width and not corner and not at_wall:
                problems.append(f"nothing says where the {b - a:.0f} wide inner door or window is in its wall")
            break
    return count, problems


def _near(box, axes, scale, k, ends, low, high):
    """Is a label's box in the strip between two ends along way k, low to high across it (mm)?"""
    at, reach = box[0] @ axes * scale, max(box[1], box[2]) * scale
    return ends[0] - reach < at[k] < ends[1] + reach and low - reach < at[1 - k] < high + reach
