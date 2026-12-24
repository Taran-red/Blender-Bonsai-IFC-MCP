"""Dimension lines and level marks for the drawings: what to measure (from what a view's plane cuts) and how to draw it.

Plans get, outside each side of the building, a row over its openings and set-backs, a row over the walls that cross it
(two sides), and the overall size, and inside, each room's clear sizes and the place of the doors between rooms (rooms.py). Elevations and sections get storey heights, the overall height and the width over the
walls, and a level mark per storey. Openings in slanting and curved walls get a row beside the wall itself (angled.py). Numbers are millimetres, levels metres. The verifier reads every number back
(drawcheck.py), so nothing here is taken on trust.
"""
import math
import re

import angled
import rooms

TEXT = 2.2  # mm of paper: size of a dimension's number
DIGIT = 0.556 * TEXT  # Arial's digit width
FIRST, ROW, STEP = 8.5, 6.5, 2.6  # paper: drawing to first row (a door's tag fits between), row to row, one label level
MOST = 60  # no row has more pieces than this
CSS = """
.blender-mcp-dims path { stroke: #000; stroke-width: 0.13; fill: none; }
.blender-mcp-dims path.tick { stroke-width: 0.35; }
.blender-mcp-dims path.arrow { fill: #000; stroke: none; }
.blender-mcp-dims path.sign { stroke-width: 0.18; }
.blender-mcp-dims path.mark { fill: #000; stroke: none; }
.blender-mcp-dims text { font-size: 2.2px; text-anchor: middle; }
.blender-mcp-dims text.level { text-anchor: start; }
"""


def front(segments, openings):
    """Where the building's front changes, seen from far below (y = -infinity): [(x, y of the front there)]. segments: the
    cut outlines' edges (x0, y0, x1, y1); openings: {"lo", "hi", "near"} along x, with "bridge" for one in an askew or
    curved wall, whose width can't be read from this side. Changes are an opening's sides, a
    set-back, or a gap; a slanted or curved front is one piece."""
    if not segments:
        return []
    ends = min(min(s[0], s[2]) for s in segments), max(max(s[0], s[2]) for s in segments)
    openings = [{**o, "lo": max(o["lo"], ends[0]), "hi": min(o["hi"], ends[1])} for o in openings if o["lo"] < ends[1] and o["hi"] > ends[0]]
    xs = sorted({round(v, 2) for s in segments for v in (s[0], s[2])} | {round(o[k], 2) for o in openings for k in ("lo", "hi")})
    pieces = []  # (x0, x1, what, y at x0, y at x1)
    for x0, x1 in zip(xs, xs[1:]):
        if x1 - x0 < 0.5:
            continue
        def seen(x):
            best, what, edge = math.inf, None, None
            for s in segments:
                if min(s[0], s[2]) <= x < max(s[0], s[2]):
                    y = s[1] + (s[3] - s[1]) * (x - s[0]) / (s[2] - s[0])
                    if y < best:
                        best, what, edge = y, "wall", s
            for i, o in enumerate(openings):
                if o["lo"] < x < o["hi"] and o["near"] <= best + 1:
                    best, what, edge = o["near"], "bridge" if o.get("bridge") else i, None
            return best, what, edge
        y, what, edge = seen((x0 + x1) / 2)
        if what is None:
            pieces.append((x0, x1, None, None, None))
        elif edge is None:
            pieces.append((x0, x1, what, y, y))
        else:
            at = lambda x, e=edge: e[1] + (e[3] - e[1]) * (x - e[0]) / (e[2] - e[0])  # noqa: E731
            pieces.append((x0, x1, what, at(x0), at(x1)))
    out = []
    for p, q in zip([None, *pieces], [*pieces, None]):
        if p and q and p[2] == q[2] and p[2] is not None and abs(p[4] - q[3]) < 5:
            continue
        if p and q and "bridge" in (p[2], q[2]) and None not in (p[2], q[2]):
            continue
        ys = [v for v in (p[4] if p else None, q[3] if q else None) if v is not None]
        if ys:
            out.append(((q or p)[0 if q else 1], min(ys)))
    return out


