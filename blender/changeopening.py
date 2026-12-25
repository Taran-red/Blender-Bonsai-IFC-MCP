"""change_opening: moves a door or window of a finished building along its wall, up or down, or gives it another size, always
together with its hole, and with the holes behind it where the wall is built in several leaves. What it would run into is
named, with how far or how wide it can go. changeopeningcheck.py checks the result and shares nothing with this file.
"""
import numpy as np
import shapely

import ifcopenshell.api as api
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

import framed
from elements import curve_of, door_shape, extruded, model_units, num
from moves import meshes
from takeout import _wall

LEAST = 100.0  # mm: nothing is made narrower or lower than this
LINED = 100.0  # mm: how much larger or smaller the hole in another leaf of the wall may be
CAVITY = 400.0  # mm: how far away that leaf may stand
SOLID = ("IfcWall", "IfcColumn", "IfcBeam", "IfcMember", "IfcSlab", "IfcRoof", "IfcStair", "IfcStairFlight", "IfcRamp", "IfcRampFlight", "IfcPlate", "IfcCurtainWall")
SIDES = {"east": (0, 1), "west": (0, -1), "north": (1, 1), "south": (1, -1)}


def _name(e):
    return f"'{e.Name or e.GlobalId}'"


class Change:
    """Works in the wall's own directions: u along it, n across it, z up. The change is how far each of the four sides goes."""

    def __init__(self, ifc, el):
        self.ifc, self.el = ifc, el
        if el.is_a("IfcOpeningElement"):
            self.hole = el
        elif getattr(el, "FillsVoids", ()):
            self.hole = el.FillsVoids[0].RelatingOpeningElement
        else:
            raise ValueError(f"element: {_name(el)} isn't a door, a window or an opening in a wall" + (
                ": it stands in no opening" if el.is_a("IfcDoor") or el.is_a("IfcWindow") else ""))
        self.host = next((r.RelatingBuildingElement for r in self.hole.VoidsElements), None)
        if self.host is None or not self.host.is_a("IfcWall"):
            raise ValueError(f"{_name(el)} isn't in a wall, so this step can't change it")
        if curve_of(ifc, self.host):
            raise ValueError(f"{_name(el)} is in {_name(self.host)}, a curved wall: this step works in straight walls only")
        self.m = _wall(ifc, self.host)
        self.f, self.wall, self.lost = self.m.f, _name(self.host), []
        self.at = self._box(self.hole)
        self.leaves = [(self.host, self.hole), *self._behind()]

    def _box(self, e):
        return self.f.span(meshes([e])[e.id()][0])

    def _behind(self):
        """The walls right behind or in front of this one with a hole in the same place."""
        out, (lo, hi) = [], self.at
        for w in self.m.els:
            if not w.is_a("IfcWall") or w == self.host:
                continue
            for rel in w.HasOpenings:
                if not rel.RelatedOpeningElement.Representation:
                    continue
                a, b = self._box(rel.RelatedOpeningElement)
                if max(abs(a - lo)[[0, 2]].max(), abs(b - hi)[[0, 2]].max()) <= LINED and max(a[1], lo[1]) - min(b[1], hi[1]) <= CAVITY:
                    out.append((w, rel.RelatedOpeningElement))
        return out

    # ---- where it should go

    def ask(self, by, width, height, sill, keep):
        """(how far the low side goes, how far the high side goes) as [along, up] pairs."""
        lo, hi = self.at
        by = np.array([*by, 0.0])
        run, across = float(by @ self.f.u), float(by @ self.f.n)
        if abs(across) > max(1.0, 0.002 * np.linalg.norm(by)):
            raise ValueError(f"by_mm: {_name(self.el)} can only go along {self.wall}, which runs {self._runs()}; this goes {abs(across):.0f} mm across it")
        self.run = run
        wide, high = width if width is not None else hi[0] - lo[0], height if height is not None else hi[2] - lo[2]
        for word, x in (("wide", wide), ("high", high)):
            if x < LEAST:
                raise ValueError(f"{_name(self.el)} would be {x:.0f} mm {word}; it has to be at least {LEAST:.0f}")
        self.keep = self._side(keep)
        self.wide = wide
        base = self.m.box[self.host.id()][0][2]
        z = base + sill if sill is not None else lo[2]
        a = self._from(run, wide)
        return np.array([a - lo[0], z - lo[2]]), np.array([a + wide - hi[0], z + high - hi[2]])

    def _runs(self):
        x, y = abs(self.f.u[0]), abs(self.f.u[1])
        return "east-west" if y < 0.02 else "north-south" if x < 0.02 else f"along [{self.f.u[0]:.3f}, {self.f.u[1]:.3f}]"

    def _side(self, keep):
        """0: both sides go; -1 or 1: the low or the high side along u stays."""
        if keep == "middle":
            return 0
        axis, sign = SIDES[keep]
        if abs(self.f.u[axis]) < 0.17:
            raise ValueError(f"keep: {self.wall} runs {self._runs()}, so {keep} isn't one of its ends; use {'east or west' if axis else 'north or south'}")
        return sign if self.f.u[axis] > 0 else -sign

    def _from(self, run, wide):
        """Where the low side is after a move by `run` at this width."""
        lo, hi = self.at[0][0] + run, self.at[1][0] + run
        return {0: (lo + hi - wide) / 2, -1: lo, 1: hi - wide}[self.keep]

    # ---- what is there already

    def fits(self, low, high):
        for wall, hole in self.leaves:
            a, b = self._box(hole)
            z = a[2] + low[1], b[2] + high[1]
            u = a[0] + low[0], b[0] + high[0]
            outline = self._seen(self.f.along(self.m.mesh[wall.id()][0]), self.m.mesh[wall.id()][1])
            x0, bottom, x1, top = outline.bounds
            what = _name(self.el)
            if z[0] < bottom - 0.5:
                raise ValueError(f"{what} would start {bottom - z[0]:.0f} mm below {_name(wall)}")
            if z[1] > top + 0.5:
                raise ValueError(f"{what} would reach {z[1] - bottom:.0f} mm up, higher than {_name(wall)} with its {top - bottom:.0f} mm")
            blocks = self._blocks(wall, hole, (a[1], b[1]), z) + [(-np.inf, x0, f"past the end of {_name(wall)}"), (x1, np.inf, f"past the end of {_name(wall)}")]
            hit = [w for p, q, w in blocks if min(q, u[1]) - max(p, u[0]) > 0.5]
            if hit:
                raise ValueError(f"{what} would run {' and '.join(dict.fromkeys(hit))}; {self._free(blocks)}")
            if shapely.box(u[0], z[0], u[1], z[1]).buffer(-0.5).difference(outline).area > 1:
                raise ValueError(f"{what} would cut through the sloping top of {_name(wall)}")

    @staticmethod
    def _seen(q, tri):
        """Outline on the wall's face: along and up."""
        p = q[tri][:, :, [0, 2]]
        a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
        return shapely.union_all(shapely.polygons(p[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 2]), grid_size=0.01)

    def _blocks(self, wall, hole, n, z):
        """[(from, to, what)] along the wall: other holes in it and whatever stands against it at the height of the new hole."""
        out = []
        for rel in wall.HasOpenings:
            o = rel.RelatedOpeningElement
            if o != hole and o.Representation:
                a, b = self._box(o)
                if min(b[2], z[1]) - max(a[2], z[0]) > 0.5:
                    out.append((a[0], b[0], f"into {_name(next((r.RelatedBuildingElement for r in o.HasFillings), o))}"))
        lo, hi = self.m.box[wall.id()]
        n, own = (min(n[0], lo[1]) - 5, max(n[1], hi[1]) + 5), {w.id() for w, _ in self.leaves}
        for e in self.m.els:
            a, b = self.m.box[e.id()]
            if e.id() in own or not any(e.is_a(c) for c in SOLID) or min(b[1], n[1]) - max(a[1], n[0]) < 0.5 or min(b[2], z[1]) - max(a[2], z[0]) < 1:
                continue
            q = self._clipped(e, n, (z[0] + 0.5, z[1] - 0.5))
            if q is not None and not (q[0] < self.at[0][0] + 1 and q[1] > self.at[1][0] - 1):  # a layer all along the wall is there already
                out.append((*q, f"into {_name(e)}"))
        return out

    def _clipped(self, e, n, z):
        """From where to where along the wall this element is, within a range across it and up."""
        v, tri = self.m.mesh[e.id()]
        q, found = self.f.along(v)[tri], []
        for t in q:
            for axis, (p, r) in ((1, n), (2, z)):
                for sign, limit in ((1, p), (-1, -r)):
                    t = _cut(t, axis, sign, limit)
            if len(t):
                found += [t[:, 0].min(), t[:, 0].max()]
        return (min(found), max(found)) if found else None

    def _free(self, blocks):
        """How far or how wide it can go instead."""
        spot = lambda run, wide: (self._from(run, wide), self._from(run, wide) + wide)  # noqa: E731
        free = lambda run, wide: not any(min(q, spot(run, wide)[1]) - max(p, spot(run, wide)[0]) > 0.5 for p, q, _ in blocks)  # noqa: E731
        edges = [x for p, q, _ in blocks for x in (p, q) if np.isfinite(x)]
        if abs(self.run) > 0.5:
            a = self._from(0, self.wide)
            tries = [x for e in edges for x in (e - a, e - a - self.wide)]
            way = np.sign(self.run)
            runs = sorted(x * way for x in tries if x * way > 0.5 and free(x, self.wide))
            less, more = [x for x in runs if x < abs(self.run)], [x for x in runs if x > abs(self.run)]
            words = [f"up to {x:.0f} mm" for x in less[-1:]] + [f"from {x:.0f} mm" for x in more[:1]]
            return f"that way it can go {' or '.join(words)}" if words else "there is no room for it that way"
        middle = (self.at[0][0] + self.at[1][0]) / 2
        tries = [2 * abs(e - middle) if self.keep == 0 else abs(e - self.at[(1 + self.keep) // 2][0]) for e in edges]
        wide = [x for x in tries if x >= LEAST and free(0, x)]
        return f"there it can be up to {max(wide):.0f} mm wide" if wide else "there is no room for it there"

    # ---- doing it

    def carry_out(self, low, high):
        things = []
        for k, (_, hole) in enumerate(self.leaves):
            things += [hole, *(r.RelatedBuildingElement for r in hole.HasFillings)]
        fills = [x for x in things if not x.is_a("IfcOpeningElement")]
        sized = np.abs(high - low).max() > 0.01
        new = {x.id(): self._bigger(x, low, high) for x in things if x.Representation} if sized else {}  # refuses before anything changes
        shift = low[0] * self.f.u + low[1] * np.array([0, 0, 1.0])
        goes = [(x, shift) for x in things] + [(p, shift) for x in fills for p in ue.get_decomposition(x)]
        to = []
        for x, d in goes:
            if x.ObjectPlacement is None:
                continue
            m = np.array(up.get_local_placement(x.ObjectPlacement), float)
            m[:3, 3] = m[:3, 3] * uu.calculate_unit_scale(self.ifc) + d / 1000
            to.append((x, m))
        for x, m in to:  # a window is often placed relative to its hole, so each gets its place on its own
            api.geometry.edit_object_placement(self.ifc, product=x, matrix=m, is_si=True)
        for x in things:
            if x.id() in new:
                new[x.id()]()
        mm = uu.calculate_unit_scale(self.ifc) * 1000
        for x in fills:
            for word, k in (("OverallWidth", 0), ("OverallHeight", 1)):
                if sized and getattr(x, word, None):
                    setattr(x, word, getattr(x, word) + float(high[k] - low[k]) / mm)
        return fills

    def _bigger(self, x, low, high):
        """What to do to give x its new size: called after it has been moved with its low corner."""
        if any(r.RelatedObjects for r in x.IsDecomposedBy):
            raise ValueError(self._own_shape(x, "it is made of separate parts"))
        rep, m = x.Representation.Representations[0], np.array(up.get_local_placement(x.ObjectPlacement), float)[:3, :3]
        v, tri = meshes([x], world=False)[x.id()]
        lo, hi = v.min(0), v.max(0)
        along, high_, deep = (int(np.argmax(np.abs(m.T @ d))) for d in (self.f.u, [0, 0, 1.0], self.f.n))
        square = all(np.abs(m.T @ d).max() > 0.99999 for d in (self.f.u, np.array([0, 0, 1.0])))
        more = np.zeros(3)
        more[along], more[high_] = high[0] - low[0], high[1] - low[1]
        back = m[:, along] @ self.f.u < 0  # its own axis runs the other way: then its far end is the one that moved with the low side
        if (hi - lo + more).min() < 1:
            raise ValueError(f"{_name(x)} would have no size left")
        faces = np.abs(v[:, None] - np.array([lo, hi])[None]).min(1).max()
        c = np.einsum("ij,ij->i", v[tri[:, 0]], np.cross(v[tri[:, 1]], v[tri[:, 2]])).sum() / 6
        alone = len(x.Representation.Representations) == 1
        if square and alone and len(rep.Items) == 1 and faces < 0.01 and abs(abs(c) - np.prod(hi - lo)) < 1e-4 * np.prod(hi - lo):
            a, b = lo.copy(), hi + more
            if back:
                a, b = lo - more * (np.arange(3) == along), hi + more * (np.arange(3) == high_)
            return lambda: self._put(x, rep, [extruded(self.ifc, [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]], b[2] - a[2], origin=(0, 0, a[2]))], "SweptSolid")
        made_by = self._swings(x, rep, v, hi - lo) if square and (along, deep, high_) == (0, 1, 2) and np.abs(lo).max() < 0.01 and alone else None
        if made_by is None:
            return self._stretched(x, v, tri, along, high_, more, back, square, low, high)

        def hang():
            size = hi - lo + more
            made = door_shape(self.ifc, rep.ContextOfItems, made_by[0], size[0], size[2], made_by[1])
            if back:  # its corner is at the high side, which goes another way than the low one
                m4 = np.array(up.get_local_placement(x.ObjectPlacement), float)
                m4[:3, 3] = m4[:3, 3] * uu.calculate_unit_scale(self.ifc) + (high[0] - low[0]) * self.f.u / 1000
                api.geometry.edit_object_placement(self.ifc, product=x, matrix=m4, is_si=True)
            self._put(x, rep, list(made.Items), made.RepresentationType)
            self.ifc.remove(made)
        return hang

    def _stretched(self, x, v, tri, along, high_, more, back, square, low, high):
        """A shape from another program: its frame and handles keep their size (framed.py)."""
        if not square:
            raise ValueError(self._own_shape(x, "it stands at an angle in its wall"))
        try:
            s = framed.Stretch(self.ifc, v, tri, along, high_, (more[along], more[high_]), back, x.is_a("IfcDoor"))
        except framed.Own as why:
            raise ValueError(self._own_shape(x, why)) from None
        for warp, k, word in zip(s.warps, (0, 2), ("wide", "high")):
            if warp.least is not None:
                hole = self.at[1][k] - self.at[0][k] - np.ptp(v[:, warp.axis])
                raise ValueError(f"{_name(x)} would have no room left between its frame and bars: it has to be at least {np.ceil(warp.least + hole - 0.01):.0f} mm {word}")
        old = x.Representation
        try:
            reps = [(r, s.shape(r)) for r in old.Representations]
        except framed.Own as why:
            raise ValueError(self._own_shape(x, why)) from None

        def give():
            self.lost += [f"{x.Name or x.GlobalId}: {r.RepresentationIdentifier}" for r, new in reps if new is None]
            x.Representation = self.ifc.createIfcProductDefinitionShape(old.Name, old.Description, [new for _, new in reps if new is not None])
            if not self.ifc.get_total_inverses(old):
                ue.remove_deep2(self.ifc, old)
        return give

    def _own_shape(self, x, why):
        return (f"{_name(x)} has a shape of its own that can't get another size: {why}. It can be moved; for another size, "
                "remove it and its opening and make a new one with `opening`")

    def _swings(self, x, rep, v, size):
        """(operation type, depth) of a door as `opening` makes them: made again at its old size it has the same shape."""
        op = getattr(x, "OperationType", None) or getattr(ue.get_type(x), "OperationType", None)
        if not x.is_a("IfcDoor") or not op:
            return None
        order = lambda q: q[np.lexsort(np.round(q, 1).T)]  # noqa: E731
        for wall, _ in self.leaves:  # its lining is as deep as its wall
            a, b = self.m.box[wall.id()]
            try:
                twin = door_shape(self.ifc, rep.ContextOfItems, op, size[0], size[2], b[1] - a[1])
            except (KeyError, TypeError, ValueError):
                return None
            w = np.array(ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), twin).verts).reshape(-1, 3) * 1000
            ue.remove_deep2(self.ifc, twin)
            if w.shape == v.shape and np.abs(order(w) - order(v)).max() < 0.05:
                return op, b[1] - a[1]
        return None

    def _put(self, x, rep, items, kind):
        """New solids in the place of the old ones, with their colours; only for this element where the shape was shared."""
        ifc, old = self.ifc, list(rep.Items)
        for i, new in enumerate(items):
            for styled in old[min(i, len(old) - 1)].StyledByItem:
                if not new.StyledByItem:
                    ifc.createIfcStyledItem(new, styled.Styles, styled.Name)
        made = ifc.createIfcShapeRepresentation(rep.ContextOfItems, rep.RepresentationIdentifier, kind, items)
        was = x.Representation
        x.Representation = ifc.createIfcProductDefinitionShape(was.Name, was.Description, [made])
        if not ifc.get_total_inverses(was):
            ue.remove_deep2(ifc, was)


