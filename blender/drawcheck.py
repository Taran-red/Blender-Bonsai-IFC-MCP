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
