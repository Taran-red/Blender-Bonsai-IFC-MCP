"""Did a moved wall take along what it should, by the right distance, and nothing else? Works on measured meshes only: from
the old model's corners it says where each corner has to be now, one step after the other, and compares that with the new
model. Shares nothing with moves.py. A roof is checked by what must stay true of it: pitch, eaves, overhang, no gaps.
"""
import csv

import numpy as np
import shapely

import ifcopenshell.geom
import ifcopenshell.util.element as ue

NEAR, FAR = 1.0, 25.0  # mm: this close is the same place; this close to a wall is on it
OUT = 2000.0  # mm: a slab's edge this far over an outside wall belongs to it
BETWEEN = 600.0  # mm: slab and floor build-up between two walls in line
FOLLOWS = ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcSpace", "IfcColumn", "IfcBeam", "IfcMember", "IfcPlate")
FRAME = ("IfcColumn", "IfcBeam", "IfcMember", "IfcPlate")


def measure(ifc, only=None):
    """{GlobalId: {"name", "class", "v" (mm), "t", "host", "tilted"}}: every solid, room, opening (or only those); walls without holes."""
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    s.set("disable-opening-subtractions", True)
    out = {}
    for e in only if only is not None else {x.id(): x for c in ("IfcElement", "IfcSpace") for x in ifc.by_type(c)}.values():
        if not e.Representation:
            continue
        g = ifcopenshell.geom.create_shape(s, e).geometry
        v, t = np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)
        if not len(t):
            continue
        host = None
        if e.is_a("IfcFeatureElement"):
            host = next((r.RelatingBuildingElement.GlobalId for r in getattr(e, "VoidsElements", ())), None)
        for r in getattr(e, "FillsVoids", ()):
            host = next((x.RelatingBuildingElement.GlobalId for x in r.RelatingOpeningElement.VoidsElements), None)
        c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        size = np.linalg.norm(c, axis=1)
        big = abs(c[np.argmax(size)][2]) / size.max()
        storey = e
        while storey is not None and not storey.is_a("IfcBuildingStorey"):
            storey = ue.get_container(storey) or ue.get_aggregate(storey)
        kind = next((k for k in FOLLOWS if e.is_a(k)), "opening" if e.is_a("IfcFeatureElement") else "other")
        out[e.GlobalId] = {"name": e.Name or e.GlobalId, "class": e.is_a(), "kind": kind, "v": v, "t": t, "host": host,
                           "tilted": kind in ("IfcSlab", "IfcRoof") and 0.02 < big < 0.9998, "storey": storey.Name or "" if storey is not None else ""}
    return out


# ---- where everything should be


def _along(v, by):
    n = np.array([*by, 0.0]) / np.hypot(*by)
    return np.c_[v @ np.array([-n[1], n[0], 0.0]), v @ n, v[:, 2]]


def _floors(model, g, by):
    """Is there floor on the side the wall can move to (+) and on the other (-)? Shares of its length."""
    b = _along(model[g]["v"], by)
    lo, hi = b.min(0), b.max(0)
    plates = [shapely.union_all(shapely.polygons(_along(m["v"], by)[m["t"]][:, :, :2][_area(_along(m["v"], by)[m["t"]][:, :, :2]) > 1]), grid_size=0.01)
              for m in model.values() if m["kind"] in ("IfcSlab", "IfcSpace") and not m["tilted"] and lo[2] - BETWEEN < m["v"][:, 2].max() and m["v"][:, 2].min() < lo[2] + 100]
    if not plates:
        return None
    floor, at = shapely.union_all(plates), np.linspace(lo[0], hi[0], 23)[1:-1]
    return tuple(float(np.mean(shapely.contains_xy(floor, at, np.full(len(at), n)))) for n in (hi[1] + 300, lo[1] - 300))


def _area(tri):
    a, b = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    return np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2


def _in_line(a, b):
    """Are two walls, given as boxes along the move, over each other?"""
    part = lambda k: min(a[1][k], b[1][k]) - max(a[0][k], b[0][k])  # noqa: E731
    if any(x[1][1] - x[0][1] > x[1][0] - x[0][0] for x in (a, b)):  # one of them runs the other way
        return False
    return part(0) > 0.5 * min(a[1][0] - a[0][0], b[1][0] - b[0][0]) and part(1) > 0.5 * min(a[1][1] - a[0][1], b[1][1] - b[0][1]) \
        and -BETWEEN <= part(2) <= 50


