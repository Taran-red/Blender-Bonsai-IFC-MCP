"""Moves part of a wall: the wall is cut, the part between the cuts moves with its doors and windows, and an end wall as thick
as the wall closes each side of the bay or recess. Rooms and slabs along it get the same bay; crosswise walls that end on
the part follow it. movecheck.py works out the same thing its own way and compares.

Across the wall (n) the part moves by `far`; along it (u) it runs from a to b, end walls included. On the side it moves away
from ("low"), the end walls stand between a and a + t and between b - t and b.
"""
import numpy as np
import shapely

import ifcopenshell.api as api
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

from elements import extruded
from moves import ENDS, FLAT, UPRIGHT, WALLS, Move, Solid, _kind, meshes, solids

LEAST = 300.0  # mm: clear width between the two end walls


class Cut:
    """Where one wall is cut: a and b along it, and at which of them an end wall is needed."""

    def __init__(self, box, a, b, end_a, end_b):
        self.lo, self.hi, self.a, self.b, self.end_a, self.end_b = *box, a, b, end_a, end_b
        self.t = self.hi[1] - self.lo[1]

    def low(self, deep, u0, u1):
        """The bay's width on the side the part moves away from, `deep` mm into the wall, for a side from u0 to u1."""
        return max(u0, self.a + self.t - deep) if self.end_a else u0, min(u1, self.b - self.t + deep) if self.end_b else u1

    def high(self, deep, u0, u1):
        """The same on the side it moves towards."""
        return max(u0, self.a + deep) if self.end_a else u0, min(u1, self.b - deep) if self.end_b else u1


