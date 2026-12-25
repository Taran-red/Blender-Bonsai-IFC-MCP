"""What a building has to look like after part of a wall has moved, worked out from the measured old model alone: the part,
the rest of the wall on each side, the two end walls, and the bay or recess in every room and slab along it. movecheck.py
compares. Shares nothing with wallparts.py or moves.py.
"""
import numpy as np
import shapely

from movecheck import BETWEEN, FAR, FRAME, NEAR, OUT, _along, _area


def seen(m, by):
    """An element from above, in (along the wall, across it)."""
    tri = _along(m["v"], by)[m["t"]][:, :, :2]
    return shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01)


def _edges(shape):
    """Edges that run along the wall: (from, to, across, is the element on the lower side of it?)"""
    for part in getattr(shape, "geoms", [shape]):
        for ring in (part.exterior, *part.interiors):
            c = shapely.get_coordinates(ring)
            for (x0, y0), (x1, y1) in zip(c[:-1], c[1:]):
                if abs(y1 - y0) < 0.5 and abs(x1 - x0) > 1:
                    y, x = (y0 + y1) / 2, (x0 + x1) / 2
                    yield min(x0, x1), max(x0, x1), y, shape.buffer(0.01).contains(shapely.Point(x, y - 0.5))


def _range(model, step, box):
    """The part, along the wall, as the job says it: before it is fitted to the wall's own ends."""
    w, by = step["walls"][0], step["by"]
    lo, hi = box[w]
    if "room" in step["part"]:
        shape = seen(model[step["part"]["room"]], by)
        on = [(a, b, below) for a, b, y, below in _edges(shape) if lo[1] - FAR <= y <= hi[1] + FAR and b > lo[0] and a < hi[0]]
        wide = hi[1] - lo[1] if on[0][2] else 0.0
        a, b = min(e[0] for e in on) - wide, max(e[1] for e in on) + wide
        return (lo[0] if a < lo[0] + hi[1] - lo[1] + FAR else a), (hi[0] if b > hi[0] - (hi[1] - lo[1]) - FAR else b)
    n = np.array(step["by"], float) / np.hypot(*by)
    u = np.array([-n[1], n[0]])
    k = int(abs(u[1]) > abs(u[0]))
    mid = (lo[1] + hi[1]) / 2
    return tuple(sorted((step["part"][e] - mid * n[k]) / u[k] for e in ("from", "to")))


def expect(model, step, goes, sides):
    """{"moved": {GlobalId: corners}, "shapes": {GlobalId: (outline, from z, to z)}, "walls": [(wall it comes from, "rest" or
    "end", (low corner, high corner))], "in": {GlobalId of an opening: the number of its new wall}}"""
    by, far = step["by"], float(np.hypot(*step["by"]))
    d = np.array([*by, 0.0], float)
    q = {g: _along(m["v"], by) for g, m in model.items()}
    box = {g: (p.min(0), p.max(0)) for g, p in q.items()}
    a, b = _range(model, step, box)
    out = {"moved": {}, "shapes": {}, "walls": [], "in": {}}
    bays = []
    for w in goes:
        lo, hi = box[w]
        t = hi[1] - lo[1]
        slack = FAR if w in step["walls"] else t + FAR
        on = lambda end: any(m["kind"] == "IfcWall" and g != w and min(box[g][1][1], hi[1]) - max(box[g][0][1], lo[1]) > 0.9 * np.ptp(q[g][:, 1])  # noqa: E731
                             and min(box[g][1][2], hi[2]) - max(box[g][0][2], lo[2]) > 50 and np.ptp(q[g][:, 0]) > np.ptp(q[g][:, 1])
                             and (abs(box[g][0][0] - end) < FAR or abs(box[g][1][0] - end) < FAR) for g, m in model.items())
        a0, b1 = (lo[0] if a - lo[0] <= slack else a), (hi[0] if hi[0] - b <= slack else b)
        left, right = a0 > lo[0] or on(lo[0]), b1 < hi[0] or on(hi[0])
        bays.append((w, lo, hi, a0, b1, left, right))
        out["shapes"][w] = shapely.box(a0, lo[1] + far, b1, hi[1] + far), lo[2], hi[2]
        rest = {}
        for side, x0, x1 in ((left, lo[0], a0), (right, b1, hi[0])):
            if side and x1 - x0 > FAR:
                rest[x0] = len(out["walls"])
                out["walls"].append((w, "rest", (np.array([x0, lo[1], lo[2]]), np.array([x1, hi[1], hi[2]]))))
        for side, x0 in ((left, a0), (right, b1 - t)):
            if side:
                out["walls"].append((w, "end", (np.array([x0, lo[1], lo[2]]), np.array([x0 + t, lo[1] + far, hi[2]]))))
        for g, m in model.items():
            if m["host"] == w or model.get(m["host"], m)["host"] == w:
                x = (box[g][0][0] + box[g][1][0]) / 2
                if a0 < x < b1:
                    out["moved"][g] = m["v"] + d
                elif m["host"] == w and m["kind"] == "opening":
                    out["in"][g] = rest[lo[0] if x < a0 else b1]
    for g, m in model.items():
        if g in goes or g in out["moved"] or m["host"] or m["tilted"]:
            continue
        if m["kind"] in ("IfcWall", *FRAME):
            for w, lo, hi, a0, b1, left, right in bays:
                x, y = box[g]
                if min(y[2], hi[2]) - max(x[2], lo[2]) <= 50 or y[1] < lo[1] - FAR or x[1] > hi[1] + FAR:
                    continue
                inset = hi[1] - lo[1] if x[1] < lo[1] - FAR else 0.0  # an end wall stands there: what meets it stays
                if x[0] < (a0 + inset if left else lo[0]) - FAR and left or y[0] > (b1 - inset if right else hi[0]) + FAR and right or y[0] < a0 - FAR or x[0] > b1 + FAR:
                    continue
                within = x[1] >= lo[1] - FAR and y[1] <= hi[1] + FAR
                if within and m["kind"] in FRAME:
                    out["moved"][g] = m["v"] + d
                elif not within and m["kind"] in ("IfcWall", "IfcBeam", "IfcMember") and np.ptp(q[g][:, 1]) > np.ptp(q[g][:, 0]):
                    out["moved"][g] = m["v"] + ((q[g][:, 1] >= lo[1] - FAR) & (q[g][:, 1] <= hi[1] + FAR))[:, None] * d
        elif m["kind"] in ("IfcSlab", "IfcRoof", "IfcCovering", "IfcSpace"):
            shape = was = seen(m, by)
            flat = m["kind"] in ("IfcSlab", "IfcRoof")
            for w, lo, hi, a0, b1, left, right in bays:
                level = min(box[g][1][2], hi[2]) - max(box[g][0][2], lo[2])
                if level <= (-BETWEEN if flat or m["kind"] == "IfcCovering" else 50) or flat and not sides[w]:
                    continue
                t = hi[1] - lo[1]
                for x0, x1, y, below in _edges(was):
                    if x1 < lo[0] - FAR or x0 > hi[0] + FAR:
                        continue
                    if flat:  # only its edge under or over the outer face, which may stand out
                        out_by = (y - hi[1]) if sides[w] > 0 else (lo[1] - y)
                        if below != (sides[w] > 0) or not -t - FAR <= out_by <= OUT:
                            continue
                        deep = -out_by
                    elif lo[1] - FAR <= y <= hi[1] + FAR:
                        deep = y - lo[1] if below else hi[1] - y
                    else:
                        continue
                    if below == flat:  # its outline follows the bay's outer face
                        u0, u1 = a0 + deep if left else x0, b1 - deep if right else x1
                    else:  # it follows the inner face of the end walls
                        u0, u1 = a0 + t - deep if left else x0, b1 - t + deep if right else x1
                    u0, u1 = max(u0, x0), min(u1, x1)
                    if u1 - u0 > 1:
                        bay = shapely.box(u0, y - 1 if below else y, u1, y + far)
                        shape = shape.union(bay) if below else shape.difference(shapely.box(u0, y - 1, u1, y + far))
            if shape is not was:
                out["shapes"][g] = shape, box[g][0][2], box[g][1][2]
    return out