def _cut(t, axis, sign, limit):
    """The part of a flat polygon where sign * coordinate >= limit."""
    out = []
    for a, b in zip(t, np.roll(t, -1, axis=0)):
        p, q = sign * a[axis] - limit, sign * b[axis] - limit
        if p >= 0:
            out.append(a)
        if p * q < 0:
            out.append(a + (b - a) * p / (p - q))
    return np.array(out).reshape(-1, 3)


def change_opening(ifc, res, f):
    """{"opening", "wall", "fills", "leaves"}: GlobalIds of the hole, its wall, what is in it, and all walls changed; "lost": symbols that couldn't follow."""
    c = Change(ifc, res.element(f["element"]))
    val = lambda k: num(res, f[k]) if k in f else None  # noqa: E731
    low, high = c.ask([num(res, v) for v in f.get("by_mm", (0, 0))], val("width_mm"), val("height_mm"), val("sill_mm"), f.get("keep", "middle"))
    if max(np.abs(low).max(), np.abs(high).max()) < 0.5:
        raise ValueError(f"nothing would change: {_name(c.el)} is there already, at that size")
    c.fits(low, high)
    fills = c.carry_out(low, high)
    return {"opening": c.hole.GlobalId, "wall": c.host.GlobalId, "fills": [x.GlobalId for x in fills], "leaves": [w.GlobalId for w, _ in c.leaves],
            "lost": c.lost}