class PartMove(Move):
    def __init__(self, ifc, walls, by, storeys, part):
        if len(walls) != 1:
            raise ValueError("`part` is for one wall: name only that one in `walls`")
        super().__init__(ifc, walls, by, storeys)
        self.whole = dict(self.box)
        w = self.walls[0]
        lo, hi = self.whole[w.id()]
        self.axis = 0 if abs(self.f.u[0]) >= abs(self.f.u[1]) else 1
        self.mid = (lo[1] + hi[1]) / 2 * self.f.n[self.axis]
        a, b = self._room(w, part["room"]) if "room" in part else self._between(w, part["from_mm"], part["to_mm"])
        if a <= lo[0] + self.tol and b >= hi[0] - self.tol:
            raise ValueError(f"that is the whole wall {self.name(w)}: leave out `part`")
        if b - a < 2 * (hi[1] - lo[1]) + LEAST:
            raise ValueError(f"the part of {self.name(w)} is {b - a:.0f} mm long; with its two end walls it needs at least {2 * (hi[1] - lo[1]) + LEAST:.0f} mm")
        self.cuts = {x.id(): self._cut(x, a, b) for x in self.walls}
        self.like = {}  # what the new pieces of each wall were made from

    # ---- where the part begins and ends

    def _u(self, value):
        return (value - self.mid) / self.f.u[self.axis]

    def _said(self, u):
        """A place along the wall as the job says it: the model's X or Y."""
        return f"{u * self.f.u[self.axis] + self.mid:.0f}"

    def _label(self, first):
        return "from_mm" if first == (self.f.u[self.axis] > 0) else "to_mm"

    def _between(self, w, start, end):
        lo, hi = self.whole[w.id()]
        t = hi[1] - lo[1]
        a, b = sorted((self._u(start), self._u(end)))
        if b <= lo[0] or a >= hi[0]:
            raise ValueError(f"from_mm to to_mm isn't on {self.name(w)}, which runs from {self._said(lo[0])} to {self._said(hi[0])}")
        a, b = (lo[0] if a <= lo[0] + self.tol else a), (hi[0] if b >= hi[0] - self.tol else b)
        for first, short, end_ in ((True, a - lo[0], lo[0]), (False, hi[0] - b, hi[0])):
            if 0 < short < t:
                raise ValueError(f"{self._label(first)} leaves only {short:.0f} mm of {self.name(w)}: go to its end at {self._said(end_)}, or leave at least {t:.0f} mm")
        return a, b

    def _room(self, w, room):
        """The part along one room, so that the room changes over its whole side."""
        lo, hi = self.whole[w.id()]
        t = hi[1] - lo[1]
        if not room.is_a("IfcSpace"):
            raise ValueError(f"{self.name(room)} is not a room (IfcSpace)")
        found = []
        for s in self._solids(room):
            for a, b, normal in s.sides():
                if self._on(w, a, b, normal, s.heights(), False):
                    found.append((*sorted((a @ self.f.u, b @ self.f.u)), normal @ self.f.n > 0))
        if not found:
            raise ValueError(f"{self.name(room)} doesn't lie against {self.name(w)}")
        out = t if found[0][2] else 0.0
        a, b = min(x[0] for x in found) - out, max(x[1] for x in found) + out
        return lo[0] if a - lo[0] <= t + self.tol else a, hi[0] if hi[0] - b <= t + self.tol else b

    def _cut(self, w, a, b):
        """The same part in one of the walls in line. A wall may also end where the part does."""
        lo, hi = self.whole[w.id()]
        t = hi[1] - lo[1]
        if lo[0] > a + t + self.tol or hi[0] < b - t - self.tol:
            raise ValueError(f"{self.name(w)} is in line with the wall, but doesn't run along the whole part: move one storey only (`storeys`: \"this\"), or choose a part both have")
        ends = []
        for at, end in ((a, lo[0]), (b, hi[0])):
            stub = (at - end) if end == lo[0] else (end - at)
            ends.append((end, self._runs_on(w, end)) if stub <= (self.tol if w is self.walls[0] else t + self.tol) else (at, True))
        (a, end_a), (b, end_b) = ends
        return Cut((lo, hi), a, b, end_a, end_b)

    def _runs_on(self, w, end):
        """Does another wall go on in the same line from this end?"""
        a = self.whole[w.id()]
        return any(e.is_a("IfcWall") and e.id() != w.id() and self._overlap(a, b, 1) > 0.9 * (b[1][1] - b[0][1]) and self._overlap(a, b, 2) > 50
                   and b[1][0] - b[0][0] > b[1][1] - b[0][1] and min(abs(b[0][0] - end), abs(b[1][0] - end)) < self.tol for e in self.els for b in [self.whole[e.id()]])

    # ---- what lies along it

    def _solids(self, e):
        try:
            return solids(self.ifc, e)
        except TypeError as exc:
            raise ValueError(f"{self.name(e)} meets the wall, but its shape ({exc}) can't be changed by this step") from None

    def _on(self, w, a, b, normal, z, reach_z):
        keep, self.walls = self.walls, [w]
        try:
            return self.on_wall(a, b, normal, z, reach_z)
        finally:
            self.walls = keep

    def _over(self, w, a, b, normal, z):
        keep, self.walls = self.walls, [w]
        try:
            return self.over_wall(a, b, normal, z) is not None
        finally:
            self.walls = keep

    def _simple(self, w):
        parts = self._solids(w)
        if len(parts) != 1 or len(parts[0].points) != 4 or abs(parts[0].way[2]) < 0.99999 or any(i.is_a("IfcBooleanResult") for r in w.Representation.Representations for i in r.Items):
            raise ValueError(f"{self.name(w)} isn't a plain straight wall (a rectangle, the same height all along), so it can't be cut: move the whole wall")
        return parts[0]

    def _openings(self, w):
        """{opening: "before" the part, "in" it or "after" it}. A cut or an end wall never lies on one."""
        c, out = self.cuts[w.id()], {}
        for rel in w.HasOpenings:
            op = rel.RelatedOpeningElement
            if not op.Representation:
                out[op] = "in"
                continue
            lo, hi = self.f.span(meshes([op])[op.id()][0])
            what = next((r.RelatedBuildingElement for r in op.HasFillings), op)
            sides = {True: c.end_a and lo[0] < c.a + c.t - 1 and hi[0] > c.a + 1, False: c.end_b and hi[0] > c.b - c.t + 1 and lo[0] < c.b - 1}
            for first, hit in sides.items():
                if hit:
                    inside, clear = (lo[0] - c.t, hi[0]) if first else (hi[0] + c.t, lo[0])
                    less, more = ("at most", "at least") if (self.f.u[self.axis] > 0) == first else ("at least", "at most")
                    raise ValueError(f"the end of the part runs into {self.name(what)}: {self._label(first)} has to be {less} {self._said(inside)} to take it along, "
                                     f"or {more} {self._said(clear)} to leave it")
            out[op] = "before" if c.end_a and hi[0] <= c.a + 1 else "after" if c.end_b and lo[0] >= c.b - 1 else "in"
        return out

    def _stays(self, e):
        """Does a crosswise wall, beam or column at one of the walls stay where it is? Refused when a cut runs through it."""
        b, follows, touches = self.whole[e.id()], False, False
        for w in self.walls:
            c = self.cuts[w.id()]
            if self._overlap(b, (c.lo, c.hi), 2) <= 50 or b[1][1] < c.lo[1] - self.tol or b[0][1] > c.hi[1] + self.tol or min(b[1][0], c.hi[0]) - max(b[0][0], c.lo[0]) < -self.tol:
                continue
            touches = True
            low = b[0][1] < c.lo[1] - self.tol
            deep = c.t if low else 0.0
            if c.end_a and b[1][0] <= c.a + deep + self.tol or c.end_b and b[0][0] >= c.b - deep - self.tol:
                continue
            for first, end, at in ((True, c.end_a, c.a + deep), (False, c.end_b, c.b - deep)):
                if end and b[0][0] < at - self.tol and b[1][0] > at + self.tol:
                    x, y = (b[0][0] - deep, b[1][0] - deep) if first else (b[1][0] + deep, b[0][0] + deep)
                    raise ValueError(f"the end of the part lies half way over {self.name(e)}, which ends at {self.name(w)}: "
                                     f"choose {self._label(first)} {self._said(x)} or {self._said(y)}")
            follows = True
        return touches and not follows

    def _bays(self, e):
        """New outlines of a room, a slab or a covering: [(solid, its corners)]."""
        out, outside = [], _kind(e, ("IfcSlab", "IfcRoof"))
        try:
            parts = solids(self.ifc, e)
        except TypeError as exc:
            if self._near(e):
                raise ValueError(f"{self.name(e)} meets the wall, but its shape ({exc}) can't be changed by this step") from None
            return []
        for s in parts:
            corners, z = s.corners(), s.heights()
            shape = was = shapely.Polygon([(p @ self.f.u, p @ self.f.n) for p in corners])
            for a, b, normal in s.sides():
                (u0, u1), at, away = sorted((a @ self.f.u, b @ self.f.u)), (a @ self.f.n + b @ self.f.n) / 2, normal @ self.f.n > 0
                for w in self.walls:
                    c = self.cuts[w.id()]
                    if outside:
                        if not self._over(w, a, b, normal, z):
                            continue
                        over = at - c.hi[1] if away else c.lo[1] - at
                        x0, x1 = c.high(-over, u0, u1) if away else c.low(-over, u0, u1)
                    elif self._on(w, a, b, normal, z, e.is_a("IfcCovering")):
                        x0, x1 = c.low(at - c.lo[1], u0, u1) if away else c.high(c.hi[1] - at, u0, u1)
                    else:
                        continue
                    if x1 - x0 > 1:
                        bay = shapely.box(x0, at, x1, at + self.f.far)
                        shape = shape.union(bay, grid_size=0.001) if away else shape.difference(bay, grid_size=0.001)
                    break
            if shape is was:
                continue
            if shape.geom_type != "Polygon" or shape.is_empty or shape.interiors:
                raise ValueError(f"nothing would be left of {self.name(e)} in front of the wall there: move the part less")
            out.append((s, self._local(s, shape, corners)))
        return out

    def _local(self, s, shape, old):
        """The outline's corners in the solid's own plane, anticlockwise there, old corners exactly as they were."""
        ring = shapely.get_coordinates(shape.simplify(0.01).exterior)[:-1]
        pts = [u * self.f.u + n * self.f.n + np.array([0, 0, old[0][2]]) for u, n in ring]
        pts = [next((q for q in old if np.linalg.norm(p - q) < 0.02), p) for p in pts]
        flat = [((p - s.m[:3, 3]) @ s.m[:3, :3])[:2] for p in pts]
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(flat, flat[1:] + flat[:1]))
        return flat if area > 0 else flat[::-1]

    # ---- the move

    def run(self):
        bodies, ops = {w.id(): self._simple(w) for w in self.walls}, {w.id(): self._openings(w) for w in self.walls}
        try:
            roof = self._roofs()
        except ValueError:
            roof = True
        if roof:
            raise ValueError("the roof over the wall would need another shape for a bay or a recess: move the whole wall, or one storey under it only (`storeys`: \"this\")")
        bays, shift, resize = [], [], []
        for e in self.els:
            if e.id() not in self.moving and e.id() not in self.skip and _kind(e, (*FLAT, "IfcSpace")) and not self._sloping(e):
                bays += self._bays(e)
        for i, c in self.cuts.items():
            self.box[i] = np.array([c.a, *c.lo[1:]]), np.array([c.b, *c.hi[1:]])
        for e in self.els:
            if e.id() in self.moving or e.id() in self.skip or not _kind(e, (*WALLS, *UPRIGHT)) or self._stays(e):
                continue
            if _kind(e, UPRIGHT) and self._stands_in(e):
                shift.append(e)
            elif _kind(e, (*WALLS, *ENDS)):
                resize += self._ends_at(e)
        self._left_behind(resize)
        self._windows(resize)
        for s, points in bays:
            s.points = points
            s.shift, s.meets = [np.zeros(3) for _ in points], [None] * len(points)
        for s in (*(s for s, _ in bays), *resize):
            try:
                s.write()
            except ValueError as exc:
                raise ValueError(f"{self.name(s.el)} can't follow the wall: {exc}") from None
        touched = {s.el.id(): s.el for s in resize}
        for el in touched.values():
            self._line(el)
            self._restart(el)
        fresh = [new for w in self.walls for new in self._split(w, bodies[w.id()], ops[w.id()])]
        for e in shift:
            self._place(e, self.f.by, holes=1.0)
        return [*self.walls, *fresh, *shift, *touched.values(), *{s.el.id(): s.el for s, _ in bays}.values()]

    # ---- cutting the wall

    def _split(self, w, body, ops):
        c, f, mm = self.cuts[w.id()], self.f, uu.calculate_unit_scale(self.ifc) * 1000
        place = np.array(up.get_local_placement(w.ObjectPlacement), float)
        place[:3, 3] *= mm
        turn = round(float(place[:3, 0] @ f.u), 4)
        plain = abs(turn) == 1 and place[2, 2] > 0.99999
        s = turn if plain else 1.0  # which way the wall itself runs along u
        o = place[:3, 3] if plain else c.lo[0] * f.u + (c.lo[1] + c.hi[1]) / 2 * f.n + np.array([0, 0, c.lo[2]])
        across = sorted((-s * (n - o @ f.n) for n in (c.lo[1], c.hi[1])))  # the wall's thickness along its own Y
        like = self.like[w.id()] = (w, across, (c.lo[2] - o[2], c.hi[2] - o[2]), self._own_line(w))
        fresh, on = [], o @ f.n * f.n + np.array([0, 0, o[2]])
        for where, u0, u1, end in (("before", c.lo[0], c.a, c.end_a), ("after", c.b, c.hi[0], c.end_b)):
            if end and u1 - u0 > self.tol:
                piece = self._wall(like, f"{w.Name or 'Wall'} part {2 + len(fresh)}", (u0 if s > 0 else u1) * f.u + on, s * f.u, u1 - u0)
                self._hand_over([op for op, x in ops.items() if x == where], piece)
                self._reconnect(w, piece, u0, u1)
                fresh.append(piece)
        ends = 0
        for end, r, u0 in ((c.end_a, s, c.a), (c.end_b, -s, c.b - c.t)):
            if end:
                ends += 1
                at = ((u0 if r > 0 else u0 + c.t) - r * across[0]) * f.u + (c.lo[1] if r > 0 else c.lo[1] + f.far) * f.n + np.array([0, 0, o[2]])
                fresh.append(self._wall(like, f"{w.Name or 'Wall'} end {ends}", at, r * f.n, f.far))
        for k, (_, _, normal) in enumerate(body.sides()):
            if abs(normal @ f.u) > 0.99999:
                body.shift[k] = (c.b - c.hi[0] if normal @ f.u > 0 else c.a - c.lo[0]) * f.u
        body.write()
        for rep in w.Representation.Representations:
            for item in rep.Items if rep.RepresentationIdentifier == "Axis" else ():
                new = []
                for p in item.Points:
                    q = place[:3, :3] @ (np.array((*p.Coordinates, 0.0)[:3]) * mm) + place[:3, 3]
                    q = place[:3, :3].T @ (q + (np.clip(q @ f.u, c.a, c.b) - q @ f.u) * f.u - place[:3, 3]) / mm
                    new.append(self.ifc.createIfcCartesianPoint([float(v) for v in q[:len(p.Coordinates)]]))
                item.Points = new
        self._restart(w)
        self._place(w, f.by, holes=1.0)
        return fresh

    def _own_line(self, w):
        """(its representation, how far across the wall) of a wall's centre or reference line; None without one."""
        for rep in w.Representation.Representations:
            if rep.RepresentationIdentifier == "Axis":
                if any(not i.is_a("IfcPolyline") for i in rep.Items):
                    raise ValueError(f"{self.name(w)} has a wall line ({rep.Items[0].is_a()}) that can't be changed by this step")
                return rep, float(rep.Items[0].Points[0].Coordinates[1])
        return None

    def _wall(self, like, name, at, way, length, side=None):
        """A new wall like the old one (type, material, properties, storey, look), from `at` along `way`. side: its outline
        seen from the side, (along, up), when it isn't a rectangle."""
        ifc, (old, across, z, line) = self.ifc, like
        mm = uu.calculate_unit_scale(ifc) * 1000
        el = api.root.copy_class(ifc, product=old)
        for rel in list(el.HasOpenings):  # copies of holes without a door or window: the old ones are handed over
            api.feature.remove_feature(ifc, feature=rel.RelatedOpeningElement)
        for rel in el.IsDefinedBy:  # a copied property set brings a copy of who made it, down to the program: use the one there is
            made = rel.RelatingPropertyDefinition if rel.is_a("IfcRelDefinesByProperties") else None
            if made is not None and made.OwnerHistory and made.OwnerHistory != old.OwnerHistory:
                copy, made.OwnerHistory = made.OwnerHistory, old.OwnerHistory
                if not ifc.get_total_inverses(copy):
                    ue.remove_deep2(ifc, copy)
        el.Name, el.Tag = name, None
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 3] = way, [-way[1], way[0], 0], at / 1000
        api.geometry.edit_object_placement(ifc, product=el, matrix=m, is_si=True)
        body = next(r for r in old.Representation.Representations if r.RepresentationIdentifier in ("Body", None))
        point = lambda *c: ifc.createIfcCartesianPoint([float(v / mm) for v in c])  # noqa: E731
        ring = [point(x, y) for x, y in ((0, across[0]), (length, across[0]), (length, across[1]), (0, across[1]))]
        solid = ifc.createIfcExtrudedAreaSolid(ifc.createIfcArbitraryClosedProfileDef("AREA", None, ifc.createIfcPolyline([*ring, ring[0]])),
                                               ifc.createIfcAxis2Placement3D(point(0, 0, z[0])), ifc.createIfcDirection([0.0, 0.0, 1.0]), float((z[1] - z[0]) / mm)) if side is None else extruded(ifc, side, across[1] - across[0], origin=(0, across[1], 0), axis=(0, -1, 0))
        for styled in self._item(old).StyledByItem:
            ifc.createIfcStyledItem(solid, styled.Styles, styled.Name)
        reps = [ifc.createIfcShapeRepresentation(body.ContextOfItems, body.RepresentationIdentifier, "SweptSolid", [solid])]
        if line:
            ends = ([0.0, line[1]], [float(length / mm), line[1]])
            reps.insert(0, ifc.createIfcShapeRepresentation(line[0].ContextOfItems, "Axis", line[0].RepresentationType, [ifc.createIfcPolyline([ifc.createIfcCartesianPoint(p) for p in ends])]))
        el.Representation = ifc.createIfcProductDefinitionShape(None, None, reps)
        return el

    def _item(self, w):
        return next(i for r in w.Representation.Representations if r.RepresentationIdentifier in ("Body", None) for i in r.Items)

    def _hand_over(self, ops, piece):
        """Openings, with their doors and windows, now belong to this piece and stay where they are."""
        for op in ops:
            both = [op, *(r.RelatedBuildingElement for r in op.HasFillings)]
            places = []
            for x in both:
                m = np.array(up.get_local_placement(x.ObjectPlacement), float)
                m[:3, 3] *= uu.calculate_unit_scale(self.ifc)
                places.append(m)
            op.VoidsElements[0].RelatingBuildingElement = piece
            for x, m in zip(both, places):
                api.geometry.edit_object_placement(self.ifc, product=x, matrix=m, is_si=True)

    def _reconnect(self, w, piece, u0, u1):
        """Joints with walls that meet this piece now belong to it."""
        for rel in (*w.ConnectedTo, *w.ConnectedFrom):
            other = rel.RelatedElement if rel.RelatingElement == w else rel.RelatingElement
            b = self.whole.get(other.id())
            if b is not None and u0 - self.tol <= (b[0][0] + b[1][0]) / 2 <= u1 + self.tol:
                setattr(rel, "RelatingElement" if rel.RelatingElement == w else "RelatedElement", piece)
