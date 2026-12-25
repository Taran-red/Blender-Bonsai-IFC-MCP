"""Is the wall gone with all that belonged to it, are the rooms beside it one room, and is everything else as it was? Looks at
the old model from the middle of the wall: which rooms could be seen on each side is what has to be joined. Measured meshes
only; shares nothing with takeout.py.
"""
import numpy as np
import shapely

import ifcopenshell.util.element as ue

import movecheck as mc

NEAR = 1.0  # mm
SHORT = 160.0  # mm: room objects may stop this far from the wall


def read(ifc):
    """Shapes, where everything is kept in the model's structure, what belongs to each wall, and which walls say they carry."""
    kept, own, carries = {}, {}, set()
    for e in ifc.by_type("IfcElement"):
        at = ue.get_container(e, should_get_direct=True)
        kept[e.GlobalId] = (e.Name or e.GlobalId, at.GlobalId if at is not None else None)
    for w in ifc.by_type("IfcWall"):
        mine, todo = set(), [r.RelatedOpeningElement for r in w.HasOpenings] + [c for r in getattr(w, "HasCoverings", ()) for c in r.RelatedCoverings]
        todo += ue.get_parts(w)
        while todo:
            x = todo.pop()
            mine.add(x.GlobalId)
            todo += [r.RelatedBuildingElement for r in getattr(x, "HasFillings", ())] + [y for y in ue.get_components(x)] + list(ue.get_parts(x))
        own[w.GlobalId] = mine
        if (ue.get_pset(w, "Pset_WallCommon") or {}).get("LoadBearing") is True:
            carries.add(w.GlobalId)
    long = {s.GlobalId: s.LongName for s in ifc.by_type("IfcSpace")}
    return {"shapes": mc.measure(ifc), "in": kept, "own": own, "carries": carries, "long": long}


def _plan(m):
    tri = m["v"][m["t"]][:, :, :2]
    return shapely.union_all(shapely.polygons(tri[mc._area(tri) > 1]), grid_size=0.01)


def _way(m):
    """Across the wall."""
    ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(_plan(m)).exterior)
    return min((ring[k + 1] - ring[k] for k in (0, 1)), key=np.linalg.norm)


def _heights(m):
    return float(m["v"][:, 2].min()), float(m["v"][:, 2].max())


def _share(a, b):
    """How much of the lower one's height two shapes have in common."""
    (p, q), (r, s) = _heights(a), _heights(b)
    return (min(q, s) - max(p, r)) / max(min(q - p, s - r), 1e-6)


def _look(m, spots, plans):
    """What is seen from each spot in the wall's middle, on each side: [(low, high)], None for nothing there."""
    by = _way(m)
    n, half = by / np.linalg.norm(by), np.linalg.norm(by) / 2
    out = []
    for p in spots:
        pair = []
        for side in (-1, 1):
            hit = [(ray.intersection(plan).distance(shapely.Point(p)), g) for g, plan in plans.items()
                   for ray in [shapely.LineString([p, p + side * (half + SHORT) * n])] if ray.intersection(plan).length > 0.5]
            pair.append(min(hit)[1] if hit else None)
        out.append(tuple(pair))
    return out


def _spots(m):
    by = _way(m)
    u = np.array([-by[1], by[0]]) / np.linalg.norm(by)
    along = m["v"][:, :2] @ u
    mid = m["v"][:, :2].min(0) / 2 + m["v"][:, :2].max(0) / 2
    x = np.arange(along.min() + 20, along.max() - 19, 40.0)
    return mid + (x - mid @ u)[:, None] * u


def _rooms(old, walls):
    """[(the rooms that become one, the spots between them)]."""
    groups = []
    for w in walls:
        m = old[w]
        plans = {g: _plan(r) for g, r in old.items() if r["kind"] == "IfcSpace" and _share(m, r) > 0.5}
        spots = _spots(m)
        seen = _look(m, spots, plans)
        if not any(a for a, _ in seen) or not any(b for _, b in seen):
            continue
        rooms, between = {g for pair in seen for g in pair if g}, [p for p, (a, b) in zip(spots, seen) if a and b]
        for g in [g for g in groups if g[0] & rooms]:
            rooms, between = rooms | g[0], between + g[1]
            groups.remove(g)
        groups.append((rooms, between))
    return groups


