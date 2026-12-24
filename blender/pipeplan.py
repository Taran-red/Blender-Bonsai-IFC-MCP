"""Pipes on the drawings, floor plans first: the engine draws what a plan cuts and what lies below, so a pipe under the ceiling is missing from it.
Here every pipe between a plan's cut and the next floor gets a dashed outline, and every line made by the pipe op its name and size
beside it; every valve has its name. pipeviews.py finds what elevations and sections show of them. The verifier compares both with the pipes themselves in pipeplancheck.py, which shares no code with this.
"""
import math
import re

import numpy as np
import shapely

TEXT = 2.0  # mm of paper
LETTER = 0.58 * TEXT  # Arial's average for names like P-101 DN100
HIGH = 0.4 * TEXT  # half the height of the words
GAP = 0.6  # paper: between a pipe and the words beside it
REACH = 40.0  # paper: how far from its pipe a label may stand
LEADER_FROM = 3.0  # paper: farther than this from its pipe, a label gets a line to it
MOST = 40  # letters
CSS = """
.blender-mcp-overhead path { fill: none; stroke: #000; stroke-width: 0.18; stroke-dasharray: 1.4 0.7; }
.blender-mcp-pipe-labels path, .blender-mcp-valve-labels path, .blender-mcp-height-labels path, .blender-mcp-equipment-labels path { fill: none; stroke: #000; stroke-width: 0.13; }
.blender-mcp-pipe-labels text, .blender-mcp-valve-labels text, .blender-mcp-height-labels text, .blender-mcp-equipment-labels text { font-size: 2px; text-anchor: middle; stroke: #fff; stroke-width: 0.6; paint-order: stroke; }
"""
NOTE = "Dashed: {} above the plan's cut."
HEIGHTS_NOTE = "CL: height of a pipe's centre line above the floor it is on."
SHORTEST = 8.0  # paper: a level stretch that shows less than this has no height beside it


# ---- what there is