def _goes(model, new, step, box):
    """The walls that move, with those in line on other storeys: {wall: the one it follows}, {wall: its outer side}."""
    by, goes, sides = step["by"], {g: None for g in step["walls"]}, {}
    for g in step["walls"]:
        f = _floors(model, g, by)
        sides[g] = None if f is None else (1 if f[0] < 0.2 <= f[1] else -1 if f[1] < 0.2 <= f[0] else 0)
    if step.get("storeys") != "this":
        todo = list(goes)
        while todo:
            g = todo.pop()
            for o, m in model.items():
                if m["kind"] != "IfcWall" or o in goes or not _in_line(box[g], box[o]):
                    continue
                went = o in new and len(new[o]["v"]) == len(m["v"]) and np.linalg.norm(new[o]["v"].mean(0) - m["v"].mean(0)) > NEAR
                if step.get("storeys") == "all" or sides[g] or (sides[g] is None and went):
                    goes[o], sides[o] = g, sides[g]
                    todo.append(o)
    return goes, sides


def _step(model, new, step):
    """The model one step on: {GlobalId: vertices}, with the walls that go along. Pitched roofs keep their old corners."""
    by, take = step["by"], set(step.get("take", ()))
    q = {g: _along(m["v"], by) for g, m in model.items()}
    box = {g: (p.min(0), p.max(0)) for g, p in q.items()}
    goes, sides = _goes(model, new, step, box)
    d = np.array([*by, 0.0], float)
    out = {}
    for g, m in model.items():
        if g in goes or m["host"] in goes or g in take:
            out[g] = m["v"] + d
            continue
        out[g] = m["v"]
        if m["kind"] not in FOLLOWS or m["tilted"]:
            continue
        if m["kind"] in FRAME:  # in the wall: goes along; a beam that ends on it: that end does; beside it: stays
            p = q[g]
            for w in goes:
                lo, hi = box[w]
                if min(box[g][1][2], hi[2]) - max(box[g][0][2], lo[2]) <= 50 or box[g][1][0] < lo[0] - FAR or box[g][0][0] > hi[0] + FAR:
                    continue
                if box[g][0][1] >= lo[1] - FAR and box[g][1][1] <= hi[1] + FAR:
                    out[g] = m["v"] + d
                elif m["kind"] in ("IfcBeam", "IfcMember") and np.ptp(p[:, 1]) > np.ptp(p[:, 0]):
                    out[g] = m["v"] + ((p[:, 1] >= lo[1] - FAR) & (p[:, 1] <= hi[1] + FAR))[:, None] * d
            continue
        on = np.zeros(len(m["v"]), bool)
        flat = m["kind"] in ("IfcSlab", "IfcRoof")
        cut = m["kind"] == "IfcWall" and _pointed(m)
        for w in goes:
            lo, hi = box[w]
            level = min(box[g][1][2], hi[2]) - max(box[g][0][2], lo[2])
            if level <= (-BETWEEN if flat or cut or m["kind"] == "IfcCovering" else 50) or flat and not sides[w] and sides[w] is not None:
                continue
            p, side = q[g], sides[w]
            a, b = lo[1] - FAR, hi[1] + FAR
            reach = FAR
            if flat and side is not None:
                a, b, reach = (a, b + OUT, OUT) if side > 0 else (a - OUT, b, OUT)
            hit = (p[:, 1] >= a) & (p[:, 1] <= b) & (p[:, 0] >= lo[0] - reach) & (p[:, 0] <= hi[0] + reach)
            if m["kind"] == "IfcWall" and hit.any() and np.ptp(p[:, 1]) > np.ptp(p[:, 0]):
                hit = (p[:, 1] >= a) & (p[:, 1] <= b)  # a wall that ends there: its whole end, also where it runs past the other's
            on |= hit
        out[g] = m["v"] + on[:, None] * d
    return out, goes, sides