def _joined(old, new, rooms, between, walls):
    """(the room that is left, what is wrong with it, how it reads)."""
    left = sorted(g for g in rooms if g in new)
    names = lambda gs: " and ".join(sorted(old[g]["name"] for g in gs))  # noqa: E731
    if len(left) != 1:
        return None, [f"{names(rooms)} are still {'two' if len(left) == 2 else len(left)} rooms, though nothing is between them"
                      if left else f"{names(rooms)} are both gone"], None
    g, = left
    m, bad = new[g], []
    if max(abs(a - b) for a, b in zip(_heights(old[g]), _heights(m))) > NEAR:
        bad.append(f"{m['name']}: its floor or ceiling isn't where it was")
    now, was = _plan(m), shapely.union_all([_plan(old[r]) for r in rooms], grid_size=0.01)
    if now.geom_type != "Polygon":
        bad.append(f"{m['name']} is in {len(now.geoms)} pieces")
    lost = was.difference(now).buffer(-NEAR / 2)
    if not lost.is_empty:
        bad.append(f"{m['name']} leaves out {lost.area / 1e6:.3f} m2 of the rooms it was made from")
    others = [_plan(x) for h, x in new.items() if x["kind"] == "IfcWall" and _share(x, m) > 0.1]
    room_for = shapely.union_all([was, *(_plan(old[w]).buffer(SHORT, join_style="mitre") for w in walls)]).difference(shapely.union_all(others))
    extra = now.difference(room_for).buffer(-NEAR / 2)
    if not extra.is_empty:
        bad.append(f"{m['name']} takes in {extra.area / 1e6:.3f} m2 that wasn't the wall's or one of the rooms'")
    if others and now.intersection(shapely.union_all(others)).buffer(-NEAR / 2).area > was.intersection(shapely.union_all(others)).area + 100:
        bad.append(f"{m['name']} runs into a wall")
    dry = sum(not now.buffer(NEAR).contains(shapely.Point(p)) for p in between)
    if dry:
        bad.append(f"{m['name']} has a gap where the wall stood ({dry} of {len(between)} spots)")
    size = np.ptp(m["v"], axis=0)
    parts = [f"{old[r]['name']} ({_plan(old[r]).area / 1e6:.2f} m2)" for r in (g, *sorted(rooms - {g}, key=lambda r: old[r]["name"]))]
    return g, bad, f"{m['name']}: {size[0]:.0f} x {size[1]:.0f} mm, {now.area / 1e6:.2f} m2, from {' and '.join(parts)}"


