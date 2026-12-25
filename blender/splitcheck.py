"""Does the new wall stand where the job wants it, from wall to wall, are the two rooms what the old one was without the wall,
and is everything else as it was? Measured meshes of the old and the new model only; shares nothing with splitroom.py.
"""
import numpy as np
import shapely

import ifcopenshell.util.element as ue

import movecheck as mc

NEAR = 1.0  # mm
SHORT = 160.0  # mm: room objects may stop this far from the walls
FLAT = ("IfcSlab", "IfcRoof", "IfcCovering")


def read(ifc):
    """Shapes, and in which room or storey everything is kept."""
    kept = {}
    for e in ifc.by_type("IfcElement"):
        at = ue.get_container(e, should_get_direct=True)
        kept[e.GlobalId] = (e.Name or e.GlobalId, at.GlobalId if at is not None else None)
    called = {s.GlobalId: f"{s.LongName} ({s.Name})" for s in ifc.by_type("IfcSpace") if s.LongName and s.Name}
    return {"shapes": mc.measure(ifc), "in": kept, "called": called}


def _plan(m):
    tri = m["v"][m["t"]][:, :, :2]
    return shapely.union_all(shapely.polygons(tri[mc._area(tri) > 1]), grid_size=0.01)


def _heights(m):
    return float(m["v"][:, 2].min()), float(m["v"][:, 2].max())


def _common(a, b):
    (p, q), (r, s) = _heights(a), _heights(b)
    return min(q, s) - max(p, r)


class Wall:
    """The new wall as measured: its four corners on plan, and the directions along (u) and across it (n)."""

    def __init__(self, m):
        self.plan = _plan(m)
        ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(self.plan).exterior)[:4]
        sides = [ring[(k + 1) % 4] - ring[k] for k in range(4)]
        k = 0 if np.linalg.norm(sides[0]) > np.linalg.norm(sides[1]) else 1
        self.length, self.thick = np.linalg.norm(sides[k]), np.linalg.norm(sides[k + 1])
        self.u, self.n = sides[k] / self.length, sides[k + 1] / self.thick
        self.mid, self.straight = ring.mean(0), abs(self.length * self.thick - self.plan.area) < NEAR * self.length

    def at(self, along, across):
        return self.mid + along * self.u + across * self.n

    def clear(self, side, plan, spots=9):
        """How far it is from the wall's face on one side to `plan`, at spots along it; None where nothing is hit."""
        out = []
        for x in np.linspace(-0.5, 0.5, spots + 2)[1:-1] * self.length:
            a = self.at(x, side * self.thick / 2)
            hit = shapely.LineString([a, a + side * 1e6 * self.n]).intersection(plan)
            out.append(None if hit.is_empty else hit.distance(shapely.Point(a)))
        return out


