"""split_room: puts an inside wall into a finished building, from wall to wall across a room, and makes two rooms of that one.
What can't stand there is refused by name, with the sizes that fit. splitcheck.py checks the result and shares nothing with this file.
"""
import copy
import re

import numpy as np
import shapely

import ifcopenshell.api as api
import ifcopenshell.util.element as ue

from elements import contain, extrusion, num
from moves import SAME, Frame, Move, _storey, meshes, solids
from storeys import own_history, say_inside, untie
from takeout import GAP, _local, _plan, _wall
from wallparts import copy_wall, own_line

LEAST = 300.0  # mm: narrower than this isn't a room
FLAT = ("IfcSlab", "IfcRoof", "IfcCovering")
PASSED = ("IfcWall", "IfcDoor", "IfcWindow", "IfcSpace", *FLAT)  # what is looked at on its own; anything else is in the way


class Split:
    """Works in the frame of the wall it measures from: u along that wall, n across it, z up. New room, new wall and old
    room follow each other in the direction `way` along n."""

    def __init__(self, ifc, room, wall):
        self.ifc, self.room = ifc, room
        self.m = m = _wall(ifc, wall)
        self.wall, self.f = wall, m.f
        if room.id() not in m.box:
            raise ValueError(f"{m.name(room)} has no shape, so it can't be split")
        try:
            self.body, = solids(ifc, room)
        except (TypeError, ValueError):
            raise ValueError(f"{m.name(room)} has a shape that this step can't split") from None
        self.low, self.high = self.body.heights()
        self.plan = shapely.Polygon(self._flat(self.body.corners()))
        self.level = [e for e in m.els if min(m.box[e.id()][1][2], self.high) - max(m.box[e.id()][0][2], self.low) > 1]
        half = (self.high - self.low) / 2
        self.walls = {e.id(): (e, self._seen(e)) for e in self.level if e.is_a("IfcWall") and min(m.box[e.id()][1][2], self.high) - max(m.box[e.id()][0][2], self.low) > half}
        self._find_side()

    def _flat(self, v):
        return np.c_[v @ self.f.u, v @ self.f.n]

    def _seen(self, e):
        """Its outline on plan, in this frame."""
        v, tri = self.m.mesh[e.id()]
        return _plan(np.c_[self._flat(v), v[:, 2]], tri)

    def _find_side(self):
        """The wall's face at the room, and which way the room lies from it."""
        lo, hi = self.m.box[self.wall.id()]
        self.along = []
        for a, b, normal in self.body.sides():
            if abs(normal @ self.f.n) < 0.99999:
                continue
            up_ = normal @ self.f.n > 0
            face, at = (lo if up_ else hi)[1], a @ self.f.n
            x0, x1 = max(min(a @ self.f.u, b @ self.f.u), lo[0]), min(max(a @ self.f.u, b @ self.f.u), hi[0])
            if abs(face - at) <= GAP and x1 - x0 > 50:
                self.face, self.way = face, -1 if up_ else 1
                self.along.append((x0, x1))
        if not self.along:
            raise ValueError(f"from: {self.m.name(self.wall)} isn't at the edge of {self.m.name(self.room)}")

    def width(self):
        """Clear from the wall to the one across the room, where that is the same all along."""
        across = shapely.union_all([p for i, (_, p) in self.walls.items() if i != self.wall.id()])
        found = []
        for x in np.concatenate([np.linspace(a, b, 9)[1:-1] for a, b in self.along]):
            hit = shapely.LineString([(x, self.face + self.way), (x, self.face + self.way * 1e6)]).intersection(across)
            if hit.is_empty:
                raise ValueError(f"size_mm is needed: there is no wall across {self.m.name(self.room)} from {self.m.name(self.wall)}")
            found.append(hit.distance(shapely.Point(x, self.face)))
        if max(found) - min(found) > 1:
            raise ValueError(f"size_mm is needed: {self.m.name(self.room)} is {min(found):.0f} to {max(found):.0f} mm wide from {self.m.name(self.wall)}, so it has no one half")
        return found[0]

    def stand(self, size, thick):
        """Where the new wall goes: from a to b along n, from self.ends[0] to self.ends[1] along u."""
        name = self.m.name(self.room)
        near = self.face + self.way * size
        self.a, self.b = sorted((near, near + self.way * thick))
        deep = abs(max((y - self.face) * self.way for y in self.plan.bounds[1::2]))
        if size < LEAST:
            raise ValueError(f"size_mm is {size:.0f}: less than {LEAST:.0f} mm isn't a room")
        if size + thick > deep - LEAST + GAP:
            raise ValueError(f"size_mm: {size:.0f} mm and a wall of {thick:.0f} mm leave nothing of {name}, which is {deep:.0f} mm wide from {self.m.name(self.wall)}")
        there = _parts(self.plan.intersection(shapely.box(-1e7, self.a, 1e7, self.b)))
        if len(there) != 1:
            raise ValueError(f"size_mm: at {size:.0f} mm the wall would cross {name} in {len(there)} places; choose a size where it crosses once")
        u0, _, u1, _ = there[0].bounds
        middle = there[0].representative_point()
        built = shapely.union_all([p for _, p in self.walls.values()])
        free = next(p for p in _parts(shapely.box(u0 - 10 * GAP, self.a, u1 + 10 * GAP, self.b).difference(built)) if p.distance(middle) < 1e-6)
        x0, _, x1, _ = free.bounds
        if x0 < u0 - GAP - 1 or x1 > u1 + GAP + 1:
            raise ValueError(f"there is no wall for the new one to end at on {'both sides' if x0 < u0 - GAP - 1 and x1 > u1 + GAP + 1 else 'one side'} of {name}")
        if (x1 - x0) * (self.b - self.a) - free.area > 1.0 * (self.b - self.a) or (u1 - u0) * (self.b - self.a) - there[0].area > 1.0 * (self.b - self.a):
            raise ValueError("the new wall would end at a wall that slants, curves or stops there; choose another size or another wall to measure from")
        self.ends = x0, x1
        self._in_the_way(size, thick, deep)

    def _in_the_way(self, size, thick, deep):
        (x0, x1), m = self.ends, self.m
        blocks = []  # (from, to along n, what)
        for w, p in self.walls.values():
            for x in (x0, x1):
                if p.distance(shapely.LineString([(x, self.a), (x, self.b)])) > 1:
                    continue
                for rel in w.HasOpenings:
                    hole = rel.RelatedOpeningElement
                    v, _ = meshes([hole])[hole.id()]
                    q = self._flat(v)
                    if q[:, 0].min() - 25 < x < q[:, 0].max() + 25 and v[:, 2].max() > self.low + 1 and v[:, 2].min() < self.high - 1:
                        fill = next((r.RelatedBuildingElement for r in hole.HasFillings), hole)
                        blocks.append((q[:, 1].min(), q[:, 1].max(), f"end at {m.name(fill)}"))
        room = shapely.box(x0, -1e7, x1, 1e7)
        for e in self.level:
            if any(e.is_a(c) for c in PASSED):
                continue
            p = self._seen(e).intersection(room)
            if p.area > 1:
                blocks.append((p.bounds[1], p.bounds[3], f"run through {m.name(e)}"))
        hit = [what for lo, hi, what in blocks if min(hi, self.b) - max(lo, self.a) > 0.5]
        if hit:
            fits = [f"{word} {s:.0f} mm" for word, s in (("up to", self._next(size, thick, deep, blocks, -1)), ("from", self._next(size, thick, deep, blocks, 1))) if s]
            raise ValueError(f"size_mm: at {size:.0f} mm the wall would {' and '.join(dict.fromkeys(hit))}; {' or '.join(fits) + ' is free of it' if fits else 'no other size is free either'}")

    def _next(self, size, thick, deep, blocks, step):
        """The nearest size, smaller or bigger, with nothing in the way."""
        spans = [sorted(((lo - self.face) * self.way, (hi - self.face) * self.way)) for lo, hi, _ in blocks]
        while LEAST <= size <= deep - thick - LEAST:
            on = [s for s in spans if min(s[1], size + thick) - max(s[0], size) > 0.5]
            if not on:
                return size
            size = np.floor(min(s[0] for s in on) - thick) if step < 0 else np.ceil(max(s[1] for s in on))
        return None

    def top(self, high):
        """Up to the slab over it when that is lower. A pitched roof there is refused."""
        here = shapely.box(self.ends[0], self.a, self.ends[1], self.b).buffer(-1)
        for e in self.level:
            if not (e.is_a("IfcSlab") or e.is_a("IfcRoof")):
                continue
            v, tri = self.m.mesh[e.id()]
            q = np.c_[self._flat(v), v[:, 2]][tri]
            n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
            for t, k in zip(q, n):
                if abs(k[2]) < 0.02 * np.linalg.norm(k) or abs(k[2]) < 1:
                    continue
                cut = shapely.Polygon(t[:, :2]).intersection(here)
                if cut.area < 1:
                    continue
                p = shapely.get_coordinates(cut)
                z = t[0, 2] - ((p - t[0, :2]) @ k[:2]) / k[2]
                if z.min() < (self.low + self.high) / 2 or z.min() > high - SAME:
                    continue
                if np.ptp(z) > SAME:
                    raise ValueError(f"the new wall would run up into {self.m.name(e)}, which slopes there; this step only makes walls with a level top")
                high = float(z.min())
        return high

    def point(self, u, n, z=0.0):
        return u * self.f.u + n * self.f.n + np.array([0, 0, z])


