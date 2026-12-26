"""The verifier's own reading of the DXF drawings (blender_mcp/dxf.py writes them): the file's raw codes, without a DXF library, compared with the
SVG sheet for places, sizes and words, and with the rendered sheet for what is missing or should be hidden. Plain numpy and shapely."""
import math
import re
from pathlib import Path

import numpy as np
import shapely

NEAR = 0.03  # mm of paper: how far a line may be from the sheet's
CAP = 0.716  # Arial's capitals, of its size


# ---- reading

def _pairs(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [(int(c), v) for c, v in zip(lines[::2], lines[1::2])]


def _chunks(pairs):
    """Split at every code 0."""
    out = []
    for c, v in pairs:
        if c == 0:
            out.append([])
        if out:
            out[-1].append((c, v))
    return out


def _points(pairs, x=10, y=20):
    xs, ys = [float(v) for c, v in pairs if c == x], [float(v) for c, v in pairs if c == y]
    return np.array(list(zip(xs, ys))).reshape(-1, 2)


def _entity(pairs):
    kind, get = pairs[0][1], lambda code, other=0.0: next((float(v) for c, v in pairs if c == code), other)
    word = lambda code, other="": next((v for c, v in pairs if c == code), other)  # noqa: E731
    e = {"kind": kind, "layer": word(8), "paper": get(67) == 1, "linetype": word(6, "BYLAYER")}
    if kind == "LWPOLYLINE":
        e.update(points=_points(pairs), closed=int(get(70)) & 1 == 1)
    elif kind == "HATCH":
        first = next(i for i, (c, _) in enumerate(pairs) if c == 91)
        rings, now = [], None
        for c, v in pairs[first + 1:]:
            if c == 92:
                now = []
                rings.append(now)
            elif c == 97 or c == 75:
                now = None
            elif now is not None and c in (10, 20):
                now.append(float(v))
        e.update(rings=[np.array(r).reshape(-1, 2) for r in rings], solid=get(70) == 1)
    elif kind == "TEXT":
        held = get(72) or get(73)
        e.update(text=word(1).replace("%%%", "%"), height=get(40), angle=get(50), lean=get(51), wide=get(41, 1.0), before=get(72) / 2,
                 at=np.array([get(11), get(21)] if held else [get(10), get(20)]))
    elif kind == "MTEXT":
        said = "".join(v for c, v in pairs if c in (3, 1))
        e.update(text=re.sub(r"\\([\\{}])", r"\1", said), height=get(40), angle=get(50), lean=0.0, wide=1.0, before=(get(71) - 4) / 2)
        up = np.array([-math.sin(math.radians(e["angle"])), math.cos(math.radians(e["angle"]))])
        e["at"] = np.array([get(10), get(20)]) - up * e["height"] / 2  # held in the middle of its height
    elif kind == "VIEWPORT":
        e.update(id=int(get(69)), at=(get(10), get(20)), wide=get(40), high=get(41), view_at=np.array([get(12), get(22)]), view_height=get(45))
    return e


def read(path):
    """{"units", "linetypes": {name: its dashes}, "layers", "entities"} of a DXF file."""
    pairs = _pairs(path)
    sections = {}
    for i, (c, v) in enumerate(pairs):
        if (c, v) == (0, "SECTION"):
            end = next(j for j in range(i, len(pairs)) if pairs[j] == (0, "ENDSEC"))
            sections[pairs[i + 1][1]] = pairs[i + 2:end]
    head, units = sections["HEADER"], None
    for i, (c, v) in enumerate(head):
        if (c, v) == (9, "$INSUNITS"):
            units = int(head[i + 1][1])
    linetypes, layers = {}, set()
    for t in _chunks(sections["TABLES"]):
        name = next((v for c, v in t if c == 2), "")
        if t[0][1] == "LTYPE":
            linetypes[name] = [float(v) for c, v in t if c == 49]
        elif t[0][1] == "LAYER":
            layers.add(name)
    return {"units": units, "linetypes": linetypes, "layers": layers, "entities": [_entity(e) for e in _chunks(sections["ENTITIES"])]}


# ---- the sheet

def _drawn(root):
    """(pieces of line n x 2 x 2, the class each belongs to) of an SVG sheet, all its outlines, and its words."""
    lines, kinds, words = [], [], []

    def walk(e, kind, sheet):
        own = e.getAttribute("class")
        if own and e.tagName == "g":
            found = [c for c in own.split() if c.startswith("Ifc") and c != "IfcBuildingStorey"] or [c for c in own.split() if c.startswith("blender-mcp") or c == "projection"]
            kind = found[0] if found else kind
        sheet = sheet or any(own.startswith(f"blender-mcp-{n}") for n in ("title", "note", "north"))
        if e.tagName == "path":
            for part in re.split(r"(?=M)", e.getAttribute("d")):
                pts, last = [], None
                for key, nums in re.findall(r"([MLQZz])([^MLQZz]*)", part):
                    v = np.array([float(x) for x in re.findall(r"-?\d*\.?\d+(?:e[-+]?\d+)?", nums)]).reshape(-1, 2)
                    if key == "Q":
                        k = np.linspace(0, 1, 65)[1:, None]
                        for c, d in zip(v[::2], v[1::2]):
                            pts += list((1 - k) ** 2 * pts[-1] + 2 * k * (1 - k) * c + k * k * d)
                    elif key in "Zz":
                        pts.append(pts[0])
                    else:
                        pts += list(v)
                lines.extend(zip(pts, pts[1:]))
                kinds.extend([kind] * max(0, len(pts) - 1))
        elif e.tagName in ("circle", "rect"):
            get = lambda n: float(e.getAttribute(n) or 0)  # noqa: E731
            if e.tagName == "circle":
                a = np.linspace(0, 2 * np.pi, 97)
                pts = np.stack([get("cx") + get("r") * np.cos(a), get("cy") + get("r") * np.sin(a)], 1)
            else:
                x, y, w, h = map(get, ("x", "y", "width", "height"))
                pts = np.array([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)])
            lines.extend(zip(pts, pts[1:]))
            kinds.extend([kind] * (len(pts) - 1))
        elif e.tagName == "text":
            said = "".join(c.data for c in e.childNodes if c.nodeType == 3)
            at, run = np.array([float(e.getAttribute("x") or 0), float(e.getAttribute("y") or 0)]), np.array([1.0, 0])
            lean = 0.0
            turn = [float(x) for x in re.findall(r"-?\d*\.?\d+", e.getAttribute("transform"))]
            if e.getAttribute("transform").startswith("rotate"):
                c, s = math.cos(math.radians(turn[0])), math.sin(math.radians(turn[0]))
                m = np.array([[c, -s], [s, c]])
                at, run = m @ (at - turn[1:3]) + turn[1:3], m[:, 0]
            elif turn:
                m = np.array([[turn[0], turn[2]], [turn[1], turn[3]]])
                at, run = m @ at + turn[4:6], m[:, 0]
                lean = 90 - math.degrees(math.acos(-m[:, 0] @ m[:, 1] / np.linalg.norm(m[:, 0]) / np.linalg.norm(m[:, 1])))
            if said.strip():
                words.append({"text": said, "at": at, "run": run / np.linalg.norm(run), "kind": kind, "sheet": sheet, "lean": lean})
        for c in e.childNodes:
            if c.nodeType == 1 and c.tagName not in ("defs", "style"):
                walk(c, kind, sheet)
    walk(root, "", False)
    return np.array(lines, float).reshape(-1, 2, 2), np.array(kinds), words