def _pointed(m):
    """A wall whose top slopes: what a roof is cut to."""
    v, t = m["v"], m["t"]
    c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    size = np.linalg.norm(c, axis=1)
    return bool(((c[:, 2] > 0.05 * size) & (c[:, 2] < 0.9998 * size) & (size > 100)).any())


# ---- comparing


def _off(points, v, t):
    """Distance from each point to the nearest place on a mesh."""
    a, e0, e1 = v[t[:, 0]], v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]
    n = np.cross(e0, e1)
    size = np.linalg.norm(n, axis=1)
    ok = size > 1e-6
    a, e0, e1, n = a[ok], e0[ok], e1[ok], n[ok] / size[ok, None]
    out = np.empty(len(points))
    for i, p in enumerate(points):
        w = p - a
        high = (w * n).sum(1)
        f = w - high[:, None] * n
        d00, d01, d11 = (e0 * e0).sum(1), (e0 * e1).sum(1), (e1 * e1).sum(1)
        d20, d21 = (f * e0).sum(1), (f * e1).sum(1)
        det = d00 * d11 - d01 ** 2
        x, y = (d11 * d20 - d01 * d21) / det, (d00 * d21 - d01 * d20) / det
        inside = (x >= 0) & (y >= 0) & (x + y <= 1)
        best = np.where(inside, np.abs(high), np.inf)
        for s, e in ((a, e0), (a, e1), (a + e0, e1 - e0)):
            k = np.clip(((p - s) * e).sum(1) / (e * e).sum(1), 0, 1)
            best = np.minimum(best, np.linalg.norm(p - s - k[:, None] * e, axis=1))
        out[i] = best.min()
    return out


def _same(v, w):
    return v.shape == w.shape and np.abs(v - w).max() < 0.01


def _apart(want, m):
    """How far the new shape is from where it should be, at its worst corner."""
    if _same(want, m["v"]):
        return 0.0
    u, k = np.unique(np.round(want, 2), axis=0), np.unique(np.round(m["v"], 2), axis=0)
    if len(u) > 3000 or len(k) > 3000:  # a part from a STEP file: it can only have stayed or moved as a whole
        return float(np.abs(want.min(0) - m["v"].min(0)).max() + np.abs(want.max(0) - m["v"].max(0)).max())
    return float(max(_off(u, m["v"], m["t"]).max(), _off(k, want, m["old_t"]).max()))


def depth(a, b):
    """How far two elements go into each other at most, mm: the least overlap along any of their faces' directions; below 0
    they are apart. The collision search also reports shapes that share a face with a rounding error between them."""
    ways = []
    for m in (a, b):
        c = np.cross(m["v"][m["t"][:, 1]] - m["v"][m["t"][:, 0]], m["v"][m["t"][:, 2]] - m["v"][m["t"][:, 0]])
        size = np.linalg.norm(c, axis=1)
        c = c[size > 1e-6] / size[size > 1e-6, None]
        ways.append(c[np.unique(np.round(c, 4), axis=0, return_index=True)[1]])
    p, q = (m["v"] @ np.vstack(ways).T for m in (a, b))
    return float((np.minimum(p.max(0), q.max(0)) - np.maximum(p.min(0), q.min(0))).min())