def _parts(shape):
    return [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and p.area > 1]


def _like(split, given):
    """The wall to copy: the one the job names, else the longest straight inside wall of this storey."""
    m, storey = split.m, _storey(split.room)
    if given is not None:
        if not given.is_a("IfcWall") or not given.Representation:
            raise ValueError(f"like: {m.name(given)} is not a wall with a shape")
        _wall(split.ifc, given)
        return given
    turned = copy.copy(m)
    turned.f = Frame(m.f.u[:2] * 100)
    turned.box = {i: turned.f.span(v) for i, (v, _) in m.mesh.items()}
    found = []
    for w in (e for e in m.els if e.is_a("IfcWall") and _storey(e) == storey):
        for view in (m, turned):
            try:
                view._square(w)
            except ValueError:
                continue
            if not view._outside(w):
                found.append((view.box[w.id()][1][0] - view.box[w.id()][0][0], -w.id(), w))
    if not found:
        raise ValueError("there is no inside wall on this storey to copy: give thickness_mm, or a wall to copy (`like`)")
    return max(found)[2]


def _pattern(ifc, w):
    """What copy_wall needs: the wall, its thickness along its own Y, its own line; and its heights in the model."""
    v, t = meshes([w], world=False)[w.id()]
    size, z = np.ptp(v, axis=0), meshes([w])[w.id()][0][:, 2]
    across = (float(v[:, 1].min()), float(v[:, 1].max()))
    level = len(np.unique(np.round(z))) == 2
    if size[0] < size[1] or abs(size[1] - _thick(w)) > 0.5:  # it isn't drawn along its own X
        return (0.0, _thick(w)), None, (float(z.min()), float(z.max())) if level else None
    return across, own_line(w), (float(z.min()), float(z.max())) if level else None