def collect(ifc):
    """Every line of pipe with its valves: {"guid", "text" (name and size, None when it isn't one of the pipe op's), "parts": [(verts, faces, straight)],
    "ids": their elements' ids, "levels" (stretches(), of a line with a text), "valves": [{"id", "guid", "text" (its name, None like the line's), "mesh"}]}, world mm. Pipes that belong to no system come as one line without a guid."""
    import ifcopenshell.geom
    import ifcopenshell.util.element as ue
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    s.set("mesher-angular-deflection", 0.2)
    s.set("mesher-linear-deflection", 0.0005)
    lines = {}
    for el in ifc.by_type("IfcElement"):
        kind = ue.get_type(el)
        what = next((k for k in ("PipeSegment", "PipeFitting", "Valve") if el.is_a(f"Ifc{k}") or kind is not None and kind.is_a(f"Ifc{k}Type")), None)
        if not what or not el.Representation:
            continue
        try:
            g = ifcopenshell.geom.create_shape(s, el).geometry
        except RuntimeError:
            continue
        verts, faces = np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)
        if not len(faces):
            continue
        system = next((r.RelatingGroup for r in el.HasAssignments if r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem")), None)
        line = lines.setdefault(system.GlobalId if system else "", {"guid": system.GlobalId if system else "", "text": None, "parts": [], "ids": [], "valves": []})
        size = re.match(r"DN\d+ (?=pipe )", getattr(kind, "Name", None) or "")
        if size and system and system.Name:
            line["text"] = " ".join(system.Name.split())[:MOST - 6] + " " + size.group().strip()
        line["parts"].append((verts, faces, what == "PipeSegment"))
        line["ids"].append(el.id())
        if what == "Valve":
            line["valves"].append({"id": el.id(), "guid": el.GlobalId, "text": " ".join((el.Name or "").split())[:MOST] or None, "mesh": (verts, faces)})
    for line in lines.values():
        for v in line["valves"] if line["text"] is None else ():
            v["text"] = None
        line["levels"] = stretches(ifc, line) if line["text"] else []
    return list(lines.values())


def stretches(ifc, line):
    """The parts of a line that stay at one height: [{"z" (of the centre, world mm), "parts" (its straight pieces)}]. Pieces are joined through their
    ports; what climbs parts them, a valve, a tee or a level bend doesn't."""
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.system as us
    import ifcopenshell.util.unit as uu
    height, of, ports, unit = {}, {}, {}, uu.calculate_unit_scale(ifc) * 1000
    for i, (verts, _, straight) in zip(line["ids"], line["parts"]):
        ports[i] = us.get_ports(ifc.by_id(i))
        if straight:
            ends = [float(up.get_local_placement(p.ObjectPlacement)[2][3]) * unit for p in ports[i]]
            if len(ends) < 2 or max(ends) - min(ends) >= 1:
                continue
            height[i] = float(verts[:, 2].max() + verts[:, 2].min()) / 2
        of[i] = i

    def root(i):
        while of[i] != i:
            i = of[i]
        return i
    for i in of:
        for port in ports[i]:
            other = us.get_connected_port(port)
            there = us.get_port_element(other) if other else None
            if there is not None and there.id() in of:
                of[root(i)] = root(there.id())
    part, out = dict(zip(line["ids"], line["parts"])), []
    for i, z in height.items():
        mine = next((s for s in out if s["root"] == root(i) and abs(s["z"] - z) < 1), None)
        if mine:
            mine["parts"].append(part[i])
        else:
            out.append({"z": z, "root": root(i), "parts": [part[i]]})
    return out


# ---- the outline from above

def _above(tri, z, keep):
    """The part of each triangle (n x 3 x 3) above a height (keep = 1) or below it (-1), as triangles."""
    side = (tri[:, :, 2] - z) * keep
    count = (side > 0).sum(1)
    out = [tri[count == 3]]
    for n in (1, 2):
        part, s = tri[count == n], side[count == n]
        if not len(part):
            continue
        odd = np.argmax(s > 0, 1) if n == 1 else np.argmin(s > 0, 1)  # the corner alone on its side
        rows = np.arange(len(part))
        a, b, c = (part[rows, (odd + k) % 3] for k in range(3))
        da, db, dc = (s[rows, (odd + k) % 3][:, None] for k in range(3))
        ab, ac = a + (b - a) * da / (da - db), a + (c - a) * da / (da - dc)
        out += [np.stack([a, ab, ac], 1)] if n == 1 else [np.stack([ab, b, c], 1), np.stack([ab, c, ac], 1)]
    return np.concatenate(out)


def piece(verts, faces, lo, hi):
    """overhead() of one pipe or fitting, its bore filled: seen from above, an open end is a circle, not a ring."""
    shape = overhead(verts, faces, lo, hi)
    return shapely.union_all([shapely.Polygon(p.exterior) for p in shapely.get_parts(shape) if not p.is_empty])


def overhead(verts, faces, lo, hi):
    """What a solid between two heights covers, seen from above (a shapely shape, world mm)."""
    tri = np.asarray(verts, float)[np.asarray(faces, int)]
    tri = _above(_above(tri[tri[:, :, 2].max(1) > lo], lo, 1), hi, -1)[:, :, :2]
    (x1, y1), (x2, y2) = (tri[:, 1] - tri[:, 0]).T, (tri[:, 2] - tri[:, 0]).T
    tri = tri[np.abs(x1 * y2 - x2 * y1) > 1e-3]
    if not len(tri):
        return shapely.Polygon()
    return _whole(shapely.polygons(tri))


def _whole(shapes):
    seam = 0.05  # mm: closes the hairlines between triangles
    whole = shapely.union_all(shapely.buffer(shapes, seam, join_style="mitre")).buffer(-seam, join_style="mitre").simplify(0.5)  # and the spikes that leaves
    parts = [shapely.Polygon(p.exterior, [r for r in p.interiors if _open(r)]) for p in shapely.get_parts(whole) if not p.is_empty and _open(p.exterior)]
    return shapely.union_all(parts)


def _open(ring):
    """Is this ring wide enough to be seen, not a crack or a speck left from joining triangles?"""
    return not shapely.Polygon(ring).buffer(-1.0).is_empty


def union(shapes):
    shapes = [s for s in shapes if not s.is_empty]
    return _whole(shapes) if shapes else shapely.Polygon()


def _flat(spot):
    """A map from world to paper, given point by point, as (matrix, offset)."""
    o = np.asarray(spot(np.zeros(3)), float)
    return np.stack([np.asarray(spot(np.array(e) * 1000.0), float) - o for e in ((1, 0, 0), (0, 1, 0))], 1) / 1000, o


def _node(doc, tag, **attributes):
    e = doc.createElement(tag)
    for k, v in attributes.items():
        e.setAttribute({"cls": "class"}.get(k, k.replace("_", "-")), v if isinstance(v, str) else f"{v:.3f}")
    return e


def _line(points):
    return "M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in points)


def drawn(doc, shapes, spot, what="overhead", key="data_line"):
    """The dashed outlines as a group. shapes: {a line's guid: its overhead shape}; spot: world mm -> paper."""
    m, o = _flat(spot)
    g = _node(doc, "g", cls=f"blender-mcp-{what}s")
    for guid, shape in shapes.items():
        rings = [r for p in shapely.get_parts(shape) if not p.is_empty for r in (p.exterior, *p.interiors)]
        if rings:
            one = _node(doc, "g", cls=f"blender-mcp-{what}", **{key: guid})
            one.appendChild(_node(doc, "path", d=" ".join(_line(np.array(r.coords)[:, :2] @ m.T + o) for r in rings)))
            g.appendChild(one)
    return g


# ---- labels

def wide(text):
    return LETTER * len(text) + 0.6


def places_for(run, lo, hi, spot):
    """Where a line can be labelled between two heights: {"straights": [(end, end, half its width)], "spots": [(point, half)]} on paper."""
    m, o = _flat(spot)
    scale = 1 / np.linalg.norm(m[:, 0])
    straights, spots = [], []
    for verts, _, straight in run["parts"]:
        if not straight or verts[:, 2].max() <= lo or verts[:, 2].min() >= hi:
            continue
        middle = (verts.max(0) + verts.min(0)) / 2
        way = np.linalg.svd(verts - verts.mean(0), full_matrices=False)[2][0]
        along = (verts - middle) @ way
        half = float(np.linalg.norm((verts - middle) - along[:, None] * way, axis=1).max())
        if np.ptp(along) < 2 * half:  # a stub shorter than it is wide: which way it runs can't be told like this
            spots.append((tuple(m @ middle[:2] + o), half / scale))
            continue
        a, b = middle + way * along.min(), middle + way * along.max()
        level = lo - 1 <= middle[2] < hi
        if level and np.linalg.norm((b - a)[:2]) > 2 * half:
            straights.append((tuple(m @ a[:2] + o), tuple(m @ b[:2] + o), half / scale))
        else:
            spots.append((tuple(m @ middle[:2] + o), half / scale))
    return {"straights": straights, "spots": spots}


def _box(at, half, way, high=HIGH):
    side = np.array([-way[1], way[0]])
    return np.array([at + i * half * way + j * high * side for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def _crossings(at, half, way, p, q):
    """How many of the pieces p-q touch the words' box."""
    if not len(p):
        return 0
    turn = np.stack([way, [-way[1], way[0]]])
    a, b = (p - at) @ turn.T, (q - at) @ turn.T
    d, room = b - a, np.array([half, HIGH + 0.25])
    with np.errstate(divide="ignore", invalid="ignore"):
        t0, t1 = (-room - a) / d, (room - a) / d
    still = np.abs(d) < 1e-9
    first = np.where(still, np.where(np.abs(a) <= room, -np.inf, np.inf), np.minimum(t0, t1)).max(1)
    last = np.where(still, np.where(np.abs(a) <= room, np.inf, -np.inf), np.maximum(t0, t1)).min(1)
    return int(((first <= last) & (last >= 0) & (first <= 1)).sum())


def _inside(at, p, q):
    x, y = at
    hit = (p[:, 1] > y) != (q[:, 1] > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        return bool((hit & (x < p[:, 0] + (q[:, 0] - p[:, 0]) * (y - p[:, 1]) / (q[:, 1] - p[:, 1]))).sum() % 2)


def _ends(pieces):
    e = np.array(pieces, float).reshape(-1, 2, 2)
    return e[:, 0], e[:, 1]


def _from(point, a, b):
    a, d = np.asarray(a, float), np.subtract(b, a)
    return float(np.linalg.norm(point - a - d * min(1.0, max(0.0, float((point - a) @ d / max(d @ d, 1e-12))))))


INSIDE = 0.8  # of a pipe's half width: where the dot of a leader lands, so that it can't be on something behind the pipe


def _tries(run):
    """Every place worth trying for a label: (cost, middle, way of the words, how far off its pipe, point on the pipe)."""
    half = wide(run["text"]) / 2
    for a, b, r in run["straights"]:
        a, b = np.array(a), np.array(b)
        size = float(np.linalg.norm(b - a))
        way = (b - a) / size
        if way[0] < -1e-6 or abs(way[0]) <= 1e-6 and way[1] > 0:  # read from below or from the right
            way = -way
        side = np.array([-way[1], way[0]])
        for k in np.linspace(0, 1, max(3, 2 * int(size / 3) + 1)):
            on = a + (b - a) * k
            over = max(0.0, half - min(k, 1 - k) * size)  # words that run past the pipe's end
            for off in (*np.arange(0, LEADER_FROM, 0.75), *np.arange(LEADER_FROM + 0.5, REACH, 1.5)):
                for s in (-1, 1):
                    for aside in (0, 1, -1) if off > LEADER_FROM else (0,):  # words beside the end of their leader let others past
                        yield (off + 0.8 * over * (not aside) + 3 * abs(k - 0.5) + 0.3 * (s > 0) + 3 * (off > LEADER_FROM) + 2 * abs(aside)
                               - min(size, 60) / 30, on + s * side * (r + GAP + HIGH + off) + aside * (half + 0.5) * way, way, off, on + s * side * INSIDE * r)
        for end in (1, -1) if size < 2 * half else ():  # words longer than the pipe may also start just inside either end of it
            on = (a + b) / 2
            for off in np.arange(0, LEADER_FROM, 0.75):
                for s in (-1, 1):
                    yield (off + 0.5 + 0.8 * (half - size / 2) + 0.3 * (s > 0) - min(size, 60) / 30,
                           on + s * side * (r + GAP + HIGH + off) + end * (half - size / 2 + 0.6) * way, way, off, on + s * side * r)
    for at, r in run["spots"]:
        at = np.array(at)
        for off in np.arange(LEADER_FROM + 0.5, REACH, 1.5):
            for turn in np.radians(np.arange(0, 360, 30)):
                d = np.array([math.cos(turn), math.sin(turn)])
                yield 8 + off, at + d * (r + off) + np.array([half * d[0], HIGH * d[1]]), np.array([1.0, 0.0]), off, at + d * INSIDE * r
    for x0, y0, x1, y1 in run.get("boxes", ()):  # a valve: level words on any side of it
        middle, size = np.array([x0 + x1, y0 + y1]) / 2, np.array([x1 - x0, y1 - y0]) / 2
        if run.get("within") and size[0] > half + 0.5 and size[1] > HIGH + 0.5:  # a tank or a pump can have its name in it
            for up in (0, -0.5, 0.5, -0.75, 0.75):
                yield abs(up) - 1, middle + (0, up * (size[1] - HIGH - 0.5)), np.array([1.0, 0.0]), 0.0, middle
        for off in (*np.arange(0, LEADER_FROM, 0.5), *np.arange(LEADER_FROM + 0.5, REACH, 1.5)):
            for d in np.array([(1.0, 0.0), (-1.0, 0.0), (0.0, -1.0), (0.0, 1.0)]):
                for k in (0, 0.5, -0.5, 1, -1):
                    aside = k * np.abs(d[::-1]) * (size + (off if off > LEADER_FROM else 0))
                    yield (off + 0.6 * abs(k) + 3 * (off > LEADER_FROM), middle + d * (size + GAP + off + np.array([half, HIGH])) + aside,
                           np.array([1.0, 0.0]), off, np.array(run.get("on", middle)))


def nearest_middle(points):
    """The paper point nearest to the middle of them all: seen down its bore, a valve has nothing in the middle."""
    points = np.asarray(points, float)
    return tuple(map(float, points[np.argmin(np.linalg.norm(points - (points.min(0) + points.max(0)) / 2, axis=1))]))


def _away(at, box):
    return math.hypot(max(box[0] - at[0], at[0] - box[2], 0), max(box[1] - at[1], at[1] - box[3], 0))


def place(runs, solids, lines, taken):
    """Where each label goes: [{"text", "at", "way", "leader": None or (from, to)} or None], paper mm. runs: {"text", "straights",
    "spots"} (places_for), for a valve with "boxes" (its corners), "on" (a point of its body) and "line" (the guid of the line it is in), for equipment also with "within" (its name may stand in it) and "body" (its shape); solids: outlines filled black, each a list of (point, point); lines: other lines, better not covered;
    taken: outlines of words, never covered."""
    solid, (p, q) = [_ends(s) for s in solids if len(s)], _ends(lines)
    black = shapely.MultiLineString([s for edges in solids for s in edges])
    taken, out = [shapely.Polygon(t) for t in taken], []
    for n, run in enumerate(runs):
        half, best = wide(run["text"]) / 2, None
        others = [s for i, o in enumerate(runs) if i != n and ("line" not in run or o.get("guid") != run["line"]) for s in o["straights"]]
        mine, boxes = run.get("boxes", ()), [b for i, o in enumerate(runs) if i != n for b in o.get("boxes", ())]
        for cost, at, way, off, on in sorted(_tries(run), key=lambda t: t[0]):
            if best and cost >= best[0]:
                break
            led = off > LEADER_FROM
            if not led and any(_from(at, a, b) - r < off + GAP + HIGH + 0.8 for a, b, r in others):
                continue  # it would read as the other line's
            if mine and not led and any(_away(at, b) < min(_away(at, m) for m in mine) + 0.5 for b in boxes):
                continue  # or as the other valve's
            if any(_crossings(at, half, way, *s) or _inside(at, *s) for s in solid):
                continue
            words = shapely.Polygon(_box(at, half + 0.2, way, HIGH + 0.2))
            if mine and any(words.distance(shapely.LineString((a, b))) < r for o in runs for a, b, r in o["straights"]):
                continue  # a valve's name on a pipe
            if any(words.intersects(t) for t in taken):
                continue
            if not led and run.get("body") is not None and words.distance(run["body"]) > 2:
                continue  # beside the box around it, but not beside the thing
            cost += min(20, 4 * _crossings(at, half, way, p, q))
            leader = None
            if led:
                turn = np.stack([way, [-way[1], way[0]]])
                near = np.clip(turn @ (on - at), (-half, -HIGH), (half, HIGH)) @ turn  # the point of the words nearest to the pipe
                leader = (tuple(at + near), tuple(on))
                strip = shapely.LineString(leader)
                if any(strip.intersects(t) for t in taken):
                    continue
                cost += 8 * (strip.distance(black) < 0.8 if solids else 0)  # a line to a wall's edge seems to mean the wall
            if not best or cost < best[0]:
                best = (cost, {**{k: run[k] for k in ("text", "guid", "line") if k in run}, "at": tuple(at), "way": tuple(way), "leader": leader}, words)
        out.append(best and best[1])
        if best:
            taken.append(best[2])
            if best[1]["leader"]:
                taken.append(shapely.LineString(best[1]["leader"]).buffer(0.2))
    return out


def heights(runs, placed, solids, lines, taken):
    """Where the heights of level stretches go, clear of the names placed before them: (placed as place() does, [[guid, text] of those without room]).
    runs: {"guid", "text", "straights", "spots"} for every stretch that shows; one shorter than SHORTEST goes without."""
    runs = [r for r in runs if r["straights"] and np.ptp([e for a, b, _ in r["straights"] for e in (a, b)], axis=0).max() >= SHORTEST]
    taken = list(taken)
    for t in placed:
        if t:
            taken.append(_box(np.array(t["at"]), wide(t["text"]) / 2 + 0.2, np.array(t["way"]), HIGH + 0.2))
            if t["leader"]:
                taken.append(list(shapely.LineString(t["leader"]).buffer(0.2).exterior.coords))
    out = place([{**r, "spots": []} for r in runs], solids, lines, taken)
    return [t for t in out if t], [[r["guid"], r["text"]] for r, t in zip(runs, out) if not t]


def labels(doc, placed, kind="pipe"):
    """The labels as drawn. kind: "pipe", "valve", "height" or "equipment"."""
    g = _node(doc, "g", cls=f"blender-mcp-{kind}-labels")
    for t in placed:
        one = _node(doc, "g", cls=f"blender-mcp-{kind}-label", **{{"valve": "data_valve", "equipment": "data_item"}.get(kind, "data_line"): t.get("guid", "")})
        if t["leader"]:
            one.appendChild(_node(doc, "path", d=_line(t["leader"])))
            (x, y), r = t["leader"][1], 0.35  # a dot on the pipe it belongs to
            one.appendChild(_node(doc, "circle", cx=float(x), cy=float(y), r=r))
        (x, y), (dx, dy) = t["at"], t["way"]
        x, y = x - dy * 0.36 * TEXT, y + dx * 0.36 * TEXT  # the foot of the words
        turn = math.degrees(math.atan2(dy, dx))
        words = _node(doc, "text", x=float(x), y=float(y), **({"transform": f"rotate({turn:.3f} {x:.3f} {y:.3f})"} if abs(turn) > 1e-3 else {}))
        words.appendChild(doc.createTextNode(t["text"]))
        one.appendChild(words)
        g.appendChild(one)
    return g
