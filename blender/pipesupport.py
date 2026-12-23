"""Where the supports of a pipe run go: a post on the floor, a clamp hung from above or a bracket on a wall, each on level, plain pipe with
a clear way to what holds it. Pure numpy, in mm; pipework.py makes them, and the verifier measures them with pipecheck.py."""
import math

import numpy as np

import piping

# The most between two supports of steel pipe with water in it, and the hanger's rod: engineeringtoolbox.com/piping-support-d_362.html, in feet
# and inches there, rounded down to 50 mm and up to a metric rod. It leaves out DN32 and DN125: those take the next smaller size's.
SPANS = {15: 2100, 20: 2100, 25: 2100, 32: 2100, 40: 2700, 50: 3000, 65: 3350, 80: 3650, 100: 4250, 125: 4250, 150: 5150, 200: 5750, 250: 6700, 300: 7000}
HOSTS = {"floor": ("IfcSlab", "IfcFooting", "IfcBeam"), "above": ("IfcSlab", "IfcRoof", "IfcBeam"), "wall": ("IfcWall",)}
REACH = {"floor": 6000, "above": 6000, "wall": 1000}  # no further from the pipe's middle than this
STEP = 10  # between the places tried
UP = np.array([0.0, 0, 1])


def rod(dn):
    return 10 if dn <= 50 else 13 if dn <= 100 else 16 if dn <= 150 else 20


def sizes(kind, od):
    """A support's own measures: its plates and what stands between them. Rules of thumb, not a calculation."""
    if kind == "floor":
        return {"plate": max(120.0, round(1.2 * od, -1)), "thick": 10.0, "post": min(114.0, max(42.0, round(0.5 * od))), "least": od / 2 + 60}
    if kind == "above":
        return {"plate": 80.0, "thick": 8.0, "ring": 6.0, "wide": 40.0, "least": od / 2 + 50}
    return {"plate": 100.0, "thick": 10.0, "arm": 60.0, "high": max(50.0, round(0.5 * od)), "least": od / 2 + 30}


def solid(key, kind, verts, faces):
    """Something that can hold a pipe or be in the way: its IFC class and its mesh in the world."""
    verts, faces = np.asarray(verts, float), np.asarray(faces, int)
    host = next((c for c in ("IfcSlab", "IfcFooting", "IfcBeam", "IfcRoof", "IfcWall") if kind.startswith(c)), None)
    return {"key": key, "host": host, "verts": verts, "faces": faces, "lo": verts.min(0), "hi": verts.max(0)}


def _box(kind, od):
    """The room a support needs in its own axes, X along the pipe and Z towards what holds it: (low corner, high corner), up to Z = 0 at the
    far end; and where rays from beside the pipe have to meet it."""
    m = sizes(kind, od)
    half = m["plate"] / 2
    if kind == "wall":
        return (-half, od / 2 + 1, -od / 2), (half, od / 2 + 2 * m["high"]), [(x, y, 0.0) for x in (-half + 1, 0, half - 1)
                                                                             for y in (od / 2 + 1, od / 2 + m["high"], od / 2 + 2 * m["high"] - 1)]
    side = max(half, od / 2 + m.get("ring", 0))
    return (-half, -side, od / 2 + 1), (half, side), [(x, y, od / 2 + 1) for x in (-half + 1, 0, half - 1) for y in (-half + 1, 0, half - 1)]


def axes(way, to, kind):
    """A support's own axes in the world, as rows: along the pipe, across, and towards what holds it. A bracket's Y points down."""
    x = way if kind != "wall" or np.cross(to, way) @ UP < 0 else -way
    return np.array([x, np.cross(to, x), to])