def compare(old, new, steps, leave=(), fresh=()):
    """old, new: measure() of the model before and after. steps: [{"walls": [GlobalId], "by": (dx, dy) or "size": {"mm", "room" or "wall"}, "storeys"?, "take"?:
    [GlobalId], "part"?: {"from", "to"} or {"room"}, "roof"?: see bayroofcheck.py}], one with a part last. leave: GlobalIds that other steps of the job
    changed on purpose. fresh: the walls that moving a part made, without the roof's. Returns {"problems", "along", "changed", "fresh", "sizes", "roofs"}."""
    problems, now = [], {g: dict(m) for g, m in old.items()}
    import sizecheck
    along, shifts, shapes, known, roofs, cut = {}, [], {}, {}, [], None  # cut: the roof slab a bay's gable runs into, measured there
    said, off = sizecheck.wrong(new, steps)
    problems += off
    for step in steps:
        if "size" in step:
            step = {**step, "by": sizecheck.by(now, step)}
            if step["by"] is None:
                problems.append(f"the size asked for at {old[step['walls'][0]]['name']} can't be measured in the opened model")
                continue
        if "part" in step:
            import partcheck
            box = {g: (p.min(0), p.max(0)) for g, m in now.items() for p in [_along(m["v"], step["by"])]}
            goes, sides = _goes(now, new, step, box)
            want = partcheck.expect(now, step, goes, sides)
            if step.get("roof", {}).get("shape") == "gable":
                import baygablecheck
                w = max(goes, key=lambda g: box[g][1][2])
                bay = want["shapes"][w], box[w][1][1] - box[w][0][1]
                roofs, wrong = baygablecheck.wrong(old, new, step, *bay)
                problems += wrong
                cut = baygablecheck.main_slab(old, step["by"], bay[0])
            elif "roof" in step:
                import bayroofcheck
                w = max(goes, key=lambda g: box[g][1][2])
                roofs, wrong = bayroofcheck.wrong(new, step, want["shapes"][w], box[w][1][1] - box[w][0][1])
                problems += wrong
            along.update({g: w for g, w in goes.items() if w is not None})
            known, number, wrong = partcheck.match(want, new, fresh, step["by"])
            problems += wrong
            for g, i in want["in"].items():
                if g in new and i in number and new[g]["host"] != number[i]:
                    problems.append(f"{old[g]['name']} doesn't belong to the piece of wall it lies in")
            for g, v in want["moved"].items():
                now[g]["v"] = v
            for g in step.get("take", ()):
                now[g]["v"] = old[g]["v"] + np.array([*step["by"], 0.0])
            shapes = {g: (s, step["by"]) for g, s in want["shapes"].items() if g not in step.get("take", ())}
            continue
        to, goes, sides = _step(now, new, step)
        along.update({g: w for g, w in goes.items() if w is not None})
        shifts.append((step, goes, sides, {g: dict(m) for g, m in now.items()}))
        for g, v in to.items():
            now[g]["v"] = v
    changed = []
    for g, m in old.items():
        if g in leave or m["tilted"]:
            continue
        if g not in new:
            problems.append(f"{m['name']} is gone")
            continue
        want, got = now[g]["v"], {**new[g], "old_t": m["t"]}
        still, moved_ = _same(want, m["v"]), not _same(m["v"], got["v"])
        if moved_:
            changed.append(g)
        if m["kind"] == "IfcWall" and _pointed(m):
            foot = lambda v: v[v[:, 2] < v[:, 2].min() + 1]  # noqa: E731
            a, b = foot(want), foot(got["v"])
            off = max(np.linalg.norm(a[:, None] - b[None], axis=2).min(1).max(), np.linalg.norm(a[:, None] - b[None], axis=2).min(0).max())
        elif g in shapes:
            still, off = False, partcheck.apart(shapes[g][0], got, shapes[g][1])
        else:
            off = _apart(want, got)
        if off > NEAR:
            what = "changed, though nothing asked for it" if still else "stayed behind" if not moved_ else "isn't where it should be now"
            problems.append(f"{m['name']} {what} ({off:.0f} mm off)")
    problems += _roof(old, new, shifts, {*leave, cut})
    changed += [g for g, m in old.items() if m["tilted"] and g in new and not _same(m["v"], new[g]["v"])]
    return {"problems": problems, "along": along, "changed": changed, "fresh": known, "sizes": said, "roofs": roofs}


def top_area(m):
    """The area of the faces that look up, along their slope, m2."""
    v, t = m["v"], m["t"]
    c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]) / 2e6
    size = np.linalg.norm(c, axis=1)
    return float(size[c[:, 2] > 0.02 * size].sum())


def long_side(m):
    """How long a straight wall or beam is on plan, whichever way it runs, mm. None when it isn't a rectangle there (a curved wall)."""
    tri = m["v"][m["t"]][:, :, :2]
    plan = shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01)
    ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(plan).exterior)
    a, b = (np.linalg.norm(ring[k + 1] - ring[k]) for k in (0, 1))
    return max(a, b) if plan.area > 0.95 * a * b else None


# ---- roofs