def _stands(old, wall, m, room, start, size):
    """What is wrong with where the wall is."""
    bad, name = [], m["name"]
    if not wall.straight:
        return [f"{name} isn't a plain straight wall"]
    walls = {g: _plan(x) for g, x in old.items() if x["kind"] == "IfcWall" and _common(x, m) > 100}
    every = shapely.union_all(list(walls.values()))
    for end in (-1, 1):
        for side in (-1, 1):
            corner = shapely.Point(wall.at(end * wall.length / 2, side * (wall.thick / 2 - 1)))
            if corner.distance(every) > NEAR:
                bad.append(f"{name} doesn't end at a wall: {corner.distance(every):.0f} mm are open")
                break
    if wall.plan.intersection(every).buffer(-NEAR / 2).area > 1:
        bad.append(f"{name} runs into another wall at its end or along it")
    if not _plan(old[room]).buffer(SHORT).contains(wall.plan):
        bad.append(f"{name} isn't in {old[room]['name']}")
    here = [min((d for d in wall.clear(side, walls[start]) if d is not None), default=None) for side in (-1, 1)] if start in walls else [None, None]
    if here == [None, None]:
        bad.append(f"{name} doesn't run along {old[start]['name']}")
    else:
        side = -1 if here[0] is not None else 1
        width = min(d for d in wall.clear(side, every) if d is not None)
        if width < here[side > 0] - NEAR:
            bad.append(f"another wall stands between {name} and {old[start]['name']}")
        if size is None:
            other = [d for d in wall.clear(-side, every) if d is not None]
            if not other or abs(min(other) - width) > NEAR:
                bad.append(f"the rooms should be as wide as each other, but are {width:.0f} and {min(other, default=0):.0f} mm wide")
        elif abs(width - size) > NEAR:
            bad.append(f"the new room is {width:.0f} mm wide between the walls, not {size:.0f}")
    low, high = _heights(m)
    floor, ceiling = _heights(old[room])
    over = [z for x in old.values() if x["kind"] in ("IfcSlab", "IfcRoof") and not x["tilted"] and _plan(x).intersection(wall.plan).area > 0.05 * wall.plan.area
            for z in [_heights(x)[0]] if z > (floor + ceiling) / 2]
    if high < min([ceiling, *over]) - NEAR:
        bad.append(f"{name} stops {min([ceiling, *over]) - high:.0f} mm under the ceiling")
    if over and high > min(over) + NEAR:
        bad.append(f"{name} is {high - min(over):.0f} mm too high: it runs into the slab over it")
    if low > floor + NEAR:
        bad.append(f"{name} starts {low - floor:.0f} mm above the floor")
    for g, x in old.items():
        if x["kind"] in ("IfcSpace", "IfcWall", *FLAT) or _common(x, m) < NEAR:
            continue
        if _plan(x).intersection(wall.plan).buffer(-0.2).area > 1:
            bad.append(f"{name} {'ends in the middle of' if x['kind'] == 'opening' or x['host'] else 'runs through'} {x['name']}")
    return bad