def without_slivers(breaks, keep, least=20):
    """breaks without the ones that only cut off a piece shorter than `least` mm, such as the last facet of a curve. The
    ends and an opening's sides (keep) stay."""
    if len(breaks) < 3:
        return breaks
    held = lambda i: i in (0, len(breaks) - 1) or any(abs(breaks[i][0] - k) < 0.05 for k in keep)  # noqa: E731
    out = [breaks[0]]
    for i in range(1, len(breaks)):
        after = breaks[i + 1:] and next(b for j, b in enumerate(breaks) if j > i and held(j))
        if held(i) or (breaks[i][0] - out[-1][0] >= least and after[0] - breaks[i][0] >= least):
            out.append(breaks[i])
    return out


def cross_walls(walls):
    """Both faces of every wall that runs across (along y), sorted. walls: a list of outlines' edges per wall."""
    faces = []
    for segs in walls:
        if not segs:
            continue
        xs, ys = [v for s in segs for v in (s[0], s[2])], [v for s in segs for v in (s[1], s[3])]
        wide, deep = max(xs) - min(xs), max(ys) - min(ys)
        straight = sum(abs(s[3] - s[1]) for s in segs if abs(s[2] - s[0]) < 1)  # its long faces really run along y
        if deep > max(600, 1.5 * wide) and straight > 1.2 * deep:
            faces += [min(xs), max(xs)]
    out = []
    for x in sorted(faces):
        if not out or x - out[-1] > 1:
            out.append(round(x, 2))
    return out


def cut_square(verts, faces, plane):
    """Does an upright plane cut this wall straight across? At an angle, or through a curve, it shows more than its thickness."""
    n, u, origin = [plane[i][2] for i in range(3)], [plane[i][0] for i in range(3)], [plane[i][3] * 1000 for i in range(3)]
    high = [sum((a - b) * c for a, b, c in zip(v, origin, n)) for v in verts]
    for tri in faces:
        if len({high[i] > 0 for i in tri}) < 2:
            continue
        a, b, c = (verts[i] for i in tri)
        p, q = [y - x for x, y in zip(a, b)], [y - x for x, y in zip(a, c)]
        o = (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])
        size = math.sqrt(sum(v * v for v in o)) or 1.0
        if abs(o[2]) / size < 0.5 and abs(sum(v * w for v, w in zip(o, u))) / size < 0.9999:
            return False
    return True


def wall_top(tops, above):
    """The height that most walls end at over the highest floor (the eaves), if at least two do."""
    found = [round(t) for t in tops if t > above + 1]
    best = max(found, key=lambda t: (found.count(t), -t), default=None)
    return best if best is not None and found.count(best) > 1 else None


def main_angle(segments):
    """The walls' own direction in degrees, -45 to 45 from the x axis; 0 unless clearly more of the walls run otherwise."""
    bins = {}
    for x0, y0, x1, y1 in segments:
        size = math.hypot(x1 - x0, y1 - y0)
        if size > 1:
            a = (math.degrees(math.atan2(y1 - y0, x1 - x0)) + 45) % 90 - 45
            total, exact = bins.get(round(a), (0.0, {}))
            exact[round(a, 2)] = exact.get(round(a, 2), 0.0) + size
            bins[round(a)] = (total + size, exact)
    if not bins:
        return 0.0
    total, exact = max(bins.values(), key=lambda b: b[0])
    if bins.get(0, (0, 0))[0] >= 0.8 * total or -45 in bins and total == bins[-45][0]:
        return 0.0
    # the walls' own angle, not an average that a curve's facets would pull off it
    best = max(exact, key=exact.get)
    near = [(size, a) for x0, y0, x1, y1 in segments for size in [math.hypot(x1 - x0, y1 - y0)] if size > 1
            for a in [(math.degrees(math.atan2(y1 - y0, x1 - x0)) + 45) % 90 - 45] if abs(a - best) <= 0.02]
    return sum(size * a for size, a in near) / sum(size for size, _ in near)


def levels(breaks, scale, extra=0.0):
    """For each piece of a row, how many steps up its number goes so that no two overlap. extra: paper beside each number."""
    placed, out = {}, []
    order = sorted(range(len(breaks) - 1), key=lambda i: breaks[i] - breaks[i + 1])  # wide pieces keep their place
    result = {}
    for i in order:
        a, b = breaks[i] / scale, breaks[i + 1] / scale
        half = len(f"{breaks[i + 1] - breaks[i]:.0f}") * DIGIT / 2 + 0.4 + extra / 2
        mid, level = (a + b) / 2, 0 if b - a > 2 * half else 1
        while any(mid - half < hi and mid + half > lo for lo, hi in placed.get(level, ())):
            level += 1
        placed.setdefault(level, []).append((mid - half, mid + half))
        result[i] = level
    out = [result[i] for i in range(len(breaks) - 1)]
    return out


