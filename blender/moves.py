"""Moves a wall of a finished building and lets what depends on it follow: the walls in line with it on other storeys,
the walls, slabs and rooms that end at it, its own doors and windows, and the roof.

It works on faces. Every flat face of an extruded solid that lies on the moved wall moves with it, and the solid's corners are
where its faces then meet. Roof planes slide sideways at the same pitch, with their eaves at the same height, and meet
again; gable walls are cut to them. What can't follow is refused by name, never left half done: the job then fails and
nothing is published. movecheck.py checks the result from measured meshes and shares nothing with this file.
"""
import collections
import csv
import math

import numpy as np

import ifcopenshell.api as api
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

TOL = 25.0  # mm: a face this close to the wall's is taken to lie on it (other tools' models have small gaps)
SAME = 5.0  # mm: two roof planes meet, a wall reaches the roof
REACH = 2000.0  # mm: how far a slab or a roof may stand out over an outside wall and still belong to it
FLOOR = 600.0  # mm: what may lie between a wall and the one in line above it
WALLS, FLAT, ENDS = ("IfcWall",), ("IfcSlab", "IfcRoof", "IfcCovering"), ("IfcBeam", "IfcMember")
UPRIGHT = ("IfcColumn", "IfcMember", "IfcBeam", "IfcPlate")


def meshes(els, world=True):
    """{id: (vertices mm, triangles)} without the holes of doors and windows."""
    s, out = ifcopenshell.geom.settings(), {}
    s.set("disable-opening-subtractions", True)
    s.set("use-world-coords", world)
    for el in els:
        g = ifcopenshell.geom.create_shape(s, el).geometry
        out[el.id()] = np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)
    return out


def tilted(v, tri):
    """Is its largest face neither level nor upright: one of a pitched roof's planes?"""
    c = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
    big = c[np.argmax(np.linalg.norm(c, axis=1))]
    return 0.02 < abs(big[2]) / np.linalg.norm(big) < 0.9998


def _kind(el, classes):
    return any(el.is_a(c) for c in classes)


class Frame:
    """Directions of a move: n the way it goes, u along the wall, and what a point's place along each is."""

    def __init__(self, by):
        self.by = np.array([*by, 0.0], float)
        self.far = float(np.linalg.norm(self.by))
        self.n = self.by / self.far
        self.u = np.array([-self.n[1], self.n[0], 0.0])

    def along(self, verts):
        return np.c_[verts @ self.u, verts @ self.n, verts[:, 2]]

    def span(self, verts):
        q = self.along(verts)
        return q.min(0), q.max(0)