def _rooms(old, new, wall, w, room, second):
    """What is wrong with the two rooms: together they are the old one without the ground the wall takes."""
    bad, was, a, b = [], _plan(old[room]), new[room], new[second]
    plans = _plan(a), _plan(b)
    for m, p in zip((a, b), plans):
        if p.geom_type != "Polygon":
            bad.append(f"{m['name']} is in {len(p.geoms)} pieces")
        if max(abs(x - y) for x, y in zip(_heights(old[room]), _heights(m))) > NEAR:
            bad.append(f"{m['name']}: its floor or ceiling isn't where the old room had it")
        if p.intersection(wall.plan).buffer(-NEAR / 2).area > 1:
            bad.append(f"{m['name']} runs into {w['name']}")
        extra = p.difference(was).buffer(-NEAR / 2).area
        if extra > 1:
            bad.append(f"{m['name']} takes in {extra / 1e6:.3f} m2 that wasn't in the old room")
    if plans[0].intersection(plans[1]).buffer(-NEAR / 2).area > 1:
        bad.append(f"{a['name']} and {b['name']} lie over each other")
    strip = shapely.Polygon([wall.at(x * (wall.length / 2 + SHORT), y * wall.thick / 2) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    lost = was.difference(shapely.union_all([*plans, strip])).buffer(-NEAR / 2).area
    if lost > 1:
        names = " or ".join(m["name"] for m in (a, b))
        bad.append(f"{lost / 1e6:.3f} m2 of the old room are in neither {names}")
    return bad, dict(zip((room, second), plans))


def compare(model, after, step, rows, free=()):
    """step: {"room", "from", "wall", "new": GlobalIds, "size": mm or None}. free: what later steps of the job changed or made.
    {"problems", "warnings", "rooms"}."""
    old, new, bad, warn, said = model["shapes"], after["shapes"], [], [], []
    room, start, w, second = (step[k] for k in ("room", "from", "wall", "new"))
    missing = [what for g, what in ((w, "the new wall"), (second, "the new room"), (room, old[room]["name"])) if g not in new]
    if missing or w in old or second in old:
        return {"problems": [f"{x} isn't in the model" for x in missing] or ["the new wall or room was there before"], "warnings": [], "rooms": []}
    wall = Wall(new[w])
    bad += _stands(old, wall, new[w], room, start, step["size"])
    wrong, plans = _rooms(old, new, wall, new[w], room, second)
    bad += wrong
    near = {g: p.distance(_plan(old[start])) for g, p in plans.items()}
    if near[second] > near[room]:
        bad.append(f"{new[second]['name']} isn't on the side of {old[start]['name']}")

    # doors and windows, and how wide a room object is against the clear width between the walls
    for g in (second, room):
        m, p, count = new[g], plans[g], {}
        for x in new.values():
            if x["class"] in ("IfcDoor", "IfcDoorStandardCase", "IfcWindow", "IfcWindowStandardCase") and _common(x, m) > 100:
                beside = new[x["host"]] if x["host"] in new else None
                reach = SHORT + (min(np.ptp(mc._along(beside["v"], wall.n), axis=0)[:2]) if beside else 300)
                q = _plan(x)
                if q.buffer(reach).intersection(p).area > 0.4 * reach * max(np.ptp(x["v"], axis=0)[:2]):
                    count["door" if "Door" in x["class"] else "window"] = count.get("door" if "Door" in x["class"] else "window", 0) + 1
        flat = m["v"][:, :2]
        size = np.ptp(flat if max(abs(wall.n)) > 0.9999 else np.c_[flat @ wall.n, flat @ wall.u], axis=0)
        many = lambda what: f"{count[what]} {what}{'s' if count[what] > 1 else ''}" if what in count else f"no {what}"  # noqa: E731
        name = after["called"].get(g, m["name"])
        said.append(f"{name}: {size[0]:.0f} x {size[1]:.0f} mm, {p.area / 1e6:.2f} m2, {many('door')}, {many('window')}")
        if "door" not in count:
            warn.append(f"nothing leads into {name}: it has no door")
    side = 1 if (np.asarray(plans[second].centroid.coords[0]) - wall.mid) @ wall.n > 0 else -1
    clear = min((d for d in wall.clear(side, shapely.union_all([_plan(x) for x in old.values() if x["kind"] == "IfcWall" and _common(x, new[w]) > 100])) if d is not None), default=0)
    drawn = np.ptp(shapely.get_coordinates(plans[second]) @ wall.n)
    if abs(clear - drawn) > 2 and plans[second].minimum_rotated_rectangle.area < 1.01 * plans[second].area:
        warn.append(f"{new[second]['name']} is drawn {drawn:.0f} mm wide, but it is {clear:.0f} mm between the walls: the old room object ended before them")

    # everything else
    fresh, everything = {w, second}, {*new, *after["in"]}
    known = {**{g: n for g, (n, _) in model["in"].items()}, **{g: m["name"] for g, m in old.items()}}
    bad += [f"{known[g]} is gone" for g in sorted(known.keys() - everything - set(free))]
    bad += [f"{new[g]['name']} is new" for g in sorted(new.keys() - old.keys() - fresh - set(free))]
    bad += [f"{old[g]['name']} changed, but only the room that is split may" for g in sorted(old.keys() & new.keys() - {room} - set(free)) if not mc._same(old[g]["v"], new[g]["v"])]
    for g, (name, at) in model["in"].items():
        if at is None or g not in after["in"] or g in free:
            continue
        now = after["in"][g][1]
        if at != room and now != at or at == room and now not in (room, second):
            bad.append(f"{name} isn't in the room or storey it belongs to any more")
        elif at == room and g in new:
            spot = shapely.Point((new[g]["v"].min(0)[:2] + new[g]["v"].max(0)[:2]) / 2)
            if plans[now].distance(spot) > min(p.distance(spot) for p in plans.values()) + NEAR:
                bad.append(f"{name} stands in the other room than the model says")
    bad += mc.list_problems(rows, old, new, free, fresh)
    return {"problems": bad, "warnings": warn, "rooms": said}