def height(breaks, scale):
    """Paper a row takes, its numbers included."""
    return ROW + STEP * max(levels([x for x, _ in breaks], scale), default=0)


def group(doc):
    g = doc.createElement("g")
    g.setAttribute("class", "blender-mcp-dims")
    return g


def _path(doc, g, points, cls=None):
    p = doc.createElement("path")
    p.setAttribute("d", "M" + " L".join(f"{x:.4f},{y:.4f}" for x, y in points))
    if cls:
        p.setAttribute("class", cls)
    g.appendChild(p)


def _text(doc, g, x, y, text, angle=0.0, cls=None):
    t = doc.createElement("text")
    t.setAttribute("x", f"{x:.4f}")
    t.setAttribute("y", f"{y:.4f}")
    if cls:
        t.setAttribute("class", cls)
    if abs(angle) > 1e-6:
        t.setAttribute("transform", f"rotate({angle:.4f} {x:.4f} {y:.4f})")
    t.appendChild(doc.createTextNode(text))
    g.appendChild(t)


def row(doc, g, breaks, origin, along, out, at, scale, start=None, cls="blender-mcp-dim"):
    """One row of dimensions. breaks: [(x mm, y mm of the thing measured there)]; origin: the paper point of (0, 0); along and
    out: paper directions of x and away from the building; at: the row's distance out from origin (paper). Extension lines
    start just off the thing measured, or at `start` (paper, out from origin)."""
    (ox, oy), (ax, ay), (ux, uy) = origin, along, out
    p = lambda x, o: (ox + ax * x / scale + ux * o, oy + ay * x / scale + uy * o)  # noqa: E731
    for x, y in breaks:
        first = -y / scale + 1.5 if start is None else start
        _path(doc, g, [p(x, min(first, at - 1.0)), p(x, at + 1.2)])
        cx, cy = p(x, at)
        _path(doc, g, [(cx - 0.7, cy + 0.7), (cx + 0.7, cy - 0.7)], "tick")
    angle = _upright(along)
    up = _above(angle)  # the text's own "up" on the paper
    inward = up[0] * ux + up[1] * uy < 0
    for (a, _), (b, _), level in zip(breaks, breaks[1:], levels([x for x, _ in breaks], scale)):
        d = doc.createElement("g")
        d.setAttribute("class", cls)
        _path(doc, d, [p(a, at), p(b, at)], "line")
        lift = 0.7 + STEP * level
        x, y = p((a + b) / 2, at)
        if level and inward:  # the raised numbers go away from the building
            lift = -(lift + TEXT * 0.72)
        _text(doc, d, x + up[0] * lift, y + up[1] * lift, f"{b - a:.0f}", angle)
        g.appendChild(d)


def _upright(along):
    """The angle that numbers along a paper direction are turned by, so that they read from below or from the right."""
    angle = math.degrees(math.atan2(along[1], along[0]))
    if angle > 90 - 1e-6 or angle <= -90 - 1e-6:
        angle += -180 if angle > 0 else 180
    return angle


def _above(angle):
    return math.sin(math.radians(angle)), -math.cos(math.radians(angle))


def inside(doc, g, found, origin, ex, ey, scale):
    """Draw the dimensions inside rooms (rooms.dimension). ex, ey: the paper directions of the walls' frame."""
    p = lambda x, y: tuple(origin[i] + (ex[i] * x + ey[i] * y) / scale for i in (0, 1))  # noqa: E731
    for f in found:
        at = (lambda v, f=f: p(v, f["at"])) if f["way"] == "x" else (lambda v, f=f: p(f["at"], v))
        d = doc.createElement("g")
        d.setAttribute("class", "blender-mcp-dim")
        _path(doc, d, [at(f["a"]), at(f["b"])], "line")
        for v in (f["a"], f["b"]):
            x, y = at(v)
            _path(doc, d, [(x - 0.7, y + 0.7), (x + 0.7, y - 0.7)], "tick")
        angle = _upright(ex if f["way"] == "x" else ey)
        up, (x, y) = _above(angle), at(f["mid"])
        lift = -(0.7 + TEXT * 0.72) if f.get("under") else 0.7
        _text(doc, d, x + up[0] * lift, y + up[1] * lift, f"{f['b'] - f['a']:.0f}", angle)
        g.appendChild(d)