def _under(m):
    """A roof plane's underside: (its outline on plan, height at a place)."""
    v, t = m["v"], m["t"]
    c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    down = c[:, 2] < -0.02 * np.linalg.norm(c, axis=1)
    n = c[down].sum(0)
    n /= np.linalg.norm(n)
    p = v[t[down][0, 0]]
    flat = shapely.union_all(shapely.polygons(v[t[down]][:, :, :2]), grid_size=0.01)
    return flat, (lambda x, y: p[2] - (n[0] * (x - p[0]) + n[1] * (y - p[1])) / n[2]), n


def _roof(old, new, shifts, leave):
    tilted = [g for g, m in old.items() if m["tilted"] and g not in leave]
    if not tilted:
        return []
    out = [f"{old[g]['name']} is gone" for g in tilted if g not in new]
    if out:
        return out
    was, now = {g: _under(old[g]) for g in tilted}, {g: _under(new[g]) for g in tilted}
    for g in tilted:
        name = old[g]["name"]
        if np.abs(was[g][2] - now[g][2]).max() > 1e-4:
            out.append(f"{name}: the roof's pitch or direction changed")
        if abs(old[g]["v"][:, 2].min() - new[g]["v"][:, 2].min()) > NEAR:
            out.append(f"{name}: the roof's lowest edge is {new[g]['v'][:, 2].min() - old[g]['v'][:, 2].min():+.0f} mm higher than before")
    rim = _whole(was)
    corners = [np.array(p.exterior.coords) for p in _parts(rim)]
    bottom, top = min(old[g]["v"][:, 2].min() for g in tilted), max(old[g]["v"][:, 2].max() for g in tilted)
    for step, goes, sides, model in shifts:
        walls = []
        for w in goes:
            q = _along(model[w]["v"], step["by"])
            if (sides[w] or sides[w] is None) and q[:, 2].max() > bottom - BETWEEN and q[:, 2].min() < top:
                walls.append((q.min(0), q.max(0), sides[w] or 1))
        for i, c in enumerate(corners):
            p, on = _along(np.c_[c, np.zeros(len(c))], step["by"]), np.zeros(len(c), bool)
            for lo, hi, side in walls:
                a, b = (lo[1] - FAR, hi[1] + OUT) if side > 0 else (lo[1] - OUT, hi[1] + FAR)
                on |= (p[:, 0] > lo[0] - OUT) & (p[:, 0] < hi[0] + OUT) & (p[:, 1] > a) & (p[:, 1] < b)
            corners[i] = c + on[:, None] * np.array(step["by"], float)
    want, got = shapely.union_all([shapely.Polygon(c) for c in corners], grid_size=0.01), _whole(now)
    apart = shapely.hausdorff_distance(want.boundary, got.boundary, densify=0.05)
    if apart > 2 * NEAR:
        out.append(f"the roof's outline is {apart:.0f} mm from where it should be")
    holes = lambda shape: sum(len(p.interiors) for p in _parts(shape))  # noqa: E731
    if sum(f.area for f, _, _ in now.values()) - got.area > sum(f.area for f, _, _ in was.values()) - rim.area + 1e-4 * got.area or holes(got) > holes(rim):
        out.append("the roof's planes overlap or leave a gap")
    return out + _joints(old, was, now) + _gables(old, new, was, now, leave)


def _whole(planes):
    return shapely.union_all([f.buffer(0.5, join_style="mitre") for f, _, _ in planes.values()], grid_size=0.01)


def _parts(shape):
    return list(getattr(shape, "geoms", [shape]))


def _step_at(a, b):
    """The largest difference in height between two roof planes where one's corners lie on the other; None when they don't meet."""
    found = [abs(p[1](x, y) - q[1](x, y)) for p, q in ((a, b), (b, a)) for s in _parts(p[0]) for x, y in s.exterior.coords
             if q[0].distance(shapely.Point(x, y)) < 2]
    return max(found, default=None)


def _joints(old, was, now):
    out, all_ = [], list(was)
    for i, g in enumerate(all_):
        for o in all_[:i]:
            a, b = _step_at(was[g], was[o]), _step_at(now[g], now[o])
            if a is not None and a < 2 and (b is None or b > 2):
                out.append(f"the roof's planes {old[o]['name']} and {old[g]['name']} no longer meet" + (f": {b:.0f} mm apart" if b else ""))
    return out


