"""Piping isometrics: one sheet per line of pipe, with every length, height, end, support and numbered part, and its bill of materials.

A line is drawn as its centre line, x, y and z 120 degrees apart, and not to scale: each direction is squeezed on its own (spread()), so what
lines up in the model lines up on paper and every piece is long enough to read. Words and numbers go where nothing else is; when
something finds no place the line is stretched, and then put on larger paper. The verifier reads the sheet back with isocheck.py."""
import math

import numpy as np

import paper as papers

C30, S30 = math.cos(math.pi / 6), 0.5
AX = np.array([[C30, S30], [C30, -S30], [0.0, -1.0]])  # where x, y and z go on paper; its y runs down
SAME = 1.0  # mm in the model: closer than this is one place
NUMBER, WORDS, SMALL = 2.4, 2.4, 2.2  # mm of paper: dimensions; notes and list; balloons
ROW = 5.0  # paper: a row of the list
LIST_W = 100.0
ORDER = ("pipe", "bend", "tee", "reducer", "flange", "valve")
LEAST = {"pipe": 6.0, "bend": 5.0, "tee": 5.0, "reducer": 7.0, "flange": 3.4, "valve": 11.0}  # paper: how short a piece may get
STRETCH = [(1, 1, 1), (1.3, 1.3, 1.3), (1.5, 1, 1), (1, 1.5, 1), (1, 1, 1.5), (1.6, 1.6, 1.6), (2.1, 1.4, 1.4), (1.4, 2.1, 1.4), (1.4, 1.4, 2.1), (2.2, 2.2, 2.2), (3, 3, 3)]
MOST = 260  # pieces: more than this never fits
NOTE = ("Lengths in mm, along centre lines and to flange faces. Not to scale. x, y and heights (EL, in m) are the model's. Dots: butt welds.")
CSS = """
.blender-mcp-iso path { fill: none; stroke: #000; stroke-width: 0.13; }
.blender-mcp-iso path.run { stroke-width: 0.8; stroke-linecap: butt; stroke-linejoin: round; }
.blender-mcp-iso path.bar { stroke-width: 0.5; }
.blender-mcp-iso path.body { fill: #fff; stroke-width: 0.35; }
.blender-mcp-iso path.stem { stroke-width: 0.25; }
.blender-mcp-iso path.wheel { stroke-width: 0.5; }
.blender-mcp-iso path.mark, .blender-mcp-iso circle.mark { fill: #000; stroke: none; }
.blender-mcp-iso path.gap { stroke: #fff; stroke-width: 2.6; }
.blender-mcp-iso path.arrow { fill: #000; stroke: none; }
.blender-mcp-iso circle { fill: #000; }
.blender-mcp-iso circle.ring { fill: #fff; stroke: #000; stroke-width: 0.18; }
.blender-mcp-iso path.hatch { stroke-width: 0.1; }
.blender-mcp-iso path.shaft { stroke-width: 0.35; }
.blender-mcp-iso path.rule { stroke-width: 0.13; }
.blender-mcp-iso path.rule.head { stroke-width: 0.35; }
"""


class TooLong(ValueError):
    """A line that fits no sheet."""


class Full(Exception):
    """No free place on this layout; stretch it."""


def on_paper(v):
    return np.asarray(v, float) @ AX


def wide(text, size, each=0.6):
    return max(1, len(text)) * size * each


def turn(a, b):
    """How far b is turned from a on paper: the area between them."""
    return float(a[0] * b[1] - a[1] * b[0])


def unit(v):
    return v / np.linalg.norm(v)


# --- the line, from the model

def collect(ifc, wanted=None):
    """Lines of pipe whose pieces are joined through ports: [{"guid", "name", "pieces", "supports", "ends"}], and why others can't be drawn:
    {name: why}. wanted: GlobalIds of the systems to draw, or None for every line in the model."""
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.system as us
    import ifcopenshell.util.unit as uu
    k = uu.calculate_unit_scale(ifc) * 1000
    lines, left = [], {}
    held = [a for a in ifc.by_type("IfcDiscreteAccessory") if " support " in (a.Name or "")]
    for system in ifc.by_type("IfcSystem"):
        if wanted is not None and system.GlobalId not in wanted:
            continue
        els = [e for r in system.IsGroupedBy for e in r.RelatedObjects if e.is_a("IfcElement") and e.Representation]
        kinds = {e: _kind(e, ue) for e in els}
        els = [e for e in els if kinds[e]]
        if not any(kinds[e] == "pipe" for e in els):
            continue
        name = " ".join((system.Name or "Pipe").split())
        pieces, ends, bad = [], [], 0
        for el in els:
            ports = us.get_ports(el)
            at = [_matrix(up, p, k) for p in ports]
            if len(ports) != (3 if kinds[el] == "tee" else 2):
                bad += 1
                continue
            spots = [m[:3, 3] for m in at]
            made_of = ", ".join(m.Name for m in ue.get_materials(el) if m.Name) if kinds[el] != "valve" else ""
            piece = {"guid": el.GlobalId, "kind": kinds[el], "name": " ".join((el.Name or "").split()), "ends": spots, "mid": None,
                     "what": " ".join((getattr(ue.get_type(el), "Name", None) or kinds[el]).replace("_", " ").split()) + (f", {made_of}" if made_of else "")}
            if kinds[el] == "tee":
                a, b = max(((i, j) for i in range(3) for j in range(i)), key=lambda q: np.linalg.norm(spots[q[0]] - spots[q[1]]))  # noqa: B023
                piece["mid"], piece["ends"] = (spots[a] + spots[b]) / 2, [spots[a], spots[b], spots[3 - a - b]]
            elif kinds[el] == "bend":
                (a, u), (b, v) = ((m[:3, 3], m[:3, 2]) for m in at)
                s = np.linalg.lstsq(np.stack([u, -v], 1), b - a, rcond=None)[0]
                piece["mid"] = a + s[0] * u
            elif kinds[el] in ("reducer", "valve"):
                piece.update(_shape(el, spots, piece["what"], kinds[el]))
            pieces.append(piece)
            for p, spot in zip(ports, spots):
                other = us.get_connected_port(p)
                there = us.get_port_element(other) if other else None
                if there is None or there not in kinds:
                    ends.append({"at": spot, "to": _whose(there, ue) if there else None, "el": el})
        if bad or not pieces:
            left[name] = f"{bad} of its {len(els)} pieces have no two ends to join"
            continue
        for e in ends:  # equipment is joined to the piece, not to a port: a piece with some at both ends has the nearer one here
            el = e.pop("el")
            if e["to"] is None:
                met = [r.RelatingElement if r.RelatedElement == el else r.RelatedElement for r in [*el.ConnectedTo, *el.ConnectedFrom] if r.is_a("IfcRelConnectsElements")]
                far = {m: _away(e["at"], m) for m in met if not m.is_a("IfcDiscreteAccessory")}
                e["to"] = _whose(min(far, key=far.get), ue) if far and min(far.values()) < 5 else "open end"
        supports = []
        for a in sorted((a for a in held if a.Name.startswith(f"{system.Name} support ")), key=lambda a: int("0" + "".join(filter(str.isdigit, a.Name.rsplit(" ", 1)[-1])))):
            m = _matrix(up, a, k)
            supports.append({"name": a.Name, "at": m[:3, 3], "from": "floor" if m[2, 2] < -0.9 else "above" if m[2, 2] > 0.9 else "wall"})
        lines.append({"guid": system.GlobalId, "name": name, "pieces": pieces, "supports": supports, "ends": ends})
    return lines, left