def beside(doc, g, found, origin, ex, ey, scale):
    """Draw what angled.rows found beside slanting and curved walls. ex, ey: the paper directions of the walls' frame."""
    turned = lambda v: tuple(ex[i] * float(v[0]) + ey[i] * float(v[1]) for i in (0, 1))  # noqa: E731
    spot = lambda v: tuple(origin[i] + turned(v)[i] / scale for i in (0, 1))  # noqa: E731
    for f in found:
        if "radius" in f:
            _radius(doc, g, f, spot, turned)
        elif "face" in f:
            _curved_row(doc, g, f, spot, turned, scale)
        else:
            row(doc, g, [(v, 0) for v in f["breaks"]], spot(f["origin"]), turned(f["along"]), turned(f["out"]), f["at"], scale, cls="blender-mcp-dim angled")


def _arrow(doc, g, tip, way, long):
    """A slim filled arrow with its tip at a paper point, pointing along `way`: three times as long as wide."""
    (x, y), (a, b) = tip, way
    foot, half = (x - a * long, y - b * long), long / 6
    _path(doc, g, [tip, (foot[0] - b * half, foot[1] + a * half), (foot[0] + b * half, foot[1] - a * half), tip], "arrow")


def _curved_row(doc, g, f, spot, turned, scale):
    """A row round a curved wall: one thin line that follows it, an arrow at both ends of every piece, extension lines that
    point at the centre, and before each number the arc sign, for a length measured round the curve."""
    face, stops, at = f["face"], f["stops"], f["at"]
    p = lambda s, o: spot(face.at(s) + face.out(s) * o * scale)  # noqa: E731
    for s in stops:
        _path(doc, g, [p(s, 1.5), p(s, at + 1.2)])
    bend = (face.radius + face.side * at * scale) / face.radius  # how much longer the row is than the face
    for a, b, level in zip(stops, stops[1:], angled.arc_levels(face, stops, at, scale)):
        d = doc.createElement("g")
        d.setAttribute("class", "blender-mcp-dim angled curved")
        n = max(8, math.ceil(math.degrees((b - a) / face.radius)))
        _path(doc, d, [p(a + (b - a) * i / n, at) for i in range(n + 1)], "line")
        size = (b - a) * bend / scale
        long = min(angled.ARROW, size / 3)
        for end, back in ((a, 1), (b, -1)):
            tip, foot = p(end, at), p(end + back * long * scale / bend, at)
            away = math.dist(tip, foot)
            _arrow(doc, d, tip, ((tip[0] - foot[0]) / away, (tip[1] - foot[1]) / away), long)
        middle = (a + b) / 2
        out = turned(face.out(middle))
        angle = _upright((-out[1], out[0]))
        up, way = _above(angle), (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
        x, y = p(middle, at)
        lift = angled.arc_lift(face, at, scale, b - a, level, up[0] * out[0] + up[1] * out[1])
        x, y, wide = x + up[0] * lift, y + up[1] * lift, len(f"{b - a:.0f}") * DIGIT
        shift = (angled.SIGN + angled.GAP) / 2
        _text(doc, d, x + way[0] * shift, y + way[1] * shift, f"{b - a:.0f}", angle)
        left = -(wide + angled.SIGN + angled.GAP) / 2
        sign = [(left + angled.SIGN * (1 - math.cos(math.pi * i / 10)) / 2, 0.55 + 0.7 * math.sin(math.pi * i / 10)) for i in range(11)]
        _path(doc, d, [(x + way[0] * u + up[0] * v, y + way[1] * u + up[1] * v) for u, v in sign], "sign")
        g.appendChild(d)


def _radius(doc, g, f, spot, turned):
    """A curved wall's radius: an arrow on its face, on a line that points at the centre."""
    face, out = f["radius"], turned(f["radius"].out(f["s"]))
    tip = spot(face.at(f["s"]))
    p = lambda o: (tip[0] + out[0] * o, tip[1] + out[1] * o)  # noqa: E731
    d = doc.createElement("g")
    d.setAttribute("class", "blender-mcp-radius")
    _path(doc, d, [tip, p(f["long"])], "line")
    _arrow(doc, d, tip, (-out[0], -out[1]), angled.ARROW)
    words, angle = f"R {face.radius:.0f}", _upright(out)
    up, (x, y) = _above(angle), p(f["long"] - 0.8 - len(f"R {face.radius:.0f}") * DIGIT / 2)
    _text(doc, d, x + up[0] * angled.LIFT, y + up[1] * angled.LIFT, words, angle)
    g.appendChild(d)


def level(doc, g, x, y, metres, name):
    """A level mark: a line to the building, a small triangle and "+3.000 Upper", its left edge at x."""
    m = doc.createElement("g")
    m.setAttribute("class", "blender-mcp-level")
    _path(doc, m, [(x, y), (x + LEVEL_W, y)], "line")
    _path(doc, m, [(x + 2.0, y), (x + 1.1, y - 1.5), (x + 2.9, y - 1.5), (x + 2.0, y)], "mark")
    value = "±0.000" if abs(metres) < 0.0005 else f"{metres:+.3f}"
    _text(doc, m, x + 3.8, y - 0.7, value, cls="level")
    name = name if len(name) <= 16 else name[:15] + "…"
    _text(doc, m, x + 3.8, y + 2.4, name, cls="level")
    g.appendChild(m)


LEVEL_W = 24.0  # paper width of a level mark


# ---- what to measure in a view

class Model:
    """Meshes (world mm) and cuts of the model's elements, each worked out once."""

    def __init__(self, ifc):
        import ifcopenshell.util.placement as up
        import ifcopenshell.util.unit as uu
        self.ifc, self.unit, self._mesh = ifc, uu.calculate_unit_scale(ifc) * 1000, {}
        self.storeys = sorted({(round(float(up.get_local_placement(s.ObjectPlacement)[2][3]) * self.unit, 1), s.Name or "Storey")
                               for s in ifc.by_type("IfcBuildingStorey") if s.ObjectPlacement})

    def mesh(self, el):
        if el.id() not in self._mesh:
            import ifcopenshell.geom
            s = ifcopenshell.geom.settings()
            s.set("use-world-coords", True)
            s.set("mesher-angular-deflection", 0.05)
            try:
                g = ifcopenshell.geom.create_shape(s, el).geometry
                verts, faces = g.verts, g.faces  # each read copies the whole list, so read them once
                self._mesh[el.id()] = ([[c * 1000 for c in verts[i:i + 3]] for i in range(0, len(verts), 3)],
                                       [faces[i:i + 3] for i in range(0, len(faces), 3)])
            except RuntimeError:  # no usable geometry: nothing to measure
                self._mesh[el.id()] = ([], [])
        return self._mesh[el.id()]


def cut_rings(verts, faces, plane):
    """The outlines a view's plane cuts from a solid (world mm): closed rings of (x, y) in mm from the plane's own origin
    along its own axes."""
    axis = lambda k: [plane[i][k] for i in range(3)]  # noqa: E731
    dot = lambda p, q: sum(float(a) * float(b) for a, b in zip(p, q))  # noqa: E731
    u, w, n, origin = axis(0), axis(1), axis(2), [plane[i][3] * 1000 for i in range(3)]
    verts = [[a - b for a, b in zip(v, origin)] for v in verts]
    high = [dot(v, n) or 1e-9 for v in verts]
    if not high or min(high) > 0 or max(high) < 0:
        return []
    flat, ways, spots = [(dot(v, u), dot(v, w)) for v in verts], {}, {}
    for tri in faces:
        ends = []
        for i, j in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            if (high[i] > 0) != (high[j] > 0):
                i, j = min(i, j), max(i, j)
                k = high[i] / (high[i] - high[j])
                p = tuple(a + (b - a) * k for a, b in zip(flat[i], flat[j]))
                key = (round(p[0], 2), round(p[1], 2))
                spots[key] = p
                ends.append(key)
        if len(ends) == 2 and ends[0] != ends[1]:
            for a, b in (ends, ends[::-1]):
                ways.setdefault(a, []).append(b)
    rings = []
    while ways:
        first = at = next(iter(ways))
        ring = [first]
        while ways.get(at):
            nxt = ways[at].pop()
            if at in ways.get(nxt, ()):
                ways[nxt].remove(at)
            if not ways[at]:
                del ways[at]
            at = nxt
            ring.append(at)
        ways.pop(at, None)
        if len(ring) > 3:
            rings.append([spots[k] for k in ring])
    return rings


def _turn(points, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in points]


def _edges(rings):
    return [(*a, *b) for r in rings for a, b in zip(r, r[1:] + r[:1]) if math.dist(a, b) > 0.01]


def _bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _openings(model, walls, plane, turn):
    """Openings that the plan cuts, in the walls' own frame: [{"way": "x" | "y" | None (askew), "box", "host"}]."""
    import ifcopenshell.util.placement as up
    out, z = [], plane[2][3] * 1000
    for wall in walls:
        for rel in getattr(wall, "HasOpenings", None) or ():
            hole = rel.RelatedOpeningElement
            verts, _ = model.mesh(hole)
            if not verts or min(v[2] for v in verts) > z or max(v[2] for v in verts) < z:
                continue
            m = up.get_local_placement(hole.ObjectPlacement)
            pts = _turn([(v[0] - plane[0][3] * 1000, v[1] - plane[1][3] * 1000) for v in verts], -turn)
            dx, dy = _turn([(float(m[0][0]), float(m[1][0]))], -turn)[0]
            # an opening's own x need not run along its wall: go by the shape's box, if it is square to the frame
            square = min(abs(dx), abs(dy)) < 2e-4  # else its box is wider than it is
            ring = [] if square else [_turn(r, -turn) for r in cut_rings(verts, model.mesh(hole)[1], plane)]
            out.append({"square": square, "box": _bounds(pts), "host": wall, "edges": _edges(ring)})
    return out


def _plan_rows(model, walls, columns, plane):
    """({side: [breaks, ...]}, turn, (walls' edges, openings, [(number of its wall, an opening's outline)])): the rows outside each
    side of a plan, nearest first, in the walls' own frame, and what the rooms and the rows beside slanting walls are found from."""
    rings = {w: cut_rings(*model.mesh(w), plane) for w in walls}
    rings = {w: r for w, r in rings.items() if r}
    if not rings:
        spots = [_bounds([p for r in cut_rings(*model.mesh(c), plane) for p in r] or [(0, 0)]) for c in columns]
        if not spots:
            return {}, 0.0, None
        out = {}
        for side, k in (("bottom", 0), ("left", 1)):
            mid = sorted({round((b[k] + b[k + 2]) / 2, 1) for b in spots})
            mid = [v for i, v in enumerate(mid) if not i or v - mid[i - 1] > 1]
            ends = [min(b[k] for b in spots), max(b[k + 2] for b in spots)]
            out[side] = [[(v, 0) for v in row_] for row_ in (mid if 2 < len(mid) <= MOST else [], [mid[0], mid[-1]] if len(mid) > 1 else [], ends) if row_]
        return out, 0.0, None
    turn = main_angle(_edges([r for rs in rings.values() for r in rs]))
    per_wall = {w: _edges([_turn(r, -turn) for r in rs]) for w, rs in rings.items()}
    holes = _openings(model, list(rings), plane, turn)
    beside_it = {w for w in {h["host"] for h in holes} if not angled.along_plan(per_wall[w])}  # those get rows of their own
    all_edges = [e for es in per_wall.values() for e in es]
    x0, y0, x1, y1 = _bounds([p for e in all_edges for p in (e[:2], e[2:])])
    views = {"bottom": lambda x, y: (x, y), "top": lambda x, y: (x, -y), "left": lambda x, y: (y, x), "right": lambda x, y: (y, -x)}
    out = {}
    for side, see in views.items():
        seen = [(*see(*e[:2]), *see(*e[2:])) for e in all_edges]
        ops = []
        for h in holes:
            (ax, ay), (bx, by) = see(*h["box"][:2]), see(*h["box"][2:])
            lo, hi = sorted((ax, bx))
            mine = [(*see(*e[:2]), *see(*e[2:])) for e in per_wall[h["host"]]]
            xs, ys = [v for e in mine for v in (e[0], e[2])], [v for e in mine for v in (e[1], e[3])]
            near = [v for e in mine for x, v in ((e[0], e[1]), (e[2], e[3])) if lo - 60 <= x <= hi + 60]
            along = h["square"] and h["host"] not in beside_it and max(xs) - min(xs) >= max(ys) - min(ys)
            if h["square"] and h["host"] not in beside_it and not along:
                continue  # in a wall seen end on
            ops.append({"lo": lo, "hi": hi, "near": min(near or ys), "bridge": not along})
        breaks = without_slivers(front(seen, ops), [o[k] for o in ops if not o["bridge"] for k in ("lo", "hi")])
        rows = [breaks] if 2 < len(breaks) <= MOST else []
        if side in ("bottom", "left"):
            faces = cross_walls([[(*see(*e[:2]), *see(*e[2:])) for e in es] for es in per_wall.values()])
            if 4 < len(faces) <= MOST:
                rows.append([(v, None) for v in faces])
            rows.append([(v, None) for v in ((x0, x1) if side == "bottom" else (y0, y1))])
        out[side] = rows
    number = {w: i for i, w in enumerate(per_wall)}
    return out, turn, (list(per_wall.values()), [_closed(h, per_wall[h["host"]]) for h in holes],
                       [(number[h["host"]], h["edges"] or _box_edges(h["box"])) for h in holes if h["host"] in beside_it])


def _box_edges(box):
    x0, y0, x1, y1 = box
    return [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]


def _closed(hole, host):
    """An opening as part of its wall again: its outline between the wall's faces (true), or as it is in a curved or askew one."""
    if not hole["square"]:
        return {"edges": hole["edges"], "true": False}
    x0, y0, x1, y1 = hole["box"]
    wx0, wy0, wx1, wy1 = _bounds([p for e in host for p in (e[:2], e[2:])])
    k = 0 if wx1 - wx0 >= wy1 - wy0 else 1  # the wall runs along x or y
    near = [e[i + 1 - k] for e in host for i in (0, 2) if hole["box"][k] - 60 <= e[i + k] <= hole["box"][k + 2] + 60]
    straight = near and abs(min(near) - (wy0, wx0)[k]) < 0.1 and abs(max(near) - (wy1, wx1)[k]) < 0.1
    if straight:
        x0, y0, x1, y1 = (x0, wy0, x1, wy1) if k == 0 else (wx0, y0, wx1, y1)
    return {"edges": _box_edges((x0, y0, x1, y1)), "true": bool(straight)}


def _on_plan(view, place):
    """What a plan already shows inside its rooms: (boxes of room labels, line pieces of doors, stairs and the like), in the walls'
    frame. place: a paper point -> that frame."""
    texts, lines = [], []
    for g in view.getElementsByTagName("g"):
        what = g.getAttribute("class")
        for t in g.getElementsByTagName("text"):
            rows = t.getElementsByTagName("tspan") or [t]
            words = max(len("".join(c.data for c in r.childNodes if c.nodeType == 3)) for r in rows)
            x, y, w, h = float(t.getAttribute("x")), float(t.getAttribute("y")), 0.3 * 2.5 * words + 0.5, 1.4 * len(rows) + 0.4
            if re.match(r"rotate\(-?(90|89\.99)", t.getAttribute("transform")):  # a name written up a pipe
                w, h = h, w
            texts.append(_bounds([place(x + i * w, y + j * h) for i in (-1, 1) for j in (-1, 1)]))
        if what.startswith(("IfcWall", "IfcSpace", "IfcSlab", "IfcRoof", "IfcCovering", "IfcWindow")):
            continue
        for path in (n for n in g.childNodes if n.nodeName == "path"):  # an element's cut, or what lies beyond the cut
            for part in path.getAttribute("d").split("M")[1:]:
                try:
                    pts = [place(*(float(v) for v in p.split(","))) for p in part.replace("Z", "").replace("L", " ").split()]
                except (ValueError, TypeError):  # not made of straight lines
                    continue
                lines += [(*a, *b) for a, b in zip(pts, pts[1:])]
    return texts, lines


def add(doc, group_, kind, view, model, drawn, scale):
    """Draw a view's dimensions into group_. view: the engine's group for it; drawn: every paper point it draws. Returns
    the paper box of what was added, or None."""
    import json
    plane, page = json.loads(view.getAttribute("ifc:plane")), json.loads(view.getAttribute("ifc:matrix3"))
    ox, oy = page[0][2], page[1][2]
    guids = {g.getAttribute("ifc:guid"): g.getAttribute("class") for g in view.getElementsByTagName("g") if g.getAttribute("ifc:guid")}
    of = lambda cls: [model.ifc.by_guid(g) for g, c in guids.items() if c.startswith(cls)]  # noqa: E731
    before = len(group_.childNodes)
    turn, sides, plan = 0.0, {}, None
    if kind == "plan":
        sides, turn, plan = _plan_rows(model, of("IfcWall"), of("IfcColumn"), plane)
    local = _turn([((x - ox) * scale, (oy - y) * scale) for x, y in drawn], -turn)
    x0, y0, x1, y1 = _bounds(local)
    if kind != "plan":
        up, base = [plane[i][1] for i in range(3)], sum(plane[i][3] * plane[i][1] for i in range(3)) * 1000
        marks = [(z * up[2] - base, z, name) for z, name in model.storeys if y0 - 1 <= z * up[2] - base <= y1 + 1]
        eaves = wall_top([max(v[2] for v in model.mesh(w)[0]) for w in model.ifc.by_type("IfcWall") if model.mesh(w)[0]],
                         marks[-1][1] if marks else y0)
        eaves = [] if eaves is None or not y0 < eaves * up[2] - base < y1 else [eaves * up[2] - base]
        stops = [y0]
        for v in sorted([m[0] for m in marks] + eaves) + [y1]:
            if v - stops[-1] > 1:
                stops.append(v)
        sides["right"] = [[(v, None) for v in r] for r in ([stops] if 2 < len(stops) <= MOST else []) + [[y0, y1]]]
        if kind == "section":
            cuts = [_edges(cut_rings(*model.mesh(w), plane)) for w in of("IfcWall")]
            cuts = [c for c in cuts if c]
            points = [p for c in cuts for e in c for p in (e[:2], e[2:])]
            faces = cross_walls([_edges(cut_rings(*model.mesh(w), plane)) for w in of("IfcWall") if cut_square(*model.mesh(w), plane)])
            rows = [faces] if 4 < len(faces) <= MOST else []
        else:
            rows = []
            points = [(sum((a - plane[i][3] * 1000) * plane[i][0] for i, a in enumerate(v)), 0)
                      for w in model.ifc.by_type("IfcWall") for v in model.mesh(w)[0]]
        ends = _bounds(points)[::2] if points else (x0, x1)
        sides["bottom"] = [[(v, None) for v in r] for r in [*rows, ends]]
        last = -math.inf
        for v, z, name in marks:
            if v / scale - last >= 5.5:
                last = v / scale
                level(doc, group_, ox + x0 / scale - LEVEL_W - 2, oy - v / scale, z / 1000, name)
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    ex, ey = (c, -s), (-s, -c)  # the frame's x and y on the paper
    neg = lambda d: (-d[0], -d[1])  # noqa: E731
    places = {"bottom": (ex, neg(ey), -y0), "top": (ex, ey, y1), "left": (ey, neg(ex), -x0), "right": (ey, ex, x1)}
    reach = [(ox + x0 / scale - LEVEL_W - 2, oy - y0 / scale)] if len(group_.childNodes) > before else []
    for side, rows in sides.items():
        along, out, edge = places[side]
        at = edge / scale + FIRST
        for breaks in rows:
            if len(breaks) < 2 or breaks[-1][0] - breaks[0][0] < 1:
                continue
            measured = breaks[0][1] is not None
            row(doc, group_, [(v, y or 0) for v, y in breaks], (ox, oy), along, out, at, scale, None if measured else edge / scale + 1.5)
            size = height(breaks, scale)
            for v in (breaks[0][0], breaks[-1][0]):
                reach.append((ox + along[0] * v / scale + out[0] * (at + size - ROW + 3), oy + along[1] * v / scale + out[1] * (at + size - ROW + 3)))
            at += size
    if plan:
        up = _above(_upright(ey))
        texts, lines = _on_plan(view, lambda x, y: _turn([((x - ox) * scale, (oy - y) * scale)], -turn)[0])
        columns = [_edges([_turn(r, -turn) for r in cut_rings(*model.mesh(c_), plane)]) for c_ in of("IfcColumn")]
        columns = [c_ for c_ in columns if c_]
        walls_box = _bounds([p for es in plan[0] for e in es for p in (e[:2], e[2:])])
        rows = angled.rows(plan[0], plan[2], columns, texts, lines, scale, (ex, ey), walls_box) if plan[2] else []
        beside(doc, group_, rows, (ox, oy), ex, ey, scale)
        numbers, runs = angled.in_the_way(rows, scale, (ex, ey))
        found = rooms.dimension(plan[0], plan[1], columns, texts + numbers, lines + runs, scale, up[0] * ex[0] + up[1] * ex[1] < 0)
        inside(doc, group_, found, (ox, oy), ex, ey, scale)
    return _bounds(reach) if reach else None