def apart(want, m, by):
    """0 when an element has this outline, from this height to that, all the way through; else how wrong it is, mm."""
    shape, z0, z1 = want
    got, v = seen(m, by), m["v"]
    high = max(abs(v[:, 2].min() - z0), abs(v[:, 2].max() - z1))
    if high > NEAR:
        return float(high)
    wrong = shape.symmetric_difference(got)
    if not wrong.buffer(-NEAR / 2).is_empty:
        return float(max(shapely.hausdorff_distance(shape.boundary, got.boundary, densify=0.05), 2 * NEAR))
    tri = v[m["t"]] - v.mean(0)
    solid = abs(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()) / 6
    return 0.0 if abs(solid / (got.area * (z1 - z0)) - 1) < 1e-3 else 999.0  # not solid from bottom to top


def match(want, new, fresh, by):
    """Every wall there should be against the new walls there are. ({new wall: (the wall it comes from, kind)}, {number: new wall}, problems)"""
    known, number, problems = {}, {}, []
    names = lambda g: new[g]["name"]  # noqa: E731
    for i, (w, kind, (lo, hi)) in enumerate(want["walls"]):
        off = {g: apart((shapely.box(*lo[:2], *hi[:2]), lo[2], hi[2]), new[g], by) for g in fresh if g not in known}
        hit = next((g for g, x in off.items() if x == 0), None)
        if hit:
            known[hit], number[i] = (w, kind), hit
        else:
            what = "end wall of the bay in" if kind == "end" else "rest of"
            problems.append(f"the {what} {new[w]['name'] if w in new else w} isn't there or isn't right: {hi[0] - lo[0]:.0f} x {hi[1] - lo[1]:.0f} x {hi[2] - lo[2]:.0f} mm expected")
    problems += [f"{names(g)} is a new wall that doesn't belong there" for g in fresh if g not in known]
    return known, number, problems


def overlapped(a, b):
    """Did two elements, seen from above and in height, take up the same place?"""
    if min(a["v"][:, 2].max(), b["v"][:, 2].max()) - max(a["v"][:, 2].min(), b["v"][:, 2].min()) <= NEAR:
        return False
    return seen(a, (0, 1)).buffer(-NEAR).intersects(seen(b, (0, 1)).buffer(-NEAR))


def newly_into(pair, old, known):
    """Is it new that these two run into each other, when one is a new piece of an old wall? The rest of a wall may do what the
    wall did; an end wall stands where nothing stood, so only floors may run through it, as they did through the wall."""
    if not any(g in known for g in pair):
        return True
    (a, kind_a), (b, kind_b) = (known.get(g, (g, None)) for g in pair)
    if a == b:
        return True
    for kind, other in ((kind_a, b), (kind_b, a)):
        if kind == "end" and old[other]["kind"] not in ("IfcSlab", "IfcRoof", "IfcCovering", "IfcWall"):
            return True
    return not overlapped(old[a], old[b])
