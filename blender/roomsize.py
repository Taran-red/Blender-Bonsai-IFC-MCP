"""How far a wall has to move, and which way, until a room is as wide as asked: measured from the room's own faces, or
between two walls where the model has no room objects. sizecheck.py measures the finished model its own way.
"""
import numpy as np

import moves


def _name(el):
    return f"'{el.Name or el.GlobalId}'"


def _across(wall):
    """The level direction that the wall's long faces look in."""
    v, tri = moves.meshes([wall])[wall.id()]
    c = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
    size = np.linalg.norm(c, axis=1)
    c, size = c[size > 1e-6], size[size > 1e-6]
    upright = np.abs(c[:, 2]) < 1e-4 * size
    if not upright.any():
        raise ValueError(f"{_name(wall)} has no upright faces to measure from")
    n = (c[upright] / size[upright, None])[np.argmax(size[upright])]
    n = np.where(np.abs(n) < 1e-9, 0.0, n)
    return n / np.linalg.norm(n)


def _to_room(ifc, wall, room):
    """[(clear width, 1 when the wall is on the room's far side along n, else -1)] of every stretch of the room along the wall."""
    n = _across(wall)
    f = moves.Frame(n[:2])
    lo, hi = f.span(moves.meshes([wall])[wall.id()][0])
    try:
        solids = moves.solids(ifc, room)
    except TypeError as exc:
        raise ValueError(f"the shape of {_name(room)} ({exc}) can't be measured: give the wall across the room instead (`wall`)") from None
    out = []
    for s in solids:
        z = s.heights()
        if min(z[1], hi[2]) - max(z[0], lo[2]) <= 50:
            continue
        sides = [(*sorted((a @ f.u, b @ f.u)), (a + b) @ f.n / 2, 1 if m @ f.n > 0 else -1) for a, b, m in s.sides() if abs(m @ f.n) > 0.99999]
        cuts = np.unique(np.round([x for a, b, m in s.sides() for x in (a @ f.u, b @ f.u)], 3))
        for u0, u1, at, way in sides:
            if not (lo[1] - moves.TOL <= at <= hi[1] + moves.TOL):
                continue
            ends = [x for x in cuts if u0 <= x <= u1]
            for a, b in zip(ends, ends[1:]):
                mid = (a + b) / 2
                if b - a < moves.TOL or not lo[0] < mid < hi[0]:
                    continue
                facing = [(at - y) * way for v0, v1, y, w in sides if w == -way and v0 < mid < v1 and (at - y) * way > 0]
                if facing:
                    out.append((min(facing), way))
    return out, f


def _to_wall(wall, other):
    n = _across(wall)
    f = moves.Frame(n[:2])
    m = moves.meshes([wall, other])
    a, b = f.span(m[wall.id()][0]), f.span(m[other.id()][0])
    if abs(_across(other) @ n) < 0.99999 or min(a[1][0], b[1][0]) - max(a[0][0], b[0][0]) < moves.TOL or min(a[1][2], b[1][2]) - max(a[0][2], b[0][2]) <= 50:
        return [], f
    return [(gap, way) for gap, way in ((a[0][1] - b[1][1], 1), (b[0][1] - a[1][1], -1)) if gap > -moves.TOL], f


def distance(ifc, walls, clear, room=None, wall=None):
    """(dx, dy) in mm that the walls have to move."""
    if clear < 100:
        raise ValueError(f"size: clear_mm is {clear:.0f}; it is the clear width in mm that the room should have")
    for w in walls:
        if not w.is_a("IfcWall") or not w.Representation:
            raise ValueError(f"{_name(w)} is not a wall with a shape")
    if room is not None:
        if not room.is_a("IfcSpace"):
            raise ValueError(f"size: {_name(room)} is not a room (IfcSpace); in a model without rooms give the wall across it (`wall`)")
        if not room.Representation:
            raise ValueError(f"size: {_name(room)} has no shape to measure: give the wall across it (`wall`)")
    elif not wall.is_a("IfcWall") or not wall.Representation:
        raise ValueError(f"size: {_name(wall)} is not a wall with a shape; for a room use `room`")
    elif any(w == wall for w in walls):
        raise ValueError(f"size: {_name(wall)} can't be measured from itself: give the wall across the room")
    found = []
    for w in walls:
        got, f = _to_room(ifc, w, room) if room is not None else _to_wall(w, wall)
        found += [(gap, way, f, w) for gap, way in got]
    if not found:
        raise ValueError(f"size: {_name(room)} doesn't lie against {_name(walls[0])}" if room is not None else
                         f"size: {_name(walls[0])} and {_name(wall)} don't face each other")
    widths = sorted({round(x[0]) for x in found})
    if widths[-1] - widths[0] > 1 or len({x[1] for x in found if x[3] == found[0][3]}) > 1:
        raise ValueError(f"size: {_name(room)} is {' and '.join(map(str, widths))} mm wide at {_name(found[0][3])}, so one size doesn't say enough: "
                         "give the wall across the room to measure from (`wall`)")
    gap, way, f, w = found[0]
    if abs(clear - gap) < 1:
        raise ValueError(f"size: it is already {gap:.0f} mm, so nothing would move")
    return [float(x) for x in f.n[:2] * way * (clear - gap)]
