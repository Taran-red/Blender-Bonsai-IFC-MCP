"""remove_wall: takes inside walls out of a finished building, with their doors, openings and finishes, and makes one room of
the rooms beside them. What can't be done is refused by name. takeoutcheck.py checks the result and shares nothing with this file.
"""
import numpy as np
import shapely

import ifcopenshell.api as api

from moves import SAME, TOL, Move, solids

GAP = 150.0  # mm: a room object that stops this far from the wall still lies beside it


def _plan(v, tri):
    p = v[tri][:, :, :2]
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    return shapely.union_all(shapely.polygons(p[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 2]), grid_size=0.01)


def _storey(e):
    from moves import _storey as find
    for v in getattr(e, "VoidsElements", ()):
        e = v.RelatingBuildingElement
    at = find(e)
    return at.Name or "" if at is not None else ""


def _wall(ifc, w):
    """A Move across the wall: it brings the wall's own directions and the building seen along them."""
    if not w.is_a("IfcWall") or not w.Representation:
        raise ValueError(f"'{w.Name or w.GlobalId}' is not a wall with a shape")
    from moves import meshes
    ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(_plan(*meshes([w])[w.id()])).exterior)
    short = min((ring[k + 1] - ring[k] for k in (0, 1)), key=np.linalg.norm)
    try:
        return Move(ifc, [w], short / np.linalg.norm(short) * 100, "this")
    except ValueError:
        raise ValueError(f"'{w.Name or w.GlobalId}' isn't a straight upright wall, so it can't be told what lies on each side of it") from None


def _belongings(w):
    """What goes with the wall, innermost first: parts of its doors, doors and windows, finishes on it, its own parts."""
    out = [r.RelatedBuildingElement for v in w.HasOpenings for r in v.RelatedOpeningElement.HasFillings]
    out += [c for r in getattr(w, "HasCoverings", ()) for c in r.RelatedCoverings]
    todo, every = [*out, *(x for r in w.IsDecomposedBy for x in r.RelatedObjects)], []
    while todo:
        e = todo.pop(0)
        every.append(e)
        todo += [x for rel in (*getattr(e, "IsDecomposedBy", ()), *getattr(e, "IsNestedBy", ())) for x in rel.RelatedObjects if x.is_a("IfcProduct")]
    return every[::-1]


class Beside:
    """The rooms beside one wall, and the ground between them."""

    def __init__(self, m, going):
        w, = m.walls
        self.wall, f = w, m.f
        lo, hi = m.box[w.id()]
        self.rooms, ground, sides, ends = {}, [], set(), []
        for e in m.els:
            if not e.is_a("IfcSpace") or m._overlap(m.box[e.id()], (lo, hi), 2) < 0.5 * min(hi[2] - lo[2], np.ptp(np.array(m.box[e.id()])[:, 2])):
                continue
            b = m.box[e.id()]
            if any(b[0][k] > hi[k] + GAP or b[1][k] < lo[k] - GAP for k in (0, 1)):
                continue
            try:
                body, = solids(m.ifc, e)
            except (TypeError, ValueError):
                raise ValueError(f"the room {m.name(e)} beside the wall has a shape that can't be joined to another room by this step") from None
            for a, c, normal in body.sides():
                for k, way in ((1, f.n), (0, f.u)):  # along the wall, or across its end
                    if abs(normal @ way) < 0.99999:
                        continue
                    up_ = normal @ way > 0  # it looks up at the wall's low face, or down at the high one
                    at, face, o = a @ way, (lo if up_ else hi)[k], f.u if k else f.n
                    x0, x1 = max(min(a @ o, c @ o), lo[1 - k]), min(max(a @ o, c @ o), hi[1 - k])
                    if not -TOL <= (face - at) * (1 if up_ else -1) <= GAP or x1 - x0 < (50 if k else 1):
                        continue
                    self.rooms[e.id()] = e, body
                    ground.append(self._box(f, k, x0, x1, at, face))
                    if k:
                        sides.add(up_)
                        ends += [x0, x1]
        self.both = len(sides) == 2
        if self.both:
            foot = self._box(f, 1, min(ends), max(ends), lo[1], hi[1])
            others = [_plan(*m.mesh[e.id()]) for e in m.els if e.is_a("IfcWall") and e.id() not in going and m._overlap(m.box[e.id()], (lo, hi), 2) > 50]
            ground.append(foot.difference(shapely.union_all(others), grid_size=0.01) if others else foot)
        self.ground = ground

    @staticmethod
    def _box(f, k, x0, x1, a, b):
        u, n = (f.u, f.n) if k else (f.n, f.u)
        return shapely.Polygon([(x * u + y * n)[:2] for x, y in ((x0, a), (x1, a), (x1, b), (x0, b))])