class Solid:
    """One extruded solid of an element, as faces: `at[k]` is the plane of the outline's side k."""

    def __init__(self, ifc, el, item):
        self.ifc, self.el, self.item = ifc, el, item
        self.mm = uu.calculate_unit_scale(ifc) * 1000
        place = np.array(up.get_local_placement(el.ObjectPlacement), float)
        own = np.array(up.get_axis2placement(item.Position), float) if item.Position else np.eye(4)
        self.m = place @ own
        self.m[:3, 3] *= self.mm
        self.points = self._read(item.SweptArea)
        self.way = self.m[:3, :3] @ (np.array([*item.ExtrudedDirection.DirectionRatios, 0.0][:3], float))
        self.way /= np.linalg.norm(self.way)
        self.depth = item.Depth * self.mm
        self.shift = [np.zeros(3) for _ in self.points]  # how far each side's plane goes
        self.slide = np.zeros(3)  # how far the outline's own plane goes
        self.meets = [None] * len(self.points)  # the roof plane a side is cut to

    def _read(self, profile):
        if profile.is_a("IfcRectangleProfileDef") and not profile.is_a("IfcRoundedRectangleProfileDef") and not profile.is_a("IfcRectangleHollowProfileDef"):
            a = np.array(up.get_axis2placement(profile.Position), float) if profile.Position else np.eye(4)
            x, y = profile.XDim / 2, profile.YDim / 2
            pts = [(a[:2, :2] @ p + (a[0, 3], a[1, 3])) for p in ((-x, -y), (x, -y), (x, y), (-x, y))]
        elif profile.is_a("IfcArbitraryClosedProfileDef"):
            pts = _polygon(profile.OuterCurve)
        else:
            raise TypeError(profile.is_a())
        pts = [np.array(p, float) * self.mm for p in pts]
        if np.linalg.norm(pts[0] - pts[-1]) < 0.01:
            pts.pop()
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
        pts = pts if area > 0 else pts[::-1]
        keep = [k for k in range(len(pts)) if not _straight(pts[k - 1], pts[k], pts[(k + 1) % len(pts)])]
        return [pts[k] for k in keep]

    def world(self, p):
        return self.m[:3, :3] @ (*p, 0.0) + self.m[:3, 3]

    def corners(self):
        return np.array([self.world(p) for p in self.points])

    def sides(self):
        """[(start, end, outward normal)] of the outline's sides, in the model."""
        c = self.corners()
        out = []
        for a, b in zip(c, np.roll(c, -1, axis=0)):
            n = np.cross(b - a, self.way)
            out.append((a, b, n / np.linalg.norm(n)))
        return out if self.m[:3, 2] @ self.way > 0 else [(a, b, -n) for a, b, n in out]

    def heights(self):
        c = self.corners()
        z = np.r_[c[:, 2], (c + self.way * self.depth)[:, 2]]
        return z.min(), z.max()

    def changed(self):
        return any(np.abs(s).max() > 1e-9 for s in (*self.shift, self.slide))

    def settle(self):
        """Move the corners to where the shifted sides meet. ValueError when a side would vanish or turn round."""
        origin, ex, ey = self.m[:3, 3] + self.slide, self.m[:3, 0], self.m[:3, 1]
        lines = []
        for (a, _, n), s, roof in zip(self.sides(), self.shift, self.meets):
            if roof is not None:  # where this roof plane meets the next
                n, a, s = roof
            lines.append((n @ ex, n @ ey, n @ (a + s - origin)))
        new = []
        for k in range(len(lines)):
            (a, b, c), (d, e, f) = lines[k - 1], lines[k]
            det = a * e - b * d
            if abs(det) < 1e-9:
                raise ValueError("a side of it lies partly on the wall and runs on past it")
            new.append(np.array([(c * e - b * f) / det, (a * f - c * d) / det]))
        for k in range(len(new)):
            was, now = self.points[(k + 1) % len(new)] - self.points[k], new[(k + 1) % len(new)] - new[k]
            if was @ now < 1.0 * np.linalg.norm(was):
                raise ValueError("a side of it would vanish or turn round")
        self.points = new

    def write(self):
        self.settle()
        ifc, item = self.ifc, self.item
        if np.abs(self.slide).max() > 1e-9:
            back = np.array(up.get_local_placement(self.el.ObjectPlacement), float)[:3, :3].T @ self.slide / self.mm
            old = item.Position
            at = np.array(old.Location.Coordinates if old else (0.0, 0.0, 0.0), float) + back
            item.Position = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint([float(v) for v in at]),
                                                          old.Axis if old else None, old.RefDirection if old else None)
        pts, profile = np.array(self.points) / self.mm, item.SweptArea
        if profile.is_a("IfcRectangleProfileDef"):
            a = np.array(up.get_axis2placement(profile.Position), float) if profile.Position else np.eye(4)
            q = (pts - a[:2, 3]) @ a[:2, :2]
            lo, hi = q.min(0), q.max(0)
            if all(min(abs(p[0] - lo[0]), abs(p[0] - hi[0])) < 1e-6 and min(abs(p[1] - lo[1]), abs(p[1] - hi[1])) < 1e-6 for p in q):
                mid = a[:2, :2] @ ((lo + hi) / 2) + a[:2, 3]
                at = ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint([float(v) for v in mid]),
                                                   profile.Position.RefDirection if profile.Position else None)
                self._own(profile, Position=at, XDim=float(hi[0] - lo[0]), YDim=float(hi[1] - lo[1]))
                return
            item.SweptArea = ifc.createIfcArbitraryClosedProfileDef("AREA", profile.ProfileName, _closed(ifc, pts))
            return
        self._own(profile, OuterCurve=_closed(ifc, pts))

    def _own(self, profile, **new):
        """Change this solid's profile, or a copy of it when others use it too."""
        if self.ifc.get_total_inverses(profile) > 1:
            profile = self.item.SweptArea = ue.copy(self.ifc, profile)
        for k, v in new.items():
            setattr(profile, k, v)


def _straight(a, b, c):
    p, q = b - a, c - b
    return abs(p[0] * q[1] - p[1] * q[0]) < 1e-6 * np.linalg.norm(p) * np.linalg.norm(q) + 1e-9 and p @ q > 0


def _closed(ifc, pts):
    p = [ifc.createIfcCartesianPoint([float(v) for v in q]) for q in pts]
    return ifc.createIfcPolyline([*p, p[0]])


def _polygon(curve):
    if curve.is_a("IfcPolyline"):
        return [p.Coordinates for p in curve.Points]
    if curve.is_a("IfcIndexedPolyCurve") and all(s.is_a("IfcLineIndex") for s in curve.Segments or ()):
        listed = curve.Points.CoordList
        if not curve.Segments:
            return list(listed)
        order = [i for s in curve.Segments for i in s.wrappedValue]
        return [listed[i - 1] for k, i in enumerate(order) if k == 0 or i != order[k - 1]]
    raise TypeError(curve.is_a())


def solids(ifc, el):
    """The element's extruded solids, or TypeError with what it is made of instead."""
    out = []
    for rep in el.Representation.Representations:
        if rep.RepresentationIdentifier not in ("Body", None):
            continue
        for item in rep.Items:
            while item.is_a("IfcBooleanResult"):  # a wall cut by a plane: what it is cut from
                item = item.FirstOperand
            if not item.is_a("IfcExtrudedAreaSolid"):
                raise TypeError(item.is_a())
            out.append(Solid(ifc, el, item))
    return out


class Bar:
    """A level beam that ends on the moved wall: longer or shorter at that end, whatever its section."""

    def __init__(self, ifc, el, item, first, by):
        self.ifc, self.el, self.item, self.first, self.by = ifc, el, item, first, np.array(by, float)

    def write(self):
        mm = uu.calculate_unit_scale(self.ifc) * 1000
        item, turn = self.item, np.array(up.get_local_placement(self.el.ObjectPlacement), float)[:3, :3]
        own = np.array(up.get_axis2placement(item.Position), float)[:3, :3] if item.Position else np.eye(3)
        way = turn @ own @ np.array([*item.ExtrudedDirection.DirectionRatios], float)
        way /= np.linalg.norm(way)
        depth = item.Depth * mm + (self.by @ way) * (-1 if self.first else 1)
        if depth < 50:
            raise ValueError("nothing would be left of it")
        if self.first:
            old = item.Position
            at = np.array(old.Location.Coordinates if old else (0.0, 0.0, 0.0), float) + turn.T @ self.by / mm
            item.Position = self.ifc.createIfcAxis2Placement3D(self.ifc.createIfcCartesianPoint([float(v) for v in at]),
                                                               old.Axis if old else None, old.RefDirection if old else None)
        item.Depth = float(depth / mm)