def _held(at, way, kind, to, od, solids, own):
    """A support of this kind here, or None: a flat face square to it, wide enough for its plate, with nothing before it. A solid without a
    key is space to keep free."""
    m, (lo, hi, rays) = axes(way, to, kind), _box(kind, od)
    far = REACH[kind]
    corners = np.array([m.T @ (x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], far)]) + at
    near = [s for s in solids if (s["lo"] <= corners.max(0)).all() and (s["hi"] >= corners.min(0)).all()]
    faces, host = [], None
    for ray in rays:
        first = None
        for s in near:
            if s["host"] in HOSTS[kind]:
                for a, b, slope in piping.crossings(s["verts"], s["faces"], at + m.T @ ray, to):
                    if b > 0 and (first is None or a < first[0]):
                        first = (a, slope, s)
        if first is None or first[0] < 0 or first[1] < 0.999 or (host is not None and first[2] is not host):
            return None
        host = first[2]
        faces.append(first[0] + ray[2])
    face = float(np.mean(faces))
    if np.ptp(faces) > 1 or not sizes(kind, od)["least"] <= face <= far:
        return None
    top = np.array([hi[0], hi[1], face - 1])
    whole, own_shape = [(lo, top)], [(lo, top)]
    if kind != "wall":  # plates at both ends and something thin between them
        thin = (sizes(kind, od)["post"] if kind == "floor" else 20) / 2
        own_shape = [(lo, (hi[0], hi[1], lo[2] + 20)), ((-thin, -thin, lo[2]), (thin, thin, face - 1)), ((lo[0], lo[1], face - 12), top)]
    for s in near:
        if s is host or (own is not None and s["key"] == own):
            continue
        v = (s["verts"] - at) @ m.T
        tri = v[s["faces"]]
        for a, b in own_shape if s["key"] is None else whole:  # space to keep free: only what really stands in it counts
            if (np.all(tri.min(1) < b, 1) & np.all(tri.max(1) > a, 1)).any():
                return None
        if any(a < face - lo[2] and b > 0 for a, b, _ in piping.crossings(s["verts"], s["faces"], at + m.T @ np.array([0.7, (lo[1] + hi[1]) / 2 + 0.3, lo[2]]), to)):
            return None  # inside it, or it stands right in the way
    return {"at": at, "way": way, "to": to, "kind": kind, "face": face, "host": host["key"]}


def plan(parts, held, od, spacing, only, solids):
    """The supports of a run, in order. parts: its pieces from start to end as {"start", "end", "long": how much of it counts, "plain":
    level, straight pipe a support can hold, "key"}; held: whether equipment or a tee holds each end. No more than `spacing` of the pipe's
    length, risers left out, goes without; from an open end no more than half of it. only: the one kind to use, or None for the shortest."""
    total = sum(p["long"] for p in parts)
    first, last = 0.0 if held[0] else -spacing / 2, total + (0.0 if held[1] else spacing / 2)
    begins = np.cumsum([0.0, *(p["long"] for p in parts)])
    known = {}

    def there(s):
        """The support at this distance along the run, or None."""
        s = round(s / STEP) * STEP
        if s in known:
            return known[s]
        known[s] = None
        for p, b in zip(parts, begins):
            if not p["plain"] or not b < s < b + p["long"]:
                continue
            way = (p["end"] - p["start"]) / p["long"]
            tries = []
            for kind in HOSTS if only is None else (only,):
                room = sizes(kind, od)["plate"] / 2 + 10
                if s - b < room or b + p["long"] - s < room:
                    continue
                side = np.cross(UP, way)
                for to in {"floor": (-UP,), "above": (UP,), "wall": (side / np.linalg.norm(side), -side / np.linalg.norm(side))}[kind]:
                    tries.append(_held(p["start"] + way * (s - b), way, kind, to, od, solids, p.get("key")))
            known[s] = min((t for t in tries if t), key=lambda t: t["face"], default=None)
        return known[s]

    def go(even):
        out, here = [], first
        while total and last - here > spacing + 0.5:
            step = (last - here) / math.ceil((last - here) / spacing - 1e-6) if even else spacing
            low = here + sizes("floor", od)["plate"] + 20
            spots = np.arange(math.ceil(max(low, 0) / STEP), math.floor(min(here + spacing, total) / STEP) + 1) * STEP
            for s in sorted(spots, key=lambda s: (abs(s - here - step), -s)):
                if there(s):
                    out.append(known[round(s / STEP) * STEP])
                    here = float(s)
                    break
            else:
                return out, here
        return out, None

    out, stuck = go(True)
    if stuck is not None:
        out, stuck = go(False)  # as far apart as they may be: if that doesn't get there, nothing does
    if stuck is None:
        return out
    k = max(0, min(len(parts) - 1, int(np.searchsorted(begins, max(stuck, 0), side="right")) - 1))
    p, along = parts[k], max(stuck, 0) - begins[k]
    at = p["start"] + (p["end"] - p["start"]) * (along / p["long"] if p["long"] else 0)
    what = {"floor": "a floor below", "above": "a slab, roof or beam above", "wall": f"a wall within {REACH['wall']} mm beside it"}
    raise ValueError(f"nothing to hold it within {spacing if stuck >= 0 else spacing / 2:.0f} mm after {piping.spot(at)}: that takes level, plain pipe with a clear "
                     f"way to {what[only] if only else ', '.join(list(what.values())[:2]) + ' or ' + what['wall']}")
