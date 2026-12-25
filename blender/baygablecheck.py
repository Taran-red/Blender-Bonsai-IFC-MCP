"""Measures the gable over a bay against the old model: the main roof's own plane, carried on as a gable over the bay at the same
pitch, eaves height, thickness and overhang. One layer of roof everywhere, valleys where the two meet, and the gable closed by a wall.
Shares nothing with baygable.py.
"""
import numpy as np
import shapely

from elementcheck import vertical_hits
from movecheck import NEAR, _along, _area


def _plan(q, t):
    tri = q[t][:, :, :2]
    return shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01)


def _roof(model, by):
    """Every sloping slab's plan."""
    return [_plan(_along(m["v"], by), m["t"]) for m in model.values() if m["tilted"] and m["kind"] == "IfcSlab"]


def _over(model, by, spot):
    """The sloping slab over a place on plan: (GlobalId, corners along and across the wall, triangles)."""
    for g, m in model.items():
        if m["tilted"] and m["kind"] == "IfcSlab":
            q = _along(m["v"], by)
            if len(vertical_hits(q, m["t"], *spot)) >= 2:
                return g, q, m["t"]
    return None


def main_slab(old, by, bay):
    """GlobalId of the old roof's slab over the bay's wall, or None."""
    a, _, b, outer = bay[0].bounds
    found = _over(old, by, ((a + b) / 2 + 0.3, outer - float(np.hypot(*by)) - 1.3))
    return found and found[0]


def wrong(old, new, step, bay, thick_wall):
    """step: {"by", "roof": {"slabs": [GlobalId], "gable": GlobalId}}. bay: the moved part's outline and heights (shape, from z, to z).
    (what it found, problems)"""
    by, ask = step["by"], step["roof"]
    a, _, b, outer = bay[0].bounds
    top, was, mid = bay[2], outer - float(np.hypot(*by)), (a + b) / 2
    found = _over(old, by, (mid + 0.3, was - 1.3))
    if found is None:
        return [], ["there was no pitched roof over the bay for a gable to run into"]
    main, q, t = found
    under = lambda u, n: float(vertical_hits(q, t, u, n)[0])  # noqa: E731
    slope = (under(mid + 0.3, was - 101.3) - under(mid + 0.3, was - 1.3)) / 100
    z0, sheet = under(mid + 0.3, was - 1.3) - 1.3 * slope, vertical_hits(q, t, mid + 0.3, was - 1.3)
    deep, rim = float(sheet[-1] - sheet[0]), _plan(q, t)
    over = rim.intersection(shapely.LineString([(mid, was), (mid, was + 1e5)])).bounds[3] - was
    name = f"the gable over the bay in {new[step['walls'][0]]['name'] if step['walls'][0] in new else 'the wall'}"
    want = lambda u, n: max(z0 - (n - was) * slope, z0 + min(u - a, b - u) * slope)  # noqa: E731
    slabs = [new[g] for g in (main, *ask["slabs"]) if g in new]
    if len(slabs) != 3:
        return [], [f"{name}: {len(slabs) - 1} new slabs with the main one, not 2"]
    out, planes = [], [(m["name"], _along(m["v"], by), m["t"]) for m in slabs]
    bay_plan = shapely.box(a - over, was, b + over, outer + over)
    before, plans = _roof(old, by), _roof(new, by)
    whole, goal = shapely.union_all(plans, grid_size=0.01), shapely.union_all([*before, bay_plan], grid_size=0.01)
    apart = shapely.hausdorff_distance(whole.boundary, goal.boundary, densify=0.05)
    if apart > 2 * NEAR:
        out.append(f"{name}: the roof's outline is {apart:.0f} mm from where the pitch, eaves and overhang of the old roof put it")
    double = (sum(p.area for p in plans) - whole.area) - (sum(p.area for p in before) - shapely.union_all(before, grid_size=0.01).area)
    if double > 1e-5 * whole.area:
        out.append(f"{name}: the roof's slabs lie over each other ({double / 1e6:.3f} m2)")
    for label, p, tri in planes:
        worst = max((abs(z - want(u, n)) if abs(z - want(u, n)) < abs(z - want(u, n) - deep) else abs(z - want(u, n) - deep)) for u, n, z in np.unique(np.round(p, 2), axis=0))
        if worst > NEAR:
            out.append(f"{label}: a corner is {worst:.0f} mm from where the old roof's pitch and eaves put it")
    every = [(_along(m["v"], by), m["t"]) for m in new.values() if m["tilted"] and m["kind"] == "IfcSlab"]
    beside = [(_along(m["v"], by), m["t"]) for g, m in old.items() if m["tilted"] and m["kind"] == "IfcSlab" and g != main]
    bare, off, thick, spots, near = 0, 0.0, 0.0, 0, rim.union(bay_plan).buffer(-5)
    for u in np.linspace(a - over, b + over, 15)[:-1] + (b - a + 2 * over) / 29:
        for n in np.linspace(was - (b - a) / 2 - 200, outer + over, 15)[:-1] + 7.7:
            if not near.contains(shapely.Point(u, n)):
                continue
            spots += 1
            z = np.sort(np.concatenate([vertical_hits(p, tri, u, n) for p, tri in every]))
            if len(z) != 2:
                bare += 1
                continue
            other = [h[0] for p, tri in beside if len(h := vertical_hits(p, tri, u, n))]  # a neighbouring slab, which stays as it was
            off, thick = max(off, abs(float(z[0]) - (min(other) if other else want(u, n)))), max(thick, abs(float(z[1] - z[0]) - deep))
    if bare:
        out.append(f"{name}: {bare} of {spots} places aren't under one layer of roof")
    if off > NEAR or thick > NEAR:
        out.append(f"{name}: its underside is up to {off:.0f} mm, its thickness {thick:.0f} mm from the main roof's")
    out += _closed(name, new.get(ask["gable"]), by, (a, b), outer, top, want, thick_wall)
    pitch = np.degrees(np.arctan(slope))
    return [f"{name}: {b - a:.0f} mm wide, {pitch:.0f} degrees like the main roof, ridge {z0 + (b - a) / 2 * slope - top:.0f} mm over the wall, {over:.0f} mm overhang"], out


def _closed(name, wall, by, ends, outer, top, want, t):
    if wall is None:
        return [f"{name}: there is no wall in it"]
    (a, b), q = ends, _along(wall["v"], by)
    lo, hi = q.min(0), q.max(0)
    gap = max(abs(lo[1] - (outer - t)), abs(hi[1] - outer), abs(lo[2] - top), abs(hi[2] - want((a + b) / 2, outer)))
    for u in np.linspace(a, b, 24)[1:-1] + 0.3:
        high, z = want(u, outer) - top, vertical_hits(q, wall["t"], u, outer - 0.37 * t)
        if high < 5 and not len(z):
            continue
        gap = max(gap, abs(z[0] - top), abs(z[-1] - top - high)) if len(z) else max(gap, high)
    return [f"{name}: the wall in it doesn't close it ({gap:.0f} mm off)"] if gap > NEAR else []