def _bodies(el):
    """The items of its Body, through plane cuts."""
    for rep in el.Representation.Representations:
        if rep.RepresentationIdentifier in ("Body", None):
            for item in rep.Items:
                while item.is_a("IfcBooleanResult"):
                    item = item.FirstOperand
                yield item


def _storey(el):
    while el is not None and not el.is_a("IfcBuildingStorey"):
        el = ue.get_container(el) or ue.get_aggregate(el)
    return el


class Move:
    gable = False  # the bay gets a gable that runs into the roof

    def __init__(self, ifc, walls, by, storeys=None):
        self.ifc, self.f, self.tol, self.stuck, self.skip = ifc, Frame(by), TOL, [], set()  # skip: what the job takes along itself
        self.els = [e for c in ("IfcElement", "IfcSpace") for e in ifc.by_type(c)
                    if e.Representation and not e.is_a("IfcFeatureElement")]
        self.mesh = meshes(self.els)
        self.box = {i: self.f.span(v) for i, (v, _) in self.mesh.items()}
        self.walls = []
        for w in walls:
            if not w.is_a("IfcWall") or w.id() not in self.box:
                raise ValueError(f"'{w.Name}' is not a wall with a shape")
            self._square(w)
            self.walls.append(w)
        self.out = {w.id(): self._outside(w) for w in self.walls}
        if storeys == "all" or (storeys is None and any(self.out.values())):
            self._stack()
        self.moving = {w.id() for w in self.walls}

    def name(self, el):
        return f"'{el.Name or el.GlobalId}'"

    def _square(self, w):
        """The wall must run straight along u: its long faces look along n."""
        v, tri = self.mesh[w.id()]
        c = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
        size = np.linalg.norm(c, axis=1)
        facing = size[np.abs(c @ self.f.n) > 0.99999 * np.maximum(size, 1e-9)].sum()
        lo, hi = self.box[w.id()]
        if facing / 2 < 0.98 * (hi[0] - lo[0]) * (hi[2] - lo[2]) and facing < 0.6 * size.sum() or hi[0] - lo[0] < hi[1] - lo[1]:
            raise ValueError(f"a move must be square to the wall {self.name(w)}, and the wall straight")

    # ---- which walls move

    def _overlap(self, a, b, k):
        return min(a[1][k], b[1][k]) - max(a[0][k], b[0][k])

    def _outside(self, w):
        """1 or -1: the side of the wall (along n) with nothing of the building on it; 0 for an inside wall."""
        lo, hi = self.box[w.id()]
        others = [self.box[e.id()] for e in self.els if e.is_a("IfcWall") and e is not w and e.id() != w.id()
                  and self._overlap(self.box[e.id()], (lo, hi), 2) > 0.5 * (hi[2] - lo[2])]
        rays, open_ = np.linspace(lo[0], hi[0], 21)[1:-1], {}
        for side in (1, -1):
            free = 0
            for u in rays:
                hit = any(b[0][0] < u < b[1][0] and (b[0][1] > hi[1] - self.tol if side > 0 else b[1][1] < lo[1] + self.tol) for b in others)
                free += not hit
            open_[side] = free / len(rays)
        if min(open_.values()) > 0.8:
            return 0  # a wall on its own
        return next((s for s in (1, -1) if open_[s] > 0.8), 0)

    def _stack(self):
        """Walls in line above and below come along, one storey after the other."""
        grew = True
        while grew:
            grew = False
            for e in self.els:
                if not e.is_a("IfcWall") or any(e.id() == w.id() for w in self.walls):
                    continue
                b = self.box[e.id()]
                for w in self.walls:
                    a = self.box[w.id()]
                    thin = min(a[1][1] - a[0][1], b[1][1] - b[0][1])
                    if -self._overlap(a, b, 2) <= FLOOR and self._overlap(a, b, 2) < 50 and self._overlap(a, b, 0) > 0.5 * min(a[1][0] - a[0][0], b[1][0] - b[0][0]) \
                            and self._overlap(a, b, 1) > 0.5 * thin and b[1][1] - b[0][1] < 2 * (a[1][1] - a[0][1]):
                        self.walls.append(e)
                        self.out[e.id()] = self.out[w.id()]
                        grew = True
                        break

    # ---- which faces lie on them

    def on_wall(self, a, b, normal, z, reach_z):
        """Does this upright side lie on a moving wall?"""
        if abs(normal @ self.f.n) < 0.99999:
            return False
        at, (u0, u1) = (a @ self.f.n + b @ self.f.n) / 2, sorted((a @ self.f.u, b @ self.f.u))
        for w in self.walls:
            lo, hi = self.box[w.id()]
            if lo[1] - self.tol <= at <= hi[1] + self.tol and min(u1, hi[0]) - max(u0, lo[0]) > -self.tol \
                    and min(z[1], hi[2]) - max(z[0], lo[2]) > (-FLOOR if reach_z else 50):
                return True
        return False

    def over_wall(self, a, b, normal, z):
        """How far this side of a slab or a roof stands out over an outside wall that moves; None when it doesn't."""
        if abs(normal @ self.f.n) < 0.99999:
            return None
        at, (u0, u1) = (a @ self.f.n + b @ self.f.n) / 2, sorted((a @ self.f.u, b @ self.f.u))
        for w in self.walls:
            side = self.out[w.id()]
            lo, hi = self.box[w.id()]
            gap = (at - hi[1]) if side > 0 else (lo[1] - at)
            if side and normal @ self.f.n * side > 0 and -(hi[1] - lo[1]) - self.tol <= gap <= REACH \
                    and min(z[1], hi[2]) - max(z[0], lo[2]) > -FLOOR and min(u1, hi[0]) - max(u0, lo[0]) > 0.5 * min(hi[0] - lo[0], u1 - u0):
                return max(gap, 0.0)
        return None

    def _covers(self, el, a, b, out):
        """A slab's side that moves must not run on past the walls that move."""
        u0, u1 = sorted((a @ self.f.u, b @ self.f.u))
        lo, hi = min(self.box[w.id()][0][0] for w in self.walls), max(self.box[w.id()][1][0] for w in self.walls)
        if lo - u0 > 700 + out or u1 - hi > 700 + out:
            raise ValueError(f"the edge of {self.name(el)} runs on past the wall: move the walls beside it in the same step (`walls`)")

    # ---- the move

    def run(self):
        f, ifc = self.f, self.ifc
        for e in self.els:  # a wall that goes on in the same line
            if e.is_a("IfcWall") and e.id() not in self.moving:
                b = self.box[e.id()]
                for w in self.walls:
                    a = self.box[w.id()]
                    if self._overlap(a, b, 1) > 0.9 * (b[1][1] - b[0][1]) and abs(self._overlap(a, b, 0)) < self.tol and self._overlap(a, b, 2) > 50:
                        raise ValueError(f"{self.name(e)} runs on in line with {self.name(w)}: move both in the same step (`walls`)")
        shift, resize = list(self.walls), []
        for e in self.els:
            if e.id() in self.moving or e.id() in self.skip:
                continue
            if _kind(e, UPRIGHT) and self._stands_in(e):
                shift.append(e)
            elif _kind(e, (*WALLS, *FLAT, *ENDS, "IfcSpace")) and not self._sloping(e):
                resize += self._ends_at(e)
        resize += self._roofs()
        self._left_behind(resize)
        self._windows(resize)
        for s in resize:
            try:
                s.write()
            except ValueError as exc:
                raise ValueError(f"{self.name(s.el)} can't follow the wall: {exc}") from None
        touched = {s.el.id(): s.el for s in resize}
        for el in touched.values():
            self._line(el)
            self._restart(el)
        for e in shift:
            self._place(e, self.f.by, holes=1.0)
        return [*shift, *touched.values()]

    def _left_behind(self, resize):
        for e in self.stuck:
            if all(s.el.id() != e.id() for s in resize):
                raise ValueError(f"{self.name(e)} meets the wall at an angle or in a curve, and can't follow it: remove it first and build it again after the move")

    def _stands_in(self, e):
        b = self.box[e.id()]
        return any(self.box[w.id()][0][1] - self.tol <= b[0][1] and b[1][1] <= self.box[w.id()][1][1] + self.tol
                   and self._overlap(self.box[w.id()], b, 0) > 0 and self._overlap(self.box[w.id()], b, 2) > 50 for w in self.walls)

    def _sloping(self, e):
        return e.is_a("IfcSlab") and tilted(*self.mesh[e.id()])

    def _near(self, e):
        """Does any corner of it lie in or against a moving wall?"""
        v = self.mesh[e.id()][0]
        q = np.c_[v @ self.f.u, v @ self.f.n, v[:, 2]]
        return any(((q >= self.box[w.id()][0] - self.tol) & (q <= self.box[w.id()][1] + self.tol)).all(1).any() for w in self.walls)

    def _bars(self, e):
        """A beam's solids whose end lies on the wall. It has to run square to the wall, and level."""
        out, mm = [], uu.calculate_unit_scale(self.ifc) * 1000
        for item in _bodies(e):
            if not self._near(e):
                break
            if not item.is_a("IfcExtrudedAreaSolid"):
                raise ValueError(f"{self.name(e)} meets the wall, but its shape ({item.is_a()}) can't be changed by this step")
            m = np.array(up.get_local_placement(e.ObjectPlacement), float) @ (np.array(up.get_axis2placement(item.Position), float) if item.Position else np.eye(4))
            way = m[:3, :3] @ np.array([*item.ExtrudedDirection.DirectionRatios], float)
            way /= np.linalg.norm(way)
            ends = [m[:3, 3] * mm, m[:3, 3] * mm + way * item.Depth * mm]
            for w in self.walls:
                lo, hi = (np.array(v, float) for v in self.box[w.id()])
                at = [(p @ self.f.u, p @ self.f.n) for p in ends]
                on = [lo[1] - self.tol <= p[1] <= hi[1] + self.tol and lo[0] - self.tol <= p[0] <= hi[0] + self.tol for p in at]
                if any(on):
                    if abs(way @ self.f.n) < 0.9998:
                        self.stuck.append(e)
                    elif not all(on):
                        out.append(Bar(self.ifc, e, item, on[0], self.f.by))
                    break
        return out

    def _ends_at(self, e):
        if _kind(e, ENDS):
            return self._bars(e)
        flat = _kind(e, FLAT)
        try:
            parts = solids(self.ifc, e)
        except TypeError as exc:
            if self._near(e):
                raise ValueError(f"{self.name(e)} meets the wall, but its shape ({exc}) can't be changed by this step") from None
            return []
        out = []
        for s in parts:
            z = s.heights()
            for k, (a, b, normal) in enumerate(s.sides()):
                over = self.over_wall(a, b, normal, z) if e.is_a("IfcSlab") or e.is_a("IfcRoof") else None
                if over is not None:
                    self._covers(e, a, b, over)
                if over is not None or not flat and self.on_wall(a, b, normal, z, False) or e.is_a("IfcCovering") and self.on_wall(a, b, normal, z, True):
                    s.shift[k] = self.f.by
            if s.changed():
                out.append(s)
        beside = any(self._overlap(self.box[e.id()], self.box[w.id()], 2) > 50 for w in self.walls)  # not just standing on it
        if not out and beside and (e.is_a("IfcWall") or e.is_a("IfcSpace")) and self._near(e):
            self.stuck.append(e)  # unless it follows the roof
        return out

    # ---- the roof

    def _roofs(self):
        planes = []
        for e in self.els:
            if self._sloping(e):
                try:
                    planes += solids(self.ifc, e)
                except TypeError as exc:
                    planes.append((e, exc))
        solid = [p for p in planes if isinstance(p, Solid)]
        for p in solid:
            p.normal = np.cross(p.m[:3, 0], p.m[:3, 1])
        up_ = self.f.n
        for p in solid:
            z = p.heights()
            level = [k for k, (a, b, n) in enumerate(p.sides()) if self.over_wall(a, b, n, z) is not None]
            for k in level:
                a, b, _ = p.sides()[k]
                self._covers(p.el, a, b, self.over_wall(a, b, p.sides()[k][2], z))
                p.shift[k] = self.f.by
            if level and abs(p.normal @ up_) > 1e-4:
                p.slide = self.f.by.copy()
        moved = [p for p in solid if p.changed()]
        if not moved:
            return []
        for e, exc in (p for p in planes if not isinstance(p, Solid)):
            raise ValueError(f"the roof over the wall has a part, {self.name(e)}, whose shape ({exc}) can't be changed by this step")
        for p in solid:
            for k, (a, b, n) in enumerate(p.sides()):
                other = self._next(p, solid, (a + b) / 2)
                if other is not None:
                    p.meets[k] = other.normal, other.m[:3, 3], other.slide
                    if np.abs(p.slide - other.slide).max() > 0:
                        p.shift[k] = p.shift[k] + 1e-6 * self.f.n  # its corners move although this side only turns up here
                elif np.abs(p.slide).max() > 0 and not np.abs(p.shift[k]).max() and abs(n @ self.f.n) > 0.99999:
                    raise ValueError(f"the roof {self.name(self._whole(p.el))} slopes one way only, so moving this wall would change its height: "
                                     "remove it first and build it again after the move")
        out = [p for p in solid if p.changed()]
        ends = []  # where each corner goes, to see that neighbours still meet
        for p in out:
            before = p.corners()
            old = list(p.points)
            try:
                p.settle()
            except ValueError:
                raise ValueError(f"the roof {self.name(self._whole(p.el))} would change its shape, not only its size: remove it first and build it again after the move") from None
            after = np.array([p.m[:3, :3] @ (*q, 0.0) + p.m[:3, 3] + p.slide for q in p.points])
            p.points = old
            ends += list(zip(before, after))
        for i, (a, x) in enumerate(ends):
            for b, y in ends[:i]:
                if np.linalg.norm(a - b) < SAME and np.linalg.norm(x - y) > SAME:
                    raise ValueError(f"the roof {self.name(self._whole(out[0].el))} would change its shape, not only its size: remove it first and build it again after the move")
        return out + self._gables(solid)

    def _whole(self, el):
        return ue.get_aggregate(el) or el

    def _next(self, p, solid, at):
        for o in solid:
            if o is not p and abs(o.normal @ (at - o.m[:3, 3])) < SAME and abs(abs(o.normal @ p.normal) - 1) > 1e-6:
                c = o.corners()
                for a, b in zip(c, np.roll(c, -1, axis=0)):
                    t = np.clip((at - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
                    if np.linalg.norm(a + t * (b - a) - at) < SAME:
                        return o
        return None

    def _gables(self, roof):
        """Walls cut to the roof's underside: their sloping sides go with the plane above them."""
        out = []
        for e in self.els:
            if not e.is_a("IfcWall") or e.id() in self.moving:
                continue
            try:
                parts = solids(self.ifc, e)
            except TypeError:
                continue
            for s in parts:
                if abs(s.way[2]) > 0.01:
                    continue
                cut = False
                for k, (a, b, _) in enumerate(s.sides()):
                    if abs(b[2] - a[2]) < 1:
                        continue
                    for p in roof:
                        if abs(p.normal @ (a - p.m[:3, 3])) < SAME and abs(p.normal @ (b - p.m[:3, 3])) < SAME and self._under(p, (a + b) / 2):
                            s.shift[k], cut = p.slide.copy(), True
                if cut:
                    z = s.heights()
                    for k, (a, b, normal) in enumerate(s.sides()):
                        if self.on_wall(a, b, normal, z, True):
                            s.shift[k] = self.f.by
                    if s.changed():
                        out.append(s)
        return out

    def _under(self, p, at):
        c = p.corners()[:, :2]
        inside = False
        for (x0, y0), (x1, y1) in zip(c, np.roll(c, -1, axis=0)):
            if (y0 > at[1]) != (y1 > at[1]) and at[0] < x0 + (x1 - x0) * (at[1] - y0) / (y1 - y0):
                inside = not inside
        return inside

    # ---- windows in the way

    def _windows(self, resize):
        """An opening must stay whole in a wall that gets shorter, and clear of a wall that now ends elsewhere."""
        f, short = self.f, {}
        for s in resize:
            if s.el.is_a("IfcWall"):
                old = s.points
                try:
                    s.settle()
                except ValueError:
                    raise ValueError(f"{self.name(s.el)} is too short to follow the wall by {f.far:.0f} mm") from None
                c = np.array([s.world(p) for p in s.points]) @ f.n
                s.points = old
                a, b = short.get(s.el.id(), (np.inf, -np.inf))
                short[s.el.id()] = min(a, c.min()), max(b, c.max())
        for e in self.els:
            if not e.is_a("IfcWall") or e.id() in self.moving:
                continue
            for rel in getattr(e, "HasOpenings", ()):
                op = rel.RelatedOpeningElement
                if not op.Representation:
                    continue
                lo, hi = f.span(meshes([op])[op.id()][0])
                fills = [r.RelatedBuildingElement for r in op.HasFillings]
                what = self.name(fills[0] if fills else op)
                if e.id() in short and self.box[e.id()][1][1] - self.box[e.id()][0][1] > self.box[e.id()][1][0] - self.box[e.id()][0][0] \
                        and (lo[1] < short[e.id()][0] - 0.5 or hi[1] > short[e.id()][1] + 0.5):
                    raise ValueError(f"{self.name(e)} would be too short for its {what}: move or remove that first, or move the wall less")
                for w in self.walls:
                    a, b = self.box[w.id()]
                    now = a[1] + f.far, b[1] + f.far
                    if min(now[1], hi[1]) - max(now[0], lo[1]) > 1 and min(b[2], hi[2]) - max(a[2], lo[2]) > 1 \
                            and min(b[0], hi[0]) - max(a[0], lo[0]) > -self.tol:
                        raise ValueError(f"{self.name(w)} would end in {what}: move or remove that first, or move the wall by another distance")

    # ---- placements and wall lines

    def _place(self, e, by, holes=0.0):
        """Move one product by `by` and its openings, with the doors and windows in them, by `holes`. Anything else placed
        relative to it stays where it is."""
        ops = [r.RelatedOpeningElement for r in getattr(e, "HasOpenings", ())]
        goes = [(e, np.asarray(by))]
        for op in ops:
            goes += [(x, np.asarray(by) * holes) for x in (op, *(r.RelatedBuildingElement for r in op.HasFillings))]
        to = []
        for x, d in goes:
            m = np.array(up.get_local_placement(x.ObjectPlacement), float)
            m[:3, 3] = m[:3, 3] * uu.calculate_unit_scale(self.ifc) + d / 1000
            to.append((x, m))
        for x, m in to:  # openings go with their wall on their own, so each gets its place afterwards
            api.geometry.edit_object_placement(self.ifc, product=x, matrix=m, is_si=True)

    def _line(self, el):
        """The wall's own centre or reference line ends where its body does."""
        mm = uu.calculate_unit_scale(self.ifc) * 1000
        for rep in el.Representation.Representations:
            if rep.RepresentationIdentifier != "Axis":
                continue
            place = np.array(up.get_local_placement(el.ObjectPlacement), float)
            place[:3, 3] *= mm
            for item in rep.Items:
                if not item.is_a("IfcPolyline"):
                    raise ValueError(f"{self.name(el)} has a wall line ({item.is_a()}) that can't be changed by this step")
                new = []
                for p in item.Points:
                    c = (*p.Coordinates, 0.0)[:3]
                    q = place[:3, :3] @ (np.array(c) * mm) + place[:3, 3]
                    for w in self.walls:
                        lo, hi = self.box[w.id()]
                        if lo[1] - self.tol <= q @ self.f.n <= hi[1] + self.tol and lo[0] - self.tol <= q @ self.f.u <= hi[0] + self.tol:
                            q = q + self.f.by
                            break
                    back = place[:3, :3].T @ (q - place[:3, 3]) / mm
                    new.append(self.ifc.createIfcCartesianPoint([float(v) for v in back[:len(p.Coordinates)]]))
                item.Points = new

    def _restart(self, el):
        """A wall that began at its own origin still does, so that distances along it count from its start."""
        if not el.is_a("IfcWall"):
            return
        old = self.mesh[el.id()][0]
        m = np.array(up.get_local_placement(el.ObjectPlacement), float)
        m[:3, 3] *= uu.calculate_unit_scale(self.ifc) * 1000
        was = ((old - m[:3, 3]) @ m[:3, 0]).min()
        now = meshes([el], world=False)[el.id()][0][:, 0].min()
        if abs(was) > 1 or abs(now) < 0.01:
            return
        self._place(el, m[:3, 0] * now)
        by, mm = np.array([now, 0.0, 0.0]), uu.calculate_unit_scale(self.ifc) * 1000
        for rep in el.Representation.Representations:
            for item in rep.Items:
                if item.is_a("IfcPolyline"):
                    item.Points = [self.ifc.createIfcCartesianPoint([float(c - d / mm) for c, d in zip(p.Coordinates, by)]) for p in item.Points]
                else:
                    self._back(item, by / mm)

    def _back(self, item, by):
        """Move a body the other way inside its element."""
        if item.is_a("IfcBooleanResult"):
            self._back(item.FirstOperand, by)
            self._back(item.SecondOperand, by)
        elif item.is_a("IfcHalfSpaceSolid"):
            p = item.BaseSurface.Position
            item.BaseSurface = self.ifc.createIfcPlane(self._shifted(p, by))
            if item.is_a("IfcPolygonalBoundedHalfSpace"):
                item.Position = self._shifted(item.Position, by)
        else:
            item.Position = self._shifted(item.Position, by)

    def _shifted(self, p, by):
        at = np.array(p.Location.Coordinates if p else (0.0, 0.0, 0.0), float) - by
        return self.ifc.createIfcAxis2Placement3D(self.ifc.createIfcCartesianPoint([float(v) for v in at]), p.Axis if p else None, p.RefDirection if p else None)


def move_wall(ifc, res, body, f, made=None):
    """The job's step. Returns the elements that moved or changed their size. made: a dict that gets the bay's new roof."""
    walls = [res.element(w) for w in f["walls"]]
    if "size" in f:
        import roomsize
        size = f["size"]
        by = roomsize.distance(ifc, walls, float(res.value(size["clear_mm"])), **{k: res.element(size[k]) for k in ("room", "wall") if k in size})
    else:
        by = [float(res.value(c)) for c in f["by_mm"]]
    if math.hypot(*by) < 1:
        raise ValueError("by_mm is less than 1 mm")
    if "part" in f:
        from wallparts import PartMove
        part = f["part"]
        move = PartMove(ifc, walls, by, f.get("storeys"), {"room": res.element(part["room"])} if "room" in part else {k: float(res.value(v)) for k, v in part.items()})
    else:
        move = Move(ifc, walls, by, f.get("storeys"))
    if "roof" in f:
        import bayroof
        if "part" not in f:
            raise ValueError("roof: only a bay (`part`) gets a roof of its own; the building's roof follows a whole wall by itself")
        if f["roof"].get("shape") == "gable":
            import baygable
            roof, move.gable = baygable.BayGable(move), True
        else:
            roof = bayroof.BayRoof(move, *bayroof.read(res, f["roof"]))
    take = taken(ifc, [res.element(e) for e in f.get("take", [])])
    move.skip = {e.id() for e in take}
    changed = move.run()
    for e in take:
        move._place(e, move.f.by, holes=1.0)
    if "roof" in f:
        new = roof.build()
        changed += [new["main"], *new["slabs"], new["gable"]] if move.gable else [new["slab"], *new["cheeks"]]
        if made is not None:
            made.update(new)
    return [*changed, *take]


def taken(ifc, els):
    """What the job takes along with the wall: each element with its parts and its pipe or cable connections."""
    out = {}
    todo = list(els)
    for e in els:
        name = f"'{e.Name or e.GlobalId}'"
        if e.is_a("IfcWall"):
            raise ValueError(f"take: {name} is a wall; name walls that move together under `walls`")
        if not e.is_a("IfcElement") or e.is_a("IfcSlab") or e.is_a("IfcRoof") or e.is_a("IfcCovering"):
            raise ValueError(f"take: {name} is a {'room' if e.is_a('IfcSpace') else 'slab or finish' if e.is_a('IfcElement') else e.is_a()}, which follows the wall by itself or not at all")
        if e.is_a("IfcFeatureElement") or getattr(e, "FillsVoids", ()):
            raise ValueError(f"take: {name} goes with its wall already")
    while todo:
        e = todo.pop()
        if e.id() in out:
            continue
        out[e.id()] = e
        for rel in (*getattr(e, "IsDecomposedBy", ()), *getattr(e, "IsNestedBy", ())):
            todo += [x for x in rel.RelatedObjects if x.is_a("IfcProduct")]
        todo += [r.RelatingPort for r in getattr(e, "HasPorts", ())]
    return [e for e in out.values() if e.ObjectPlacement]


# ---- before and after

COLUMNS = ["GlobalId", "Class", "Name", "Storey", "Change", "X_before_mm", "Y_before_mm", "Z_before_mm", "X_after_mm", "Y_after_mm", "Z_after_mm",
           "Size_x_before_mm", "Size_y_before_mm", "Size_z_before_mm", "Size_x_after_mm", "Size_y_after_mm", "Size_z_after_mm", "Area_before_m2", "Area_after_m2"]


def snapshot(ifc):
    """{GlobalId: (lowest corner, size, area on plan)} of everything with a shape, for write_changes later."""
    els = [e for c in ("IfcElement", "IfcSpace") for e in ifc.by_type(c) if e.Representation and not e.is_a("IfcFeatureElement")]
    out = {}
    for i, (v, tri) in meshes(els).items():
        e = ifc.by_id(i)
        if len(tri):
            out[e.GlobalId] = v, _plan_area(v, tri) if e.is_a("IfcSpace") or e.is_a("IfcSlab") else None
    return out


def _plan_area(v, tri):
    """Seen from above, m2: the faces that look up."""
    a, b = v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]]
    up_ = (a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    return float(up_[up_ > 0].sum()) / 1e6


def _n(value):
    return f"{round(float(value)) + 0:d}"


def write_changes(ifc, before, path, brief=False, gone=()):
    """changes.csv: a line for everything that moved or changed its size. Returns the same for rooms, slabs and walls in words;
    brief: only how many of each class moved or are new. gone: what a step took out, [{"guid", "name", "class", "storey"}]."""
    after, rows, said = snapshot(ifc), [], []
    for guid, (v, area) in before.items():
        if guid not in after:
            continue
        w, area2 = after[guid]
        if v.shape == w.shape and np.abs(v - w).max() < 0.01:
            continue
        el, a, b = ifc.by_guid(guid), np.ptp(v, axis=0), np.ptp(w, axis=0)
        storey, sized, went = _storey(el), np.abs(a - b).max() > 0.5, w.min(0) - v.min(0)
        cut = not sized and np.abs(went).max() < 0.5  # a corner or a side of it is somewhere else
        change = "new size" if sized else "new shape" if cut else "moved"
        rows.append([guid, el.is_a(), el.Name or "", storey.Name or "" if storey is not None else "", change, *map(_n, v.min(0)), *map(_n, w.min(0)),
                     *map(_n, a), *map(_n, b), *("" if x is None else f"{x:.2f}" for x in (area, area2))])
        name = f"{el.LongName} ({el.Name})" if el.is_a("IfcSpace") and el.LongName else el.Name or guid
        if el.is_a("IfcSpace") and sized:
            said.append((0, f"{name}: {_n(a[0])} x {_n(a[1])} mm -> {_n(b[0])} x {_n(b[1])} mm, {area:.1f} -> {area2:.1f} m2"))
        elif sized:
            said.append((2, f"{name}: {' x '.join(map(_n, a))} -> {' x '.join(map(_n, b))} mm"))
        else:
            said.append((1, f"{name}: cut to a new shape" if cut else f"{name}: moved {np.linalg.norm(went):.0f} mm"))
    for guid in after.keys() - before.keys():
        el, (w, area2) = ifc.by_guid(guid), after[guid]
        storey, size = _storey(el), np.ptp(w, axis=0)
        rows.append([guid, el.is_a(), el.Name or "", storey.Name or "" if storey is not None else "", "new", *[""] * 3, *map(_n, w.min(0)), *[""] * 3, *map(_n, size),
                     "", "" if area2 is None else f"{area2:.2f}"])
        name = f"{el.LongName} ({el.Name})" if el.is_a("IfcSpace") and el.LongName else el.Name or guid
        said.append((3, f"{name}: new {'wall' if el.is_a('IfcWall') else 'room' if el.is_a('IfcSpace') else 'roof'}, {' x '.join(map(_n, size))} mm"))
    for x in gone:
        if x["guid"] in before:
            v, area = before[x["guid"]]
            rows.append([x["guid"], x["class"], x["name"], x["storey"], "removed", *map(_n, v.min(0)), *[""] * 3, *map(_n, np.ptp(v, axis=0)), *[""] * 3,
                         "" if area is None else f"{area:.2f}", ""])
            said.append((1, f"{x['name']}: {'joined to the room beside it' if x['class'] == 'IfcSpace' else 'taken out'}"))
    rows.sort(key=lambda r: (r[3], r[1], r[2], r[0]))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([COLUMNS, *rows])
    if brief:
        count = collections.Counter((r[4], r[1].removeprefix("Ifc").replace("StandardCase", "")) for r in rows)
        return [f"{n} {kind}: {change}" for (change, kind), n in sorted(count.items())]
    return [s for _, s in sorted(said)]


def along_slope(ifc, slab, sizes):
    """Corrects a sloping slab's sizes (in the model's units, those it has): the quantity rules measure any slab by its footprint."""
    from elements import sloped_quantities, top_area
    if not slab.Representation or not tilted(*meshes([slab])[slab.id()]):
        return
    m, m2 = uu.calculate_unit_scale(ifc), uu.calculate_unit_scale(ifc, "AREAUNIT")
    whole = top_area(slab, holes=False)
    found = {"GrossArea": whole / m2, "NetArea": (top_area(slab) if slab.HasOpenings else whole) / m2}
    try:
        q = sloped_quantities(ifc, slab)
    except (AttributeError, StopIteration, IndexError, TypeError, ValueError):  # another program's shape: only its areas are known
        q = {"area": 0}
    if abs(q["area"] - whole) < 0.001 * whole:
        found |= {"Perimeter": q["perimeter"] / m, "Length": q["length"] / m, "Width": q["width"] / m, "Depth": q["thickness"] / m}
    sizes.update({k: v for k, v in found.items() if k in sizes})


def requantify(ifc, guids):
    """Base quantities (Qto_ sets) that the changed elements already had, taken again. Returns who has others that can't be."""
    import ifc5d.qto as qto
    from common import quantify
    els, old = {}, []
    for g in guids:
        el = ifc.by_guid(g)
        sets = {d.Name for r in el.IsDefinedBy if r.is_a("IfcRelDefinesByProperties") for d in [r.RelatingPropertyDefinition] if d.is_a("IfcElementQuantity")}
        if any(n.startswith("Qto_") for n in sets):
            els[el] = {n: set(ue.get_pset(el, n)) for n in sets if n.startswith("Qto_")}
        if any(not n.startswith("Qto_") for n in sets):
            old.append(el.Name or g)
    if els:
        new = {el: {n: {k: v for k, v in q.items() if k in els[el][n]} for n, q in found.items() if n in els[el]}
               for el, found in quantify(ifc, set(els), qto.rules["IFC4QtoBaseQuantities"]).items()}
        for el, sets in new.items():
            sizes = sets.get("Qto_SlabBaseQuantities")
            if sizes:
                along_slope(ifc, el, sizes)
        qto.edit_qtos(ifc, new)
    return old