def _warnings(model, new, walls):
    old, out = model["shapes"], []
    for w in walls:
        m, by = old[w], _way(old[w])
        name, b = m["name"], mc._along(m["v"], by)
        lo, hi, foot = b.min(0), b.max(0), _plan(m)
        if w in model["carries"]:
            out.append(f"{name} was marked load-bearing in the model: something else has to carry what it carried")
        for g, x in old.items():
            if g in walls or g not in new or x["kind"] in ("IfcSpace", "opening") or x["host"]:
                continue
            c = mc._along(x["v"], by)
            p, q = c.min(0), c.max(0)
            over = _plan(x).intersection(foot).area if hi[2] - 25 < p[2] < hi[2] + mc.BETWEEN else 0
            if over > 0.1 * min(foot.area, _plan(x).area):
                if x["kind"] not in ("IfcSlab", "IfcRoof", "IfcCovering"):
                    out.append(f"{x['name']} stood over {name}: something else has to carry it")
                elif x["kind"] != "IfcCovering" and p[2] < hi[2] + 5 and not x["tilted"]:
                    out.append(f"{x['name']} lay on {name}")
            if x["kind"] in ("IfcSlab", "IfcRoof", "IfcCovering") or min(q[2], hi[2]) - max(p[2], lo[2]) < 1 or min(q[0], hi[0]) - max(p[0], lo[0]) < 1:
                continue
            against = min(abs(q[1] - lo[1]), abs(p[1] - hi[1])) < 25
            if x["kind"] == "IfcWall":
                if against and q[1] - p[1] > q[0] - p[0]:
                    out.append(f"{x['name']} ended at {name}; that end is free now")
            elif against or min(q[1], hi[1]) - max(p[1], lo[1]) > 1:
                out.append(f"{x['name']} stood against {name} or ran through it; it stays where it was")
        spots, n = _spots(m), by / np.linalg.norm(by) * (np.linalg.norm(by) / 2 + 200)
        for kind, what in (("IfcSlab", "floor"), ("IfcCovering", "floor finish")):
            flat = [_plan(x) for g, x in new.items() if x["kind"] == kind and not x["tilted"] and lo[2] - mc.BETWEEN < _heights(x)[1] < lo[2] + 100]
            if flat:
                one = shapely.union_all(flat)
                here, low, high = (shapely.contains_xy(one, *(spots + k * n).T) for k in (0, -1, 1))
                if (~here & low & high).mean() > 0.2:
                    out.append(f"there is no {what} where {name} stood")
    return out


def compare(model, after, walls, rows, free=()):
    """{"problems", "warnings", "rooms", "gone", "kept"}. free: what later steps of the job changed or made."""
    old, new, bad, said, stay = model["shapes"], after["shapes"], [], [], {}
    known = {**{g: n for g, (n, _) in model["in"].items()}, **{g: m["name"] for g, m in old.items()}}
    gone = set(walls).union(*(model["own"][w] for w in walls))
    for w in walls:
        sides = mc._floors(old, w, _way(old[w]))
        if sides is not None and min(sides) < 0.5:
            bad.append(f"{old[w]['name']} is an outside wall: there is no floor on one side of it")
    for rooms, between in _rooms(old, walls):
        g, wrong, how = _joined(old, new, rooms, between, walls)
        bad += wrong
        if g:
            stay[g] = rooms
            gone |= rooms - {g}
            said.append(how)
    everything = {*new, *after["in"]}
    bad += [f"{known.get(g, g)} went with the wall, but is still there" for g in sorted(gone & everything - set(free))]
    bad += [f"{known[g]} is gone, though it didn't belong to the wall" for g in sorted(known.keys() - everything - gone - set(free))]
    bad += [f"{new[g]['name']} is new" for g in sorted(new.keys() - old.keys() - set(free))]
    for g in sorted(old.keys() & new.keys() - stay.keys() - gone - set(free)):
        if not mc._same(old[g]["v"], new[g]["v"]):
            bad.append(f"{old[g]['name']} changed, but only the rooms beside the wall may")
    into = {r: g for g, rooms in stay.items() for r in rooms}
    for g, (name, at) in model["in"].items():
        if at and g in after["in"] and g not in free and after["in"][g][1] != into.get(at, at):
            bad.append(f"{name} isn't in the room or storey it belongs to any more")
    for g in sorted(gone & old.keys()):
        if old[g]["kind"] == "opening":
            continue
        r = rows.get(g)
        if r is None or r["Change"] != "removed":
            bad.append(f"{old[g]['name']} was removed, but the list of changes doesn't say so")
        elif any(abs(float(r[c]) - v) > 1 for c, v in zip(("Size_x_before_mm", "Size_y_before_mm", "Size_z_before_mm"), np.ptp(old[g]["v"], axis=0))):
            bad.append(f"{old[g]['name']}: the list of changes gives another size than it had")
    rest = {g: m for g, m in old.items() if g not in gone}
    bad += mc.list_problems({g: r for g, r in rows.items() if g not in gone}, rest, new, free)
    return {"problems": bad, "warnings": _warnings(model, new, walls), "rooms": said, "kept": sorted(stay),
            "gone": [old[g]["name"] for g in sorted(gone & old.keys()) if old[g]["kind"] != "opening"]}