def _thick(w):
    ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(_plan(*meshes([w])[w.id()])).exterior)
    return float(min(np.linalg.norm(ring[k + 1] - ring[k]) for k in (0, 1)))


def _number(ifc, room):
    """The next free room number after the building's own way of numbering."""
    taken, name = {s.Name for s in ifc.by_type("IfcSpace")}, room.Name or ""
    end = re.search(r"\d+$", name)
    if not end:
        return next(f"{name} {k}".strip() for k in range(2, 10**6) if f"{name} {k}".strip() not in taken)
    stem, k = name[:end.start()], int(end.group())
    return next(n for n in (f"{stem}{i:0{len(end.group())}d}" for i in range(k + 1, k + 10**6)) if n not in taken)


def _second_room(ifc, room, name):
    """A copy of the room for the other side: type, properties and look, without furniture, finishes and neighbours."""
    new = api.root.copy_class(ifc, product=room)
    untie(ifc, new)
    say_inside(ifc, new)
    own_history(ifc, new, room)
    if room.LongName:
        new.LongName, new.Name = name, _number(ifc, room)
    else:
        new.Name = name
    reps = [r for r in room.Representation.Representations if r.RepresentationIdentifier in ("Body", None)]
    new.Representation = ifc.createIfcProductDefinitionShape(None, None, [ue.copy_deep(ifc, r, exclude=["IfcRepresentationContext"]) for r in reps])
    whole = ue.get_aggregate(room)
    if whole is not None and ue.get_aggregate(new) != whole:
        api.aggregate.assign_object(ifc, relating_object=whole, products=[new])
    return new