def _box(at, run, long, high, before, grow=0.0):
    """The outline of words on paper, a share of them before the point that holds them; paper runs down, so up is to the left of the way they run, turned."""
    up = np.array([run[1], -run[0]])
    a = at - run * long * before
    return shapely.Polygon([a - run * grow - up * (0.25 * high + grow), a + run * (long + grow) - up * (0.25 * high + grow),
                            a + run * (long + grow) + up * (high + grow), a - run * grow + up * (high + grow)])


def problems(root, d, place, scale, gray=None, px=None):
    """What is wrong with one DXF file. root: its SVG sheet; d: read(); place: a point of the view (mm along, mm up) -> paper, None for a sheet
    without a scale; gray, px: the rendered sheets and paper -> pixel."""
    x0, y0, wide, high = (float(v) for v in root.getAttribute("viewBox").split())
    lines, kinds, words = _drawn(root)
    out = [] if d["units"] == 4 else ["it isn't in millimetres"]
    sheet = lambda p: np.stack([p[:, 0] + x0, y0 + high - p[:, 1]], 1)  # noqa: E731
    if place is None:
        real, size = sheet, 1.0
    else:
        o = np.asarray(place((0.0, 0.0)), float)
        m = np.stack([np.asarray(place(v), float) - o for v in ((1000.0, 0.0), (0.0, 1000.0))], 1) / 1000
        real, size = (lambda p: p @ m.T + o), scale
        ports = [e for e in d["entities"] if e["kind"] == "VIEWPORT" and e["paper"] and e["id"] > 1]
        if len(ports) != 1 or abs(ports[0]["view_height"] / ports[0]["high"] / scale - 1) > 1e-3:
            out.append(f"its layout doesn't show the drawing at 1:{scale:g}")
        elif np.abs(real(ports[0]["view_at"][None])[0] - sheet(np.array([ports[0]["at"]]))[0]).max() > 0.05:
            out.append("its layout shows the drawing in the wrong place")
    entities = [{**e, "to": sheet if e["paper"] else real, "by": 1.0 if e["paper"] else size} for e in d["entities"] if e["kind"] != "VIEWPORT"]

    # words
    said = [e for e in entities if e["kind"] in ("TEXT", "MTEXT")]
    left, boxes, layer_of = list(said), [], {}
    for w in words:
        best = None
        for e in left:
            at = e["to"](e["at"][None])[0]
            a = math.radians(e["angle"])
            run = np.array([math.cos(a), -math.sin(a)])
            if e["text"] == w["text"] and np.linalg.norm(at - w["at"]) < 0.1 and run @ w["run"] > 0.999:
                best = (e, at, run)
                if abs((e["lean"] - w["lean"] + 180) % 360 - 180) < 1:
                    break
        if best is None:
            out.append(f"the words {w['text']!r} are missing, changed or in the wrong place")
            continue
        e, at, run = best
        left = [o for o in left if o is not e]
        cap = e["height"] / e["by"]
        if abs((e["lean"] - w["lean"] + 180) % 360 - 180) >= 1:
            out.append(f"the words {w['text']!r} lean {e['lean']:.0f} degrees, not {w['lean']:.0f}")
        if not 1.0 < cap < 8:
            out.append(f"the words {w['text']!r} are {cap:.1f} mm high on paper")
        if w["sheet"] != e["paper"] and place is not None:
            out.append(f"the words {w['text']!r} are {'on the layout' if e['paper'] else 'in the model'}")
        boxes.append(_box(at, run, 0.75 * len(w["text"]) * cap / CAP, cap, e["before"], 0.5))
        layer_of.setdefault(w["kind"], []).append(e["layer"])
    out += [f"it has words that aren't on the sheet: {e['text']!r}" for e in left]

    # every line of the file lies on one of the sheet's
    tree = shapely.STRtree(shapely.linestrings(lines)) if len(lines) else None
    strokes, areas = [], []
    for e in entities:
        if e["kind"] == "LWPOLYLINE":
            pts = e["to"](np.vstack([e["points"], e["points"][:1]]) if e["closed"] else e["points"])
            strokes.append((e, pts))
        elif e["kind"] == "HATCH":
            area = shapely.Polygon()
            for r in e["rings"]:
                area = area.symmetric_difference(shapely.make_valid(shapely.Polygon(e["to"](r))))
            areas.append((e, area))
            strokes += [(e, e["to"](np.vstack([r, r[:1]]))) for r in e["rings"]]
        elif e["kind"] not in ("TEXT", "MTEXT"):
            out.append(f"it has a {e['kind']}, which nothing on the sheet asks for")
    for e, pts in strokes if tree is not None else ():
        test = np.concatenate([pts, (pts[1:] + pts[:-1]) / 2])
        (_, which), far = tree.query_nearest(shapely.points(test), return_distance=True, all_matches=False)
        cut = 0.35 if e["kind"] == "HATCH" else NEAR  # an area may end where white covers it: on a line, or half a white stroke from one
        bad = far > cut
        if bad.mean() > (0.5 if e["kind"] == "HATCH" else 0):
            out.append(f"a line on layer {e['layer']!r} is in the wrong place, {far.max() * e['by']:.0f} mm off")
        by, near = tree.query(shapely.points(test), predicate="dwithin", distance=NEAR)
        mine = []
        for i in np.flatnonzero(~bad):
            on = set(kinds[near[by == i]])
            if e["kind"] == "HATCH":
                on -= {"projection"}  # what is cut is often outlined a second time there, but never filled
            if len(on) == 1:  # where lines of several kinds run over each other says nothing
                mine += on
        if len(mine):
            names, count = np.unique(mine, return_counts=True)
            layer_of.setdefault(str(names[count.argmax()]), []).append(e["layer"])

    # what is on the sheet has the layer of its kind, and parts of different kinds have different ones
    if any(e["layer"] in ("", "0") or e["layer"] not in d["layers"] for e in entities):
        out.append("something has no layer of its own")
    most = {k: max(set(v), key=v.count) for k, v in layer_of.items() if k}
    apart = ("IfcWall", "IfcDoor", "IfcWindow", "IfcColumn", "IfcSlab", "IfcValve", "IfcPipeSegment", "blender-mcp-dims", "blender-mcp-dim", "blender-mcp-title")
    names = [(k, most[k]) for k in apart if k in most]
    for i, (k, layer) in enumerate(names):
        for o, other in names[i + 1:]:
            if layer == other and {k, o} != {"blender-mcp-dims", "blender-mcp-dim"}:
                out.append(f"{k} and {o} are on the same layer {layer!r}")
    if gray is None or px is None:
        return _short(out)

    # the picture: nothing on it is missing from the file, and nothing of the file is hidden on it
    left_, top = (int(round(v)) for v in px((x0, y0)))
    right, low = (int(round(v)) for v in px((x0 + wide, y0 + high)))
    pic = gray[max(0, top):low, max(0, left_):right]
    per = (right - left_) / wide  # pixels to the mm
    pad = np.pad(pic, 1, constant_values=1.0)
    dark_near = np.min([pad[1 + i:pad.shape[0] - 1 + i, 1 + j:pad.shape[1] - 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)], axis=0)
    written = shapely.union_all(boxes) if boxes else shapely.Polygon()
    for e, pts in strokes:
        if e["kind"] == "HATCH":
            continue
        way = shapely.LineString(pts)
        if way.length < 1.5:
            continue
        test = shapely.get_coordinates(shapely.line_interpolate_point(way, np.arange(0.25, way.length - 0.2, 0.25)))
        test = test[~shapely.intersects(written, shapely.points(test))]
        if len(test) < 4:
            continue
        at = np.clip(((test - (x0, y0)) * per).astype(int), 0, (pic.shape[1] - 1, pic.shape[0] - 1))
        light = float((dark_near[at[:, 1], at[:, 0]] > 0.97).mean())
        if light > (0.55 if d["linetypes"].get(e["linetype"]) else 0.25):
            out.append(f"a line on layer {e['layer']!r} is hidden on the sheet ({light:.0%} of it)")
    pieces = [np.stack([p[:-1], p[1:]], 1) for _, p in strokes if len(p) > 1]  # each straight piece by itself: found faster than long lines
    have = [*(shapely.linestrings(np.concatenate(pieces)) if pieces else ()), *(a for _, a in areas), *boxes]
    if not have:
        return _short([*out, "it is empty"])
    drawn, near = shapely.STRtree(have), max(0.3, 2 / per)

    def lost(spots, name):
        far = np.ones(len(spots), bool)
        far[drawn.query(shapely.points(spots), predicate="dwithin", distance=near)[0]] = False
        if far.sum() > 3:
            x, y = np.median(spots[far], axis=0)
            out.append(f"{name} on the sheet is missing from it, around {x - x0:.0f}, {y - y0:.0f} mm from its top left corner")
        return far.sum() > 3
    # the sheet's own lines, where they show: thin ones are only grey on the picture
    long = np.linalg.norm(lines[:, 1] - lines[:, 0], axis=1)
    count = np.maximum(1, np.ceil(long / 0.25)).astype(int)
    which = np.repeat(np.arange(len(lines)), count)
    share = (np.arange(len(which)) - np.repeat(np.cumsum(count) - count, count) + 0.5) / count[which]
    spots = lines[which, 0] + (lines[which, 1] - lines[which, 0]) * share[:, None]
    at = np.clip(((spots - (x0, y0)) * per).astype(int), 0, (pic.shape[1] - 1, pic.shape[0] - 1))
    spots = spots[dark_near[at[:, 1], at[:, 0]] < 0.85]
    if not (len(spots) and lost(spots, "a line")):
        rows, cols = np.nonzero(pic < 0.5)  # and what is dark for any other reason
        if len(rows):
            lost(np.stack([(cols + 0.5) / per + x0, (rows + 0.5) / per + y0], 1), "something")
    return _short(out)


def _short(out):
    """A few of one sheet's faults, so that the other sheets' are seen too."""
    return out if len(out) <= 4 else [*out[:3], f"and {len(out) - 3} more"]