def _matrix(up, el, k):
    m = np.array(up.get_local_placement(el.ObjectPlacement), float)
    m[:3, 3] *= k
    return m


def _verts(el):
    import ifcopenshell.geom
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    return np.array(ifcopenshell.geom.create_shape(s, el).geometry.verts).reshape(-1, 3) * 1000


def _away(at, el):
    """How far a place is from the box around an element, or around the nearest part of an assembly."""
    import ifcopenshell.util.element as ue
    boxes = [_verts(e) for e in [el, *ue.get_decomposition(el)] if getattr(e, "Representation", None) and not e.is_a("IfcFeatureElement")]
    return min((float(np.linalg.norm(np.maximum(np.maximum(v.min(0) - at, at - v.max(0)), 0))) for v in boxes), default=math.inf)


def _kind(el, ue):
    of = ue.get_type(el)
    is_a = lambda what: el.is_a(f"Ifc{what}") or of is not None and of.is_a(f"Ifc{what}Type")  # noqa: E731
    if is_a("PipeSegment"):
        return "pipe"
    if is_a("Valve"):
        return "valve"
    return {"BEND": "bend", "JUNCTION": "tee", "TRANSITION": "reducer", "CONNECTOR": "flange"}.get(ue.get_predefined_type(el)) if is_a("PipeFitting") else None