def _join(m, beside, keep, name):
    """One room out of those beside the walls. Returns what became of them, and the rooms that go."""
    group, made, gone = [], [], []
    for b in beside:  # rooms that share a wall belong together
        mine = [g for g in group if g[0].keys() & b.rooms.keys()]
        rooms, ground = dict(b.rooms), list(b.ground)
        for g in mine:
            rooms.update(g[0])
            ground += g[1]
            group.remove(g)
        group.append((rooms, ground))
    if keep is not None and not any(keep.id() in rooms for rooms, _ in group):
        raise ValueError(f"keep: {m.name(keep)} isn't beside the wall")
    if name and len(group) != 1:
        raise ValueError("name: these walls don't make exactly one room; give the names in a job of their own")
    for rooms, ground in group:
        plans = {i: shapely.Polygon(body.corners()[:, :2]) for i, (_, body) in rooms.items()}
        heights = {i: body.heights() for i, (_, body) in rooms.items()}
        for k, what in ((0, "floors"), (1, "ceilings")):
            low, high = (pick(heights, key=lambda i: heights[i][k]) for pick in (min, max))
            if heights[high][k] - heights[low][k] > SAME:
                raise ValueError(f"the {what} of {m.name(rooms[low][0])} and {m.name(rooms[high][0])} are at different heights "
                                 f"({heights[low][k]:.0f} and {heights[high][k]:.0f} mm), and one room object can't show that")
        stays = keep.id() if keep is not None and keep.id() in rooms else max(plans, key=lambda i: (round(plans[i].area / 1e4), -i))
        el, body = rooms[stays]
        one = shapely.union_all([*plans.values(), *ground], grid_size=0.01)
        if one.geom_type != "Polygon" or one.interiors:
            raise ValueError(f"without the wall, {m.name(el)} would run round something in its middle, which this step can't draw")
        names = [x.LongName or x.Name or x.GlobalId for x, _ in (rooms[stays], *(r for i, r in rooms.items() if i != stays))]
        body.points = _local(body, one)
        body.shift, body.meets = [np.zeros(3) for _ in body.points], [None] * len(body.points)
        body.write()
        for i, (old, _) in rooms.items():
            if i != stays:
                _hand_over(m.ifc, old, el)
                gone.append(old)
        if name:
            setattr(el, "LongName" if el.LongName else "Name", name)
        made.append({"guid": el.GlobalId, "from": names})
    return made, gone


def _local(body, plan):
    """The outline's corners in the solid's own plane, anticlockwise there; the room's old corners exactly as they were."""
    old = body.corners()
    pts = [np.array([x, y, old[0][2]]) for x, y in shapely.get_coordinates(plan.simplify(0.01).exterior)[:-1]]
    pts = [next((q for q in old if np.linalg.norm(p - q) < 0.02), p) for p in pts]
    flat = [((p - body.m[:3, 3]) @ body.m[:3, :3])[:2] for p in pts]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(flat, flat[1:] + flat[:1]))
    return flat if area > 0 else flat[::-1]


def _hand_over(ifc, old, new):
    """What was in the old room is in the new one: furniture, things only referred to, parts, floor and ceiling finishes."""
    inside = [e for r in old.ContainsElements for e in r.RelatedElements]
    if inside:
        api.spatial.assign_container(ifc, products=inside, relating_structure=new)
    for e in [e for r in old.ReferencesElements for e in r.RelatedElements]:
        api.spatial.dereference_structure(ifc, products=[e], relating_structure=old)
        api.spatial.reference_structure(ifc, products=[e], relating_structure=new)
    parts = [e for r in old.IsDecomposedBy for e in r.RelatedObjects]
    if parts:
        api.aggregate.assign_object(ifc, products=parts, relating_object=new)
    for r in old.HasCoverings:
        setattr(r, "RelatingSpace" if hasattr(r, "RelatingSpace") else "RelatedSpace", new)


def remove_wall(ifc, res, f):
    """The job's step. Returns {"gone": [{guid, name, class}], "rooms": [{guid, from}]}."""
    walls = list({w.id(): w for w in (res.element(w) for w in f["walls"])}.values())
    keep = res.element(f["keep"]) if "keep" in f else None
    if keep is not None and not keep.is_a("IfcSpace"):
        raise ValueError(f"keep: '{keep.Name or keep.GlobalId}' is not a room (IfcSpace)")
    seen = [_wall(ifc, w) for w in walls]
    for m, w in zip(seen, walls):
        if m.out[w.id()]:
            raise ValueError(f"{m.name(w)} is an outside wall: without it the building would be open. Use `opening` for a wide opening in it, or move_wall to move it")
    beside = [b for b in (Beside(m, {w.id() for w in walls}) for m in seen) if b.both]
    made, rooms = _join(seen[0], beside, keep, f.get("name")) if beside else ([], [])
    if not made and (keep is not None or f.get("name")):
        raise ValueError("keep and name are for the room that is made, but there aren't room objects (IfcSpace) on both sides of the wall")
    gone, going = [], []
    for w in walls:
        going += [*_belongings(w), w]
        gone += [{"guid": x.GlobalId, "name": x.Name or x.GlobalId, "class": x.is_a(), "storey": _storey(x)} for x in
                 (w, *reversed(_belongings(w)), *(r.RelatedOpeningElement for r in w.HasOpenings))]
    going += rooms
    gone += [{"guid": x.GlobalId, "name": x.Name or x.GlobalId, "class": x.is_a(), "storey": _storey(x)} for x in rooms]
    for w in walls:
        for r in list(getattr(w, "HasCoverings", ())):
            ifc.remove(r)
    for x in dict.fromkeys(going):
        api.root.remove_product(ifc, product=x)
    return {"gone": gone, "rooms": made}