def _reach(m, planes):
    """The largest gap between a pointed wall's top and the roof over it, looked at along its whole length."""
    v, t = m["v"], m["t"]
    foot = v[v[:, 2] < v[:, 2].min() + 1][:, :2]
    mid = foot.mean(0)
    way = np.linalg.svd(foot - mid)[2][0]
    face = np.c_[(v[:, :2] - mid) @ way, v[:, 2]]
    tri = face[t]
    side = shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01)
    lo, _, hi, top = side.bounds
    worst = 0.0
    for s in np.linspace(lo, hi, 42)[1:-1]:
        x, y = mid + s * way
        cut = side.intersection(shapely.LineString([(s, -1e7), (s, 1e7)]))
        over = [h(x, y) for f, h, _ in planes.values() if f.buffer(1).contains(shapely.Point(x, y))]
        if not over or cut.is_empty:
            return np.inf
        worst = max(worst, abs(min(over) - cut.bounds[3]))
    return worst


def _gables(old, new, was, now, leave):
    out = []
    for g, m in old.items():
        if m["kind"] == "IfcWall" and g in new and g not in leave and _pointed(m) and _reach(m, was) < 5:
            gap = _reach(new[g], now)
            if gap > 5:
                out.append(f"{m['name']} no longer reaches the roof: " + (f"{gap:.0f} mm off" if np.isfinite(gap) else "part of it has no roof over it"))
    return out


# ---- the list of changes

SIZES = [f"Size_{a}_{w}_mm" for w in ("before", "after") for a in "xyz"]
PLACES = [f"{a}_{w}_mm" for w in ("before", "after") for a in "XYZ"]


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["GlobalId"]: r for r in csv.DictReader(fh)}


def list_problems(rows, old, new, leave=(), fresh=()):
    """What is wrong in changes.csv, measured again."""
    out = []
    for g in fresh:
        m, r = new[g], rows.get(g)
        if r is None:
            out.append(f"{m['name']} is new, but isn't in the list of changes")
            continue
        for name, value in zip((*PLACES[3:], *SIZES[3:]), np.r_[m["v"].min(0), np.ptp(m["v"], axis=0)]):
            if abs(float(r[name]) - value) > 1.0:
                out.append(f"{m['name']}: {name} says {r[name]}, measured {value:.0f}")
        if (r["Name"] or g, r["Class"], r["Change"]) != (m["name"], m["class"], "new") or any(r[n] for n in (*PLACES[:3], *SIZES[:3])):
            out.append(f"{m['name']} ({m['class']}) is new, but is listed as {r['Name']} ({r['Class']}), {r['Change']}")
    for g, m in old.items():
        if m["kind"] == "opening" or g in leave or g not in new:
            continue
        a, b = m["v"], new[g]["v"]
        if _same(a, b):
            if g in rows:
                out.append(f"{m['name']} is in the list of changes, but didn't change")
            continue
        if g not in rows:
            out.append(f"{m['name']} changed, but isn't in the list of changes")
            continue
        r = rows[g]
        for names, values in ((PLACES, np.r_[a.min(0), b.min(0)]), (SIZES, np.r_[np.ptp(a, axis=0), np.ptp(b, axis=0)])):
            for name, value in zip(names, values):
                if abs(float(r[name]) - value) > 1.0:
                    out.append(f"{m['name']}: {name} says {r[name]}, measured {value:.0f}")
        if (r["Name"] or g, r["Class"]) != (m["name"], m["class"]):
            out.append(f"{m['name']} ({m['class']}) is listed as {r['Name']} ({r['Class']})")
        for w, x in (("before", m), ("after", new[g])):
            if r[f"Area_{w}_m2"]:
                tri = x["v"][x["t"]][:, :, :2]
                area = shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01).area / 1e6
                if abs(float(r[f"Area_{w}_m2"]) - area) > 0.011:
                    out.append(f"{m['name']}: Area_{w}_m2 says {r[f'Area_{w}_m2']}, measured {area:.2f}")
    return out + [f"{r['Name']} is in the list of changes, but was never in the model" for g, r in rows.items() if g not in old and g not in fresh]