def split_room(ifc, res, f):
    """The job's step. Returns GlobalIds: {"wall", "room" (the new one), "kept" (the old one)}."""
    room, wall = res.element(f["room"]), res.element(f["from"])
    if not room.is_a("IfcSpace"):
        raise ValueError(f"room: '{room.Name or room.GlobalId}' is not a room (IfcSpace)")
    s = Split(ifc, room, wall)
    if "thickness_mm" in f:
        like, thick, high = None, num(res, f["thickness_mm"]), None
        if thick <= 0:
            raise ValueError("thickness_mm must be more than 0")
    else:
        like = _like(s, res.element(f["like"]) if "like" in f else None)
        across, line, high = _pattern(ifc, like)
        thick = across[1] - across[0]
        if _storey(like) != _storey(room):
            high = None
    s.stand(num(res, f["size_mm"]) if "size_mm" in f else (s.width() - thick) / 2, thick)
    z0, z1 = high if high and high[0] < s.low + 200 and high[1] > s.high - 600 else (s.low, s.high)
    z1 = s.top(z1)

    # it starts at its west end (its south end when it runs north), so that the offset of a door in it can be known beforehand
    length, back = s.ends[1] - s.ends[0], s.f.u[0] < -1e-6 or abs(s.f.u[0]) <= 1e-6 and s.f.u[1] < 0
    way, first = (-s.f.u, s.ends[1]) if back else (s.f.u, s.ends[0])  # its own Y looks towards higher n, or towards lower n
    line_at = lambda y: s.a - y if back else s.b + y  # noqa: E731  where Y is 0 when its near face is at Y = y
    if like is not None:
        new = copy_wall(ifc, (like, across, (0.0, z1 - z0), line), f["name"], s.point(first, line_at(across[0]), z0), way, length)
        contain(ifc, _storey(room), new)
    else:
        new = api.root.create_entity(ifc, ifc_class="IfcWall", name=f["name"])
        contain(ifc, _storey(room), new)
        at = np.eye(4)
        at[:3, 0], at[:3, 1], at[:3, 3] = way, [-way[1], way[0], 0], s.point(first, line_at(0), z0) / 1000
        api.geometry.edit_object_placement(ifc, product=new, matrix=at, is_si=True)
        api.geometry.assign_representation(ifc, product=new, representation=extrusion(
            ifc, room.Representation.Representations[0].ContextOfItems, [[0, 0], [length, 0], [length, thick], [0, thick]], z1 - z0))
    if ifc.by_type("IfcRelConnectsPathElements"):
        for x, end in zip(s.ends, ("ATEND", "ATSTART") if back else ("ATSTART", "ATEND")):
            for w, p in s.walls.values():
                if p.distance(shapely.LineString([(x, s.a), (x, s.b)])) < 1:
                    api.geometry.connect_path(ifc, relating_element=new, related_element=w, relating_connection=end, related_connection="ATPATH")

    left = _parts(s.plan.difference(shapely.box(s.plan.bounds[0] - 1, s.a, s.plan.bounds[2] + 1, s.b), grid_size=0.01))
    mine = [p for p in left if abs(p.bounds[1 if s.way > 0 else 3] - s.face) < GAP + 1 and (p.centroid.y - (s.a + s.b) / 2) * s.way < 0]
    if len(left) != 2 or len(mine) != 1:
        raise ValueError(f"the wall would cut {s.m.name(room)} into {len(left)} pieces; choose a size that makes two")
    second = _second_room(ifc, room, f["new_room"])
    own, = solids(ifc, second)
    for body, p in ((s.body, next(p for p in left if p is not mine[0])), (own, mine[0])):
        world = shapely.transform(p, lambda c: c[:, :1] * s.f.u[:2] + c[:, 1:] * s.f.n[:2])
        body.points = _local(body, world)
        body.shift, body.meets = [np.zeros(3) for _ in body.points], [None] * len(body.points)
        body.write()
    for e in [e for r in room.ContainsElements for e in r.RelatedElements]:
        v = [q for q in ([s.m.mesh[e.id()][0]] if e.id() in s.m.mesh else [s.m.mesh[x.id()][0] for x in ue.get_decomposition(e) if x.id() in s.m.mesh])]
        if v:
            q = np.vstack(v)
            if ((q.min(0) + q.max(0)) / 2 @ s.f.n - (s.a + s.b) / 2) * s.way < 0:
                contain(ifc, second, e)
    return {"wall": new.GlobalId, "room": second.GlobalId, "kept": room.GlobalId}