def _whose(el, ue):
    """What to call what an end is on: the whole it is part of, or the line it branches from."""
    system = next((r.RelatingGroup for r in el.HasAssignments if r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem")), None)
    if system is not None:
        return " ".join((system.Name or "pipe").split())
    while (whole := ue.get_aggregate(el)) is not None and whole.is_a("IfcElement"):
        el = whole
    return " ".join((el.Name or el.is_a()[3:]).split())


def _shape(el, spots, what, kind):
    """A reducer's larger end, or a valve's kind and which way its stem stands, from the solid itself."""
    verts = _verts(el)
    way = unit(spots[1] - spots[0])
    if kind == "reducer":
        sizes = []
        for p in spots:
            here = verts[np.abs((verts - p) @ way) < 2]
            sizes.append(np.linalg.norm(here - p, axis=1).max() if len(here) else 0)
        return {"big": int(sizes[1] > sizes[0])}
    called = next((v for v in ("gate", "globe", "ball", "check") if v in what.lower()), "valve")
    off = verts - (spots[0] + spots[1]) / 2
    off = off - (off @ way)[:, None] * way
    far = np.linalg.norm(off, axis=1)
    stem = off[far > far.max() - 1].mean(0)
    return {"valve": called, "stem": unit(stem) if called != "check" and np.linalg.norm(stem) > 0.5 * far.max() else None}


# --- squeezing it onto paper

def _groups(values):
    """Sorted places along one axis, those within SAME of each other as one."""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > SAME:
            out.append(v)
    return np.array(out)


def stops(line):
    """Where dimensions go to: corners, branches, open ends, bolted faces and the ends of reducers. Also the welds: (stops, welds)."""
    nodes = []
    for p in line["pieces"]:
        for e in p["ends"]:
            node = next((n for n in nodes if np.linalg.norm(n[0] - e) < SAME), None)
            if node is None:
                nodes.append((e, [p["kind"]]))
            else:
                node[1].append(p["kind"])
    at = [p["mid"] for p in line["pieces"] if p["mid"] is not None]
    bolted = lambda kinds: len(kinds) > 1 and set(kinds) <= {"flange", "valve"}  # noqa: E731
    return at + [e for e, kinds in nodes if len(kinds) == 1 or bolted(kinds) or "reducer" in kinds], [e for e, kinds in nodes if len(kinds) > 1 and not bolted(kinds)]


def spread(line, stretch):
    """Where each place of the line goes: a function from the model to a squeezed copy of it, in mm of paper. Each axis has its own scale, which
    changes from one place to the next but never turns round, so what is in line stays in line."""
    stop, _ = stops(line)
    every = np.array([q for p in line["pieces"] for q in [*p["ends"], *([p["mid"]] if p["mid"] is not None else [])]] + [s["at"] for s in line["supports"]])
    values = [_groups(every[:, a]) for a in range(3)]
    index = lambda q: [int(np.abs(values[a] - q[a]).argmin()) for a in range(3)]  # noqa: E731
    wants = []
    for p in line["pieces"]:
        ends = p["ends"]
        for a, b in [(p["mid"], e) for e in ends] if p["mid"] is not None else [(ends[0], ends[1])]:
            wants.append((index(a), index(b), LEAST[p["kind"]]))
    for s in line["supports"]:
        pipe = min((p for p in line["pieces"] if p["kind"] == "pipe"), key=lambda p: _from(s["at"], *p["ends"]))
        wants += [(index(s["at"]), index(e), 2.5) for e in pipe["ends"]]
    for d, at in _straights(line, stop):
        for a, b in zip(at, at[1:]):
            wants.append((index(a), index(b), wide(str(round(np.linalg.norm(b - a))), NUMBER) + 2.0))
    out = []
    for a in range(3):
        gaps = np.clip(np.diff(values[a]) / 24, 1.2, 46.0) * stretch[a]
        need = []
        for i, j, least in wants:
            moved = [x for x in range(3) if i[x] != j[x]]
            if a in moved:
                need.append((*sorted((i[a], j[a])), least if len(moved) == 1 else 0.75 * least))
        x = np.zeros(len(values[a]))
        for n in range(1, len(x)):
            x[n] = max([x[n - 1] + gaps[n - 1], *(x[i] + least for i, j, least in need if j == n)])
        out.append(x)
    return lambda q: np.array([out[a][i] for a, i in enumerate(index(q))])


def _from(p, a, b):
    d = b - a
    t = min(1.0, max(0.0, (p - a) @ d / max(d @ d, 1e-9)))
    return np.linalg.norm(p - a - t * d)


def _stepped(p):
    """An eccentric reducer's own direction, and which way its two ends are out of line; None for any other piece."""
    if p["kind"] != "reducer" or "eccentric" not in p["what"]:
        return None
    way = p["ends"][1] - p["ends"][0]
    moves = [i for i in range(3) if abs(way[i]) > SAME]
    if len(moves) < 2:
        return None
    step = np.eye(3)[min(moves, key=lambda i: abs(way[i]))]
    way = unit(way * (1 - step))
    return way * np.sign(way[np.abs(way).argmax()]), step


def _straights(line, stop):
    """The stops along every straight stretch of pipe, in order: [(way, [places])]. Pipe that goes on in line behind a detour is part of it."""
    out, seen = [], set()
    for p in line["pieces"]:
        for a, b in [(p["mid"], e) for e in p["ends"]] if p["mid"] is not None else [(p["ends"][0], p["ends"][1])]:
            if np.linalg.norm(b - a) < SAME or _stepped(p):
                continue
            way = unit(b - a)
            way = way * np.sign(way[np.abs(way).argmax()])
            on = sorted((s for s in stop if np.linalg.norm(np.cross(s - a, way)) < SAME), key=lambda s: s @ way)  # noqa: B023
            key = tuple(sorted(tuple(np.round(s).astype(int)) for s in on))
            if len(on) > 1 and key not in seen:
                seen.add(key)
                out.append((way, on))
    return out


# --- what is drawn so far, and whether something still has a free place

class Drawn:
    def __init__(self):
        self.pipes, self.lines, self.boxes = np.zeros((0, 2, 2)), np.zeros((0, 2, 2)), []
        self.runs = np.zeros((0, 2, 2))  # the pipe itself, without its symbols
        self.middles, self.reach = np.zeros((0, 2)), np.zeros(0)  # of the boxes: their middles, and how far from those they come

    def add(self, pipes=(), lines=(), box=None):
        if len(pipes):
            self.pipes = np.concatenate([self.pipes, np.array(pipes, float).reshape(-1, 2, 2)])
        if len(lines):
            self.lines = np.concatenate([self.lines, np.array(lines, float).reshape(-1, 2, 2)])
        if box is not None:
            self.boxes.append(box)
            self.middles = np.concatenate([self.middles, [box[0]]])
            self.reach = np.append(self.reach, np.linalg.norm(box[1]) + np.linalg.norm(box[2]))

    def clear(self, box):
        """No pipe, line or word on this box: (middle, half its width, half its height), two ways on paper."""
        if _hits(self.pipes, box, 0.8).any() or _hits(self.lines, box, 0.3).any():
            return False
        mine = _edges(box)
        far = self.reach + np.linalg.norm(box[1]) + np.linalg.norm(box[2]) + 1
        near = [self.boxes[i] for i in np.flatnonzero(((self.middles - box[0]) ** 2).sum(1) < far ** 2)]
        return not any(_hits(mine, b, 0.4).any() or _hits(_edges(b), box, 0.4).any() for b in near)

    def over_words(self, segments):
        segments = np.array(segments, float).reshape(-1, 2, 2)
        if not self.boxes:
            return False
        a, d = segments[:, None, 0], (segments[:, 1] - segments[:, 0])[:, None]
        along = np.clip(((self.middles - a) * d).sum(2) / np.maximum((d ** 2).sum(2), 1e-12), 0, 1)
        close = (((self.middles - a - along[..., None] * d) ** 2).sum(2) < (self.reach + 1) ** 2).any(0)
        return any(_hits(segments, self.boxes[i], 0.3).any() for i in np.flatnonzero(close))


def _edges(box):
    c, u, v = box
    q = np.array([c - u - v, c + u - v, c + u + v, c - u + v])
    return np.stack([q, np.roll(q, -1, 0)], 1)


def _hits(segments, box, more):
    """Which segments come within `more` mm of a box."""
    if not len(segments):
        return np.zeros(0, bool)
    c, u, v = box
    u, v = u * (1 + more / np.linalg.norm(u)), v * (1 + more / np.linalg.norm(v))
    q = (segments - c) @ np.linalg.inv(np.array([u, v]))
    a, d = q[:, 0], q[:, 1] - q[:, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        one, two = (-1 - a) / d, (1 - a) / d
    flat = np.abs(d) < 1e-12
    lo = np.where(flat, np.where(np.abs(a) <= 1, -np.inf, np.inf), np.minimum(one, two)).max(1)
    hi = np.where(flat, np.where(np.abs(a) <= 1, np.inf, -np.inf), np.maximum(one, two)).min(1)
    return np.maximum(lo, 0) <= np.minimum(hi, 1)


def _crossed(segments, one, two):
    """How many segments the line one-two crosses."""
    if not len(segments):
        return 0
    cross = lambda p, q: p[..., 0] * q[..., 1] - p[..., 1] * q[..., 0]  # noqa: E731
    a, b, d = segments[:, 0], segments[:, 1], two - one
    return int(((cross(d, a - one) * cross(d, b - one) < 0) & (cross(b - a, one - a) * cross(b - a, two - a) < 0)).sum())


def _lies_on(segments, one, two):
    """Does the line one-two run along any of the segments?"""
    if not len(segments):
        return False
    u, long = unit(two - one), np.linalg.norm(two - one)
    q = segments - one
    off, at = np.abs(u[0] * q[..., 1] - u[1] * q[..., 0]).max(1), np.sort(q @ u, 1)
    return bool(((off < 0.6) & (np.minimum(at[:, 1], long) - np.maximum(at[:, 0], 0) > 0.4)).any())


def _flat(at, w, h):
    return np.asarray(at, float), np.array([w / 2, 0.0]), np.array([0.0, h / 2])


# --- the layout

def _side(way, a, b):
    """The way a symbol's bars stand: along another axis, so they look square to the pipe."""
    along = unit(on_paper(b - a))
    level = unit(np.array([way[1], -way[0], 0.0])) if np.hypot(*way[:2]) > 0.02 else np.eye(3)[0]
    for s in (np.array([0, 0, 1.0]), np.eye(3)[0], np.eye(3)[1], level):
        q = on_paper(s)
        if abs(s @ way) < 0.02 and abs(turn(along, q / np.linalg.norm(q))) > 0.6:
            return s / np.linalg.norm(q)
    return None


def lay_out(line, stretch):
    """Everything on the sheet but its list: [("piece" | "dim" | ..., what to draw)] in mm of paper around some middle, and its extent."""
    place, (stop, welds), d = spread(line, stretch), stops(line), Drawn()
    P = lambda q: on_paper(place(q))  # noqa: E731
    legs = []  # (piece, from, to) on paper, and the same two places before they were flattened
    numbers = {}
    for p in sorted(line["pieces"], key=lambda p: (ORDER.index(p["kind"]), p["what"])):
        numbers.setdefault(p["what"], len(numbers) + 1)
    items = []
    for p in line["pieces"]:
        kind, ends = p["kind"], [P(e) for e in p["ends"]]
        one = {"guid": p["guid"], "kind": kind, "paths": []}
        if p["mid"] is not None:
            m = P(p["mid"])
            mine = [(m, e, place(p["mid"]), place(r)) for e, r in zip(ends, p["ends"])]
            one["paths"] = [("run", [ends[0], m, ends[1]], "Q")] if kind == "bend" else [("run", [e, m], "L") for e in ends]
        else:
            a, b = ends
            mine = [(a, b, place(p["ends"][0]), place(p["ends"][1]))]
            real = unit(p["ends"][1] - p["ends"][0])
            if kind == "pipe":
                one["paths"] = [("run", [a, b], "L")]
            else:
                if kind == "reducer":
                    real = np.eye(3)[np.abs(real).argmax()] * np.sign(real[np.abs(real).argmax()])
                s = _side(real, place(p["ends"][0]), place(p["ends"][1]))
                s = on_paper(s) if s is not None else np.array([-(b - a)[1], (b - a)[0]]) / np.linalg.norm(b - a)
                if kind == "flange":
                    face = next((e for e, r in zip(ends, p["ends"]) if any(np.linalg.norm(r - t) < SAME for t in stop)), a)
                    one["paths"] = [("run", [a, b], "L"), ("bar", [face - 2.6 * s, face + 2.6 * s], "L")]
                    mine_ink = [(face - 2.6 * s, face + 2.6 * s)]
                    d.add(pipes=mine_ink)
                elif kind == "reducer":
                    wa, wb = (2.4, 1.2) if p["big"] == 0 else (1.2, 2.4)
                    one["paths"] = [("body", [a - wa * s, a + wa * s, b + wb * s, b - wb * s], "Z")]
                    d.add(pipes=[(a - wa * s, b - wb * s), (a + wa * s, b + wb * s), (a - wa * s, a + wa * s), (b - wb * s, b + wb * s)])
                else:
                    q, m = [a - 2.4 * s, a + 2.4 * s, b - 2.4 * s, b + 2.4 * s], (a + b) / 2
                    if p["valve"] == "check":  # one flap across a plain body
                        q = [q[0], q[1], q[3], q[2]]
                        one["paths"] = [("body", q, "Z"), ("stem", [q[0], q[2]], "L"), ("bar", [q[0], q[1]], "L"), ("bar", [q[2], q[3]], "L")]
                    else:
                        one["paths"] = [("body", q, "Z")]
                    d.add(pipes=[(q[i], q[(i + 1) % 4]) for i in range(4)])
                    if p["valve"] in ("globe", "ball"):
                        one["dot"] = (m, 0.9 if p["valve"] == "globe" else 1.3, p["valve"] == "globe")
                        d.add(pipes=[(m - (1.3, 0), m + (1.3, 0))])
                    if p.get("stem") is not None:
                        clean = np.where(np.abs(p["stem"]) > 0.02, p["stem"], 0)
                        up = on_paper(clean)
                        if np.linalg.norm(up) < 0.3 or abs(turn(unit(up), unit(b - a))) < 0.15:
                            raise Full(f"the stem of {p['name']} would lie on its pipe")
                        top, bar = m + 6.5 * unit(up), 2.0 * unit(b - a)
                        one["paths"] += [("stem", [m, top], "L"), ("wheel", [top - bar, top + bar], "L")]
                        d.add(pipes=[(m, top), (top - bar, top + bar)])
        legs += [(p["guid"], *leg) for leg in mine]
        items.append(("piece", one))
        d.add(pipes=[(a, b) for a, b, *_ in mine])
    items.sort(key=lambda i: i[1]["kind"] == "flange")  # on top: a valve doesn't cover the flanges it is bolted to
    items += _breaks(line, legs)
    items.append(("welds", [P(w) for w in welds]))
    d.runs = np.array([(a, b) for _, a, b, *_ in legs])
    _dimensions(line, stop, place, d, items)
    _slants(line, place, d, items)
    said = _ends(line, P, d, items)
    _heights(stop, P, d, items, said)
    _marks(line, P, d, items)
    _balloons(line, P, numbers, d, items)
    pts = np.concatenate([d.pipes.reshape(-1, 2), d.lines.reshape(-1, 2), *(_edges(b)[:, 0] for b in d.boxes)])
    return {"items": items, "lo": pts.min(0), "hi": pts.max(0), "numbers": numbers}


def _breaks(line, legs):
    """Where one pipe passes in front of another, the one behind is broken. Pipes may not touch or lie along each other on paper."""
    kinds, ends, out = {p["guid"]: p["kind"] for p in line["pieces"]}, {p["guid"]: p["ends"] for p in line["pieces"]}, []
    joined = lambda g, h: any(np.linalg.norm(a - b) < SAME for a in ends[g] for b in ends[h])  # noqa: E731
    eye = np.array([1.0, -1.0, 1.0])  # what is further this way is in front
    boxes = np.array([[np.minimum(a, b), np.maximum(a, b)] for _, a, b, *_ in legs])
    for i, (g, a, b, one, two) in enumerate(legs):
        close = np.flatnonzero(((boxes[:i, 0] < boxes[i, 1] + 4) & (boxes[:i, 1] > boxes[i, 0] - 4)).all(1))
        for h, c, e, three, four in (legs[j] for j in close):
            if g == h or joined(g, h):
                continue
            u, v = b - a, e - c
            line_of = unit(two - one)
            if max(np.linalg.norm(np.cross(q - one, line_of)) for q in (three, four)) < 1e-3:
                continue  # one after the other on the same straight: those never meet
            cross, apart = turn(u, v), min(_from(a, c, e), _from(b, c, e), _from(c, a, b), _from(e, a, b))
            if abs(cross) < 0.2 * np.linalg.norm(u) * np.linalg.norm(v):
                if apart < 4:
                    raise Full("two pipes lie on each other")
                if abs(cross) < 1e-9:
                    continue
            s, t = turn(c - a, v) / cross, turn(c - a, u) / cross
            if not (-1e-6 <= s <= 1 + 1e-6 and -1e-6 <= t <= 1 + 1e-6):
                if apart < 2:
                    raise Full("two pipes nearly touch")
                continue
            if {kinds[g], kinds[h]} != {"pipe"} or min(s, 1 - s) * np.linalg.norm(u) < 2.4 or min(t, 1 - t) * np.linalg.norm(v) < 2.4:
                raise Full("a fitting lies on another pipe")
            front = u if (one + s * (two - one)) @ eye > (three + t * (four - three)) @ eye else v
            at = a + s * u
            out.append(("break", (at - 1.9 * unit(front), at + 1.9 * unit(front))))
    return out


def _dimensions(line, stop, place, d, items):
    """A row of lengths beside every straight, and the whole of it outside that. A straight goes on through an eccentric reducer: its row
    then lies on the side the reducer steps to or from, where one line can pass both halves. Without room there the reducer gets its own."""
    witness, todo = [], [(way, at, None) for way, at in _straights(line, stop)]
    key = lambda places: {tuple(np.round(q).astype(int)) for q in places}  # noqa: E731
    for p in line["pieces"]:
        if not _stepped(p):
            continue
        way, step = _stepped(p)
        through = sorted((s for s in stop if any(np.linalg.norm(np.cross(s - e, way)) < SAME for e in p["ends"])), key=lambda s: s @ way)  # noqa: B023
        both = [t for t in todo if t[2] is None and key(t[1]) <= key(through)]
        try:
            witness += _row(way, through, step, place, d, items)
            todo = [t for t in todo if not any(t is b for b in both)]
        except Full:
            witness += _row(way, sorted(p["ends"], key=lambda s: s @ way), step, place, d, items)  # noqa: B023
    for way, at, step in sorted(todo, key=lambda s: -len(s[1])):
        witness += _row(way, at, step, place, d, items)
    items.append(("witness", witness))


def _row(way, at, step, place, d, items):
    """One straight's lengths, put where they cross least; gives its witness lines. step: the way its places are out of line, if they are."""
    spots = [place(q) for q in at]
    on = [on_paper(q) for q in spots]
    along = unit(on_paper((spots[-1] - spots[0]) * (1 if step is None else 1 - step)))
    rows = [list(zip(range(len(at)), range(1, len(at))))] + ([[(0, len(at) - 1)]] if len(at) > 2 else [])
    outward = [s for v in np.eye(3) if abs(v @ way) < 0.02 for s in (v, -v)]
    level = np.array([way[1], -way[0], 0.0])
    if np.abs(way).max() < 0.9999 and np.linalg.norm(level) > 0.02:
        outward += [unit(level), -unit(level)]
    if step is not None:
        outward = [step, -step]
    best = None
    for v in outward:
        out = on_paper(v)
        out = out / np.linalg.norm(out)
        if abs(turn(along, out)) < 0.5:
            continue
        short = [turn(along, q - on[0]) / turn(along, out) for q in on]  # how much nearer to the row each place is than the first
        foot = [q - s * out for q, s in zip(on, short)]
        for off in np.arange(8.0, 47.0, 3.0) + max(short):
            boxes, lines, legs = [], [], []
            for r, row in enumerate(rows):
                o = off + 6.0 * r
                lines += [(foot[i] + o * out, foot[j] + o * out) for i, j in row]
                for i, j in row:
                    number, m = str(round(abs((at[j] - at[i]) @ way))), (foot[i] + foot[j]) / 2 + o * out
                    boxes.append((number, _number_at(m, along, out, number)))
            ends = {i for i, _ in rows[-1]} | {j for _, j in rows[-1]}
            legs = [(on[i] + 1.5 * out, foot[i] + (off + (6.0 if len(rows) > 1 and i in ends else 0) + 1) * out) for i in range(len(on))]
            if not all(d.clear(b) for _, b in boxes) or d.over_words(lines + legs):
                continue
            if any(_lies_on(d.runs, *s) for s in lines + legs) or any(_lies_on(d.lines, *s) for s in lines):
                continue
            mine = np.array(lines + legs)
            if any(_hits(mine, b, 0.05).any() for _, b in boxes):
                continue
            if len(rows) > 1 and any(_hits(_edges(b), boxes[-1][1], 0.3).any() for _, b in boxes[:-1]):
                continue
            cost = off / 10 + 2.5 * sum(_crossed(d.pipes, *s) for s in lines) + sum(_crossed(d.pipes, *s) for s in legs) + 0.4 * sum(_crossed(d.lines, *s) for s in lines + legs)
            if best is None or cost < best[0]:
                best = (cost, boxes, lines, legs)
    if best is None:
        raise Full("no room for a dimension")
    _, boxes, lines, legs = best
    for (number, box), ends in zip(boxes, lines):
        items.append(("dim", {"number": number, "box": box, "line": ends}))
        d.add(box=box)
    d.add(lines=lines + legs)
    return legs


def _number_at(middle, along, out, number):
    """A number's box beside its line, leaning like the plane it measures in."""
    u = along if along[0] > 1e-6 or abs(along[0]) <= 1e-6 and along[1] < 0 else -along
    v = out if turn(u, out) > 0 else -out  # down from the line of writing
    high = 0.7 * NUMBER
    return middle + out * (0.8 + high / 2), u * wide(number, NUMBER, 0.56) / 2, v * high / 2


def _slants(line, place, d, items):
    """Hatching beside a pipe that isn't along an axis, square to the axis it leaves, and its angle: on paper its direction can't be told otherwise."""
    done = set()
    for p in line["pieces"]:
        a, b = p["ends"][:2]
        way = unit(b - a)
        if p["kind"] != "pipe" or np.abs(way).max() > 0.9999:
            continue
        line_of = tuple(np.round(np.cross(a, way)))
        if line_of in done:
            continue
        done.add(line_of)
        moved = [i for i in range(3) if abs(way[i]) > 0.002]
        A, B = place(a), place(b)
        bent = [q["angle"] for q in line["pieces"] if q["kind"] == "bend" and q.get("angle") and any(np.linalg.norm(np.cross(e - a, way)) < SAME for e in q["ends"])]
        said = f"{math.degrees(math.acos(np.abs(way).max())):.1f}".removesuffix(".0") + "°" if len(moved) == 2 else "x {:.0f}, y {:.0f}, z {:.0f}".format(*(b - a))
        if len(moved) == 2 and bent:
            said = f"{bent[0]:.1f}".removesuffix(".0") + "°"
        best = None
        for start, end in ((A, B), (B, A)):
            for first in moved:
                step = end - start
                size = min(1.0, 13.0 / np.linalg.norm(on_paper(step)))
                for shift in (0.15, 0.35, 0.0, 0.5):
                    if shift + size > 1.001 and shift:
                        continue
                    s0 = start + shift * step
                    leg = np.zeros(3)
                    leg[first] = step[first] * size
                    corner, tip = s0 + leg, s0 + size * step
                    n = max(3, int(np.linalg.norm(on_paper(tip - corner)) / 1.6))
                    lines = [(on_paper(s0), on_paper(corner)), (on_paper(corner), on_paper(tip))]
                    lines += [(on_paper(s0 + leg * t), on_paper(s0 + size * step * t)) for t in np.linspace(0, 1, n + 2)[1:-1]]
                    if d.over_words(lines):
                        continue
                    cost = sum(_crossed(d.pipes, *s) for s in lines[:2]) + 0.3 * sum(_crossed(d.lines, *s) for s in lines[:2])
                    if best is None or cost < best[0] - 0.01:
                        best = (cost, lines, on_paper((corner + corner + s0 + tip) / 4))
        if best is None:
            raise Full("no room for the hatching of a slanting pipe")
        _, lines, middle = best
        d.add(lines=lines)
        _call(d, items, "slant", [middle], [said], hatch=lines, spots=(4, 6, 8, 11, 14, 18))


def _call(d, items, about, anchors, words, hatch=(), spots=(7, 10, 13, 17, 21, 26, 32, 40, 50), under=True):
    """Words in a free place near one of these points, with a line to it."""
    w, h = max(wide(s, WORDS) for s in words) + 1, 3.2 * len(words) + 0.6
    for r in spots:
        best = None
        for n, at in enumerate(anchors):
            for g in range(0, 360, 15):
                u = np.array([math.cos(math.radians(g)), math.sin(math.radians(g))])
                joint = at + r * u
                right = u[0] >= 0
                middle = joint + [(w / 2 if right else -w / 2), -h / 2]
                box = _flat(middle, w, h - 0.7)
                foot = (joint, joint + [w if right else -w, 0])
                if not d.clear(box) or d.over_words([(at, joint), foot]) or _hits(np.array([(at, joint)]), box, 0.0).any():
                    continue
                own = at + 0.9 * u
                cost = 3 * (_crossed(d.pipes, own, joint) + _crossed(d.pipes, *foot)) + 0.6 * (_crossed(d.lines, own, joint) + _crossed(d.lines, *foot)) + min(abs(g - k) for k in (30, 150, 210, 330)) / 60 + 0.1 * n
                if best is None or cost < best[0]:
                    best = (cost, at, joint, foot, box)
        if best is not None and (best[0] < 3 or r == spots[-1]):
            break
    if best is None:
        raise Full(f"no room for {words[0]!r}")
    _, at, joint, foot, box = best
    d.add(lines=[(at, joint), foot], box=box)
    left = box[0][0] - w / 2 + 0.5
    texts = [(s, (left, joint[1] - 0.9 - 3.2 * (len(words) - 1 - i))) for i, s in enumerate(words)]
    items.append(("note", {"about": about, "texts": texts, "lines": [(at, joint), foot], "hatch": list(hatch)}))


def height(z):
    return f"EL {'-' if round(z) < 0 else '+'}{abs(round(z)) / 1000:.3f}"


def _ends(line, P, d, items):
    said = set()
    for e in line["ends"]:
        name = e["to"] if len(e["to"]) <= 26 else e["to"][:25] + "…"
        x, y, z = (round(float(c)) for c in e.get("said", e["at"]))
        _call(d, items, "end", [P(e["at"])], [name, f"x {x}  y {y}", height(e["at"][2])])
        said.add(z)
    return said


def _heights(stop, P, d, items, said):
    """One height for every level the line has a corner, a branch or a face at, unless an end says it already."""
    levels = {}
    for s in stop:
        levels.setdefault(round(float(s[2])), []).append(s)
    for z in sorted(levels):
        if not any(abs(z - v) <= 1 for v in said):
            _call(d, items, "height", [P(s) for s in levels[z]], [height(levels[z][0][2])])
            said.add(z)


def _marks(line, P, d, items):
    for n, s in enumerate(line["supports"], 1):
        pipe = min((p for p in line["pieces"] if p["kind"] == "pipe"), key=lambda p: _from(s["at"], *p["ends"]))
        a, b = map(P, pipe["ends"])
        t = np.linalg.norm(P(s["at"]) - a) / max(1e-9, np.linalg.norm(b - a))
        at = a + min(1, t) * (b - a)
        _call(d, items, "support", [at], [f"S{n}"], spots=(5, 7, 9, 12, 16, 21, 27, 35))
        items.append(("mark", at))


def _balloons(line, P, numbers, d, items):
    """Every piece's number in a circle, a valve's name beside it."""
    r = 2.3
    for p in sorted(line["pieces"], key=lambda p: p["kind"] != "valve"):
        at = P(p["mid"]) if p["kind"] == "tee" else (P(p["ends"][0]) + P(p["ends"][1])) / 2
        if p["kind"] == "bend":
            a, b = map(P, p["ends"])
            at = (a + 2 * P(p["mid"]) + b) / 4  # on the curve
        tag = p["name"] if p["kind"] == "valve" else None
        w = wide(tag, WORDS) if tag else 0
        best = None
        for far in (7, 9, 11.5, 14, 17, 20, 24, 29, 35, 42, 50):
            for g in range(0, 360, 15):
                u = np.array([math.cos(math.radians(g)), math.sin(math.radians(g))])
                c = at + far * u
                if not d.clear(_flat(c, 2 * r + 0.4, 2 * r + 0.4)):
                    continue
                own, edge = at + 0.9 * u, c - r * u
                if d.over_words([(own, edge)]):
                    continue
                name = None
                if tag:
                    name = next((b for b in (_flat(c + [s * (r + 0.7 + w / 2), 0], w, 0.75 * WORDS) for s in (1, -1)) if d.clear(b)), None)
                    if name is None:
                        continue
                cost = far / 6 + 4 * _crossed(d.pipes, own, edge) + 0.7 * _crossed(d.lines, own, edge)
                if best is None or cost < best[0]:
                    best = (cost, c, (own, edge), name)
            if best is not None and best[0] < far / 6 + 1:
                break
        if best is None:
            raise Full(f"no room for the number of {p['name']}")
        _, c, leader, name = best
        d.add(lines=[leader], box=_flat(c, 2 * r, 2 * r))
        if name:
            d.add(box=name)
        items.append(("balloon", {"guid": p["guid"], "number": str(numbers[p["what"]]), "at": c, "r": r, "leader": leader, "tag": (tag, name) if tag else None}))


# --- the sheet

def _el(doc, tag, cls=None, **attributes):
    e = doc.createElement(tag)
    if cls:
        e.setAttribute("class", cls)
    for k, v in attributes.items():
        e.setAttribute(k.replace("_", "-"), f"{v:.3f}" if isinstance(v, float) else str(v))
    return e


def _path(doc, cls, points, end="L"):
    q = [f"{x:.3f},{y:.3f}" for x, y in points]
    return _el(doc, "path", cls, d=f"M{q[0]} Q{q[1]} {q[2]}" if end == "Q" else f"M{' L'.join(q)}" + (" Z" if end == "Z" else ""))


def _text(doc, x, y, said, size=WORDS, anchor="start", bold=False, **more):
    t = _el(doc, "text", x=float(x), y=float(y), style=f"font-size: {size}px; text-anchor: {anchor}" + ("; font-weight: bold" if bold else ""), **more)
    t.appendChild(doc.createTextNode(said))
    return t


def _group(doc, name, *children, **attributes):
    g = _el(doc, "g", f"blender-mcp-iso-{name}", **attributes)
    for c in children:
        g.appendChild(c)
    return g


def _draw(doc, items, shift):
    out = _el(doc, "g", "blender-mcp-iso")
    S = lambda pts: [np.asarray(p) + shift for p in pts]  # noqa: E731
    for what, i in items:
        if what == "piece":
            g = _group(doc, "piece", data_guid=i["guid"], data_kind=i["kind"])
            for cls, pts, end in i["paths"]:
                g.appendChild(_path(doc, cls, S(pts), end))
            if "dot" in i:
                (x, y), r, full = i["dot"][0] + shift, *i["dot"][1:]
                g.appendChild(_el(doc, "circle", "mark" if full else "ring", cx=float(x), cy=float(y), r=float(r)))
            out.appendChild(g)
        elif what == "break":
            a, b = S(i)
            out.appendChild(_group(doc, "break", _path(doc, "gap", [a, b]), _path(doc, "run", [a - 0.1 * (b - a), b + 0.1 * (b - a)])))
        elif what == "welds":
            out.appendChild(_group(doc, "weld", *(_el(doc, "circle", "mark", cx=float(x), cy=float(y), r=0.75) for x, y in S(i))))
        elif what == "witness":
            out.appendChild(_group(doc, "witness", *(_path(doc, "line", S(w)) for w in i)))
        elif what == "mark":
            x, y = i + shift
            out.appendChild(_group(doc, "at", _path(doc, "mark", [(x, y + 0.3), (x - 1.3, y + 2.4), (x + 1.3, y + 2.4)], "Z")))
        elif what == "dim":
            a, b = S(i["line"])
            u, long = unit(b - a), np.linalg.norm(b - a)
            tip = min(2.0, long / 3)
            n = np.array([-u[1], u[0]]) * tip / 6  # as thin as on the plans: three to one
            c, (ux, uy), v = i["box"][0] + shift, unit(i["box"][1]), unit(i["box"][2])
            x, y = c + i["box"][2]
            word = _text(doc, 0, 0, i["number"], NUMBER, "middle", transform=f"matrix({ux:.5f} {uy:.5f} {v[0]:.5f} {v[1]:.5f} {x:.3f} {y:.3f})")
            out.appendChild(_group(doc, "dim", _path(doc, "line", [a, b]), _path(doc, "arrow", [a, a + tip * u + n, a + tip * u - n], "Z"),
                                   _path(doc, "arrow", [b, b - tip * u + n, b - tip * u - n], "Z"), word))
        elif what == "note":
            g = _group(doc, "note", *(_path(doc, "hatch", S(h)) for h in i["hatch"]), *(_path(doc, "leader", S(w)) for w in i["lines"]), data_about=i["about"])
            for s, (x, y) in i["texts"]:
                g.appendChild(_text(doc, x + shift[0], y + shift[1], s))
            out.appendChild(g)
        elif what == "balloon":
            c = i["at"] + shift
            g = _group(doc, "balloon", _path(doc, "leader", S(i["leader"])), _el(doc, "circle", "ring", cx=float(c[0]), cy=float(c[1]), r=float(i["r"])),
                       _text(doc, c[0], c[1] + 0.35 * SMALL, i["number"], SMALL, "middle"), data_guid=i["guid"])
            if i["tag"]:
                name, box = i["tag"]
                g.appendChild(_text(doc, box[0][0] + shift[0], box[0][1] + shift[1] + 0.35 * WORDS, name, WORDS, "middle", bold=True))
            out.appendChild(g)
    return out


def materials(line, numbers):
    """The bill of materials: [{"no", "what", "quantity", "cuts"}], cuts for pipe only."""
    out = []
    for what, n in numbers.items():
        its = [p for p in line["pieces"] if p["what"] == what]
        cuts = sorted((float(np.linalg.norm(p["ends"][1] - p["ends"][0])) for p in its), reverse=True) if its[0]["kind"] == "pipe" else []
        out.append({"no": str(n), "what": what, "quantity": f"{sum(cuts) / 1000:.3f} m" if cuts else str(len(its)), "cuts": [f"{c:.0f}" for c in cuts]})
    return out


def _wrapped(cuts, room):
    """The cut lengths on as many lines as they need."""
    lines, now = [], "Cut lengths"
    for i, c in enumerate(cuts):
        more = f" {c}" + ("," if i < len(cuts) - 1 else "")
        if wide(now + more, SMALL, 0.52) > room:
            lines.append(now)
            now = more.strip()
        else:
            now += more
    return [*lines, now]


def _table(doc, line, numbers, x, y):
    """The bill of materials and the supports, their top left corner at x, y: (group, height)."""
    g, top = _el(doc, "g", "blender-mcp-iso-list"), y
    rule = lambda at, head=False: g.appendChild(_path(doc, "rule head" if head else "rule", [(x, at), (x + LIST_W, at)]))  # noqa: E731
    g.appendChild(_text(doc, x, y + 3, "Bill of materials", 3, bold=True))
    y += 5
    for at, s, anchor in ((x + 1, "No.", "start"), (x + 10, "Part", "start"), (x + LIST_W - 1, "Quantity", "end")):
        g.appendChild(_text(doc, at, y + 3.2, s, 2.0, anchor))
    y += 4.5
    rule(y, True)
    for r in materials(line, numbers):
        row = _group(doc, "row", _text(doc, x + 1, y + 3.4, r["no"], data_col="no"), _text(doc, x + 10, y + 3.4, r["what"], data_col="what"),
                     _text(doc, x + LIST_W - 1, y + 3.4, r["quantity"], WORDS, "end", data_col="quantity"))
        y += ROW
        if r["cuts"]:
            said = _wrapped(r["cuts"], LIST_W - 12)
            for i, s in enumerate(said):  # one text for the reader of the file, one line each for the reader of the sheet
                row.appendChild(_text(doc, x + 10, y + 2.2 + 3.2 * i, s, SMALL, data_col=f"cuts{i}" if i else "cuts"))
            y += 3.2 * len(said) + 0.6
        g.appendChild(row)
        rule(y)
    if line["supports"]:
        y += 5
        g.appendChild(_text(doc, x, y + 3, "Supports", 3, bold=True))
        y += 5
        spots = ((1, "No.", "no", "start"), (10, "Held from", "from", "start"), (52, "x", "x", "end"), (70, "y", "y", "end"), (LIST_W - 1, "Pipe centre", "level", "end"))
        for at, s, _, anchor in spots:
            g.appendChild(_text(doc, x + at, y + 3.2, s, 2.0, anchor))
        y += 4.5
        rule(y, True)
        for n, s in enumerate(line["supports"], 1):
            said = {"no": f"S{n}", "from": s["from"], "x": str(round(float(s["at"][0]))), "y": str(round(float(s["at"][1]))), "level": height(s["at"][2])}
            g.appendChild(_group(doc, "support", *(_text(doc, x + at, y + 3.4, said[k], WORDS, anchor, data_col=k) for at, _, k, anchor in spots)))
            y += ROW
            rule(y)
    return g, y - top


def _north(doc, at, north):
    """An arrow to north as it lies in this view, 14 mm long."""
    t = math.radians(north or 0.0)
    v = on_paper([-math.sin(t), math.cos(t), 0.0])
    v = unit(v)
    n, a, b = np.array([-v[1], v[0]]), at - 7 * v, at + 7 * v
    return _group(doc, "north", _path(doc, "shaft", [a, b]), _path(doc, "arrow", [b, b - 4 * v + 1.2 * n, b - 4 * v - 1.2 * n], "Z"),
                  _text(doc, *(b + 3.2 * v + [0, 1.2]), "N", 3.4, "middle", bold=True))


def sheet(doc, line, first="A3", north=None, title_h=20.0, block_w=190.0):
    """One line on the smallest sheet from `first` up that holds it: {"paper", "size", "groups", "room": (the frame's corners, the title
    block's), "note"}. title_h and block_w: the title block's height and most width."""
    if len(line["pieces"]) > MOST:
        raise TooLong(f"it has {len(line['pieces'])} pieces, too many for one sheet, even A0")
    names = list(papers.SIZES)
    done, bare, why, edge, pad = {}, {}, {}, papers.BORDER, papers.PAD
    sides = (line, _turned(line))
    numbers = {}
    for p in sorted(line["pieces"], key=lambda p: (ORDER.index(p["kind"]), p["what"])):
        numbers.setdefault(p["what"], len(numbers) + 1)
    _, tall = _table(doc, line, numbers, 0.0, 0.0)
    for name in names[names.index(first):]:
        w, h = papers.SIZES[name]
        room = np.array([w - 2 * (edge + pad) - LIST_W - 6, h - 2 * (edge + pad) - title_h - 4])
        if tall > room[1] or room[0] < 60:
            continue
        for key in [(side, stretch) for side in (0, 1) for stretch in STRETCH]:
            side, stretch = key
            if key not in bare:
                place = spread(sides[side], stretch)
                at = np.array([on_paper(place(q)) for p in sides[side]["pieces"] for q in p["ends"]])
                bare[key] = np.ptp(at, axis=0)
            if (bare[key] > room).any():  # the pipe alone is too large for this paper
                continue
            if key not in done:
                try:
                    done[key] = lay_out(sides[side], stretch)
                except Full as exc:
                    done[key] = None
                    why.setdefault(str(exc))
            got = done[key]
            if got is None:
                continue
            size = got["hi"] - got["lo"]
            if (size > room).any():
                continue
            shift = np.array([edge + pad, edge + pad]) + room / 2 - (got["lo"] + got["hi"]) / 2
            # north in the corner that is furthest from the drawing
            taken = np.array([q + shift for q in _ink(got["items"])])
            corners = [np.array([edge + pad + a, edge + pad + b]) for a, b in ((12, 12), (room[0] - 12, 12), (12, room[1] - 12), (room[0] - 12, room[1] - 12))]
            spot = max(corners, key=lambda c: np.abs(taken - c).max(1).min())  # noqa: B023
            if np.abs(taken - spot).max(1).min() < 13:
                continue
            table, _ = _table(doc, line, numbers, w - edge - pad - LIST_W, edge + pad)
            drawn = _draw(doc, got["items"], shift)
            drawn.appendChild(_north(doc, spot, (north or 0.0) + 90 * side))
            drawn.appendChild(table)
            block = (np.array([max(edge, w - edge - block_w), h - edge - title_h]), np.array([w - edge, h - edge]))
            return {"paper": name, "size": (w, h), "groups": [drawn], "room": ((np.array([edge, edge]), np.array([w - edge, h - edge])), block), "note": NOTE}
    if done and not any(done.values()):
        raise TooLong(f"it can't be drawn clearly from either side: {', '.join(why)}")
    raise TooLong("it fits no sheet, not even A0")


def _turned(line):
    """The same line seen from the next corner: a quarter turn, with the places it says still the model's."""
    t = lambda v: None if v is None else np.array([-v[1], v[0], v[2]])  # noqa: E731
    return {**line, "ends": [{**e, "at": t(e["at"]), "said": e["at"]} for e in line["ends"]], "supports": [{**s, "at": t(s["at"])} for s in line["supports"]],
            "pieces": [{**p, "ends": [t(e) for e in p["ends"]], "mid": t(p["mid"]), **({"stem": t(p["stem"])} if "stem" in p else {})} for p in line["pieces"]]}


def _ink(items):
    """Points on everything drawn, close enough together to keep clear of."""
    out = []
    for what, i in items:
        lines = {"piece": lambda: [p for _, p, _ in i["paths"]], "dim": lambda: [i["line"]], "witness": lambda: i, "note": lambda: i["lines"], "balloon": lambda: [i["leader"]]}.get(what)  # noqa: B023
        for w in lines() if lines else []:
            for a, b in zip(w, w[1:]):
                out += [a + (np.asarray(b) - a) * t for t in np.linspace(0, 1, max(2, int(np.linalg.norm(np.asarray(b) - a) / 3)))]
        if what == "note":
            out += [np.array(at) for _, at in i["texts"]]
    return out
