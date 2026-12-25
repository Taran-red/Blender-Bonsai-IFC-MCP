"""Another size for doors and windows with a shape of their own, as other programs draw them. Frames, bars and handles keep
their size; the glass and the leaf between them take up the difference, all in proportion. A door's handle stays at its height.

The solids keep their kind (an extrusion stays one, a mesh stays one); a shape that several windows share is copied first.
"""
import numpy as np

import ifcopenshell.geom
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

BAR = 120.0  # mm: edges closer together than this belong to one bar or frame
FITTING = 250.0  # mm: a part smaller than this both ways is a handle, a lock or a hinge
GLASS = 50.0  # mm: what has to be left between two bars
REACH = 1200.0  # mm: a door gets higher above this only, so its handle stays where it is
POINTS = ("IfcFacetedBrep", "IfcFacetedBrepWithVoids", "IfcShellBasedSurfaceModel", "IfcFaceBasedSurfaceModel")


class Own(ValueError):
    """It has a shape that this can't stretch."""


def _levels(x):
    x = np.unique(np.round(x, 2))
    return x[np.r_[True, np.diff(x) > 0.02]]


def _parts(v, tri):
    """The separate pieces of a mesh, as lists of vertices."""
    _, same = np.unique(np.round(v, 2), axis=0, return_inverse=True)
    root = list(range(same.max() + 1))

    def find(i):
        while root[i] != i:
            root[i] = i = root[root[i]]
        return i
    for a, b, c in same.reshape(-1)[tri]:
        root[find(a)] = find(b)
        root[find(b)] = find(c)
    piece = np.array([find(i) for i in same.reshape(-1)])
    return [v[piece == k] for k in np.unique(piece)]


class Warp:
    """How far each point goes along one axis: levels, and the shift at each of them."""

    def __init__(self, v, pieces, axis, more, back, above=None):
        """more: how much it grows; back: its far end stays instead of its near one; above: a door grows only higher up than this."""
        self.axis, self.least = axis, None
        self.at, self.shift = _levels(v[:, axis]), 0.0
        self.shift = np.zeros(len(self.at))
        if abs(more) < 0.01:
            return
        small = [p for p in pieces if np.sort(np.ptp(p, axis=0))[1:].max() < FITTING]
        large = [p for p in pieces if not any(p is q for q in small)]
        for small, large in ((small, large), ([], pieces)):  # a grid of small panes has no other glass
            if not large:
                continue
            bars = _levels(np.concatenate(large)[:, axis])
            glass = np.diff(bars) > BAR
            if glass.any():
                break
        else:
            raise Own("no part of it can grow")
        if above is not None and (glass & (bars[1:] > self.at[0] + above)).any():
            glass &= bars[1:] > self.at[0] + above
        a, b = bars[:-1][glass], bars[1:][glass]
        room = (b - a).sum()
        held = [(p[:, axis].min(), p[:, axis].max()) for p in small]
        wide, share = np.diff(self.at), np.zeros(len(self.at) - 1)
        for p, q in zip(a, b):  # the panes share it in proportion; in a pane, handles go along and keep their size
            part = (self.at[:-1] > p - 0.05) & (self.at[1:] < q + 0.05)
            for lo, hi in held:
                part &= ~((self.at[:-1] > lo - 0.05) & (self.at[1:] < hi + 0.05))
            if above is not None and (part & (self.at[1:] > self.at[0] + above)).any():
                part &= self.at[1:] > self.at[0] + above
            part &= wide >= min((q - p) / 4, wide[part].max())  # close to a bar they stay as close
            share[part] = wide[part] / wide[part].sum() * (q - p) / room
        used = share > 0
        most = ((wide[used] - GLASS) / share[used]).min()  # how much can go before the first pane is too narrow
        if -more > most + 0.01:
            self.least = self.at[-1] - self.at[0] - most
            return
        self.shift = np.r_[0.0, np.cumsum(share * more)] - (more if back else 0.0)

    def __call__(self, x):
        return np.interp(x, self.at, self.shift)


class Stretch:
    def __init__(self, ifc, v, tri, along, up_, more, back, door):
        """v: the vertices of the whole door or window in its own directions, mm; more: how much it grows along and up."""
        self.ifc, self.mm = ifc, uu.calculate_unit_scale(ifc) * 1000
        pieces = _parts(v, tri)
        self.warps = [Warp(v, pieces, along, more[0], back), Warp(v, pieces, up_, more[1], False, REACH if door else None)]
        p = v[tri]
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        size = np.linalg.norm(n, axis=1)
        n = np.abs(n[size > 1e-3] / size[size > 1e-3][:, None])
        for w in self.warps:
            go = w(p[size > 1e-3][:, :, w.axis])
            if ((np.ptp(go, axis=1) > 0.05) & (n[:, w.axis] > 0.002)).any():
                raise Own("a slanting or round part of it would be distorted")

    def move(self, q):
        q = np.array(q, float)
        out = q.copy()
        for w in self.warps:
            out[:, w.axis] += w(q[:, w.axis])
        return out

    # ---- shapes; m: from the item's own coordinates to those of the door or window, in units of the file

    def _through(self, m, pts):
        """Points in an item's own coordinates, moved."""
        q = np.c_[pts, np.ones(len(pts))] @ m.T
        return (np.c_[self.move(q[:, :3] * self.mm) / self.mm, np.ones(len(q))] @ np.linalg.inv(m).T)[:, :3]

    def shape(self, rep, m=None):
        """A copy of a representation with everything in it stretched; None when it is a symbol that can't follow."""
        m, ifc = np.eye(4) if m is None else m, self.ifc
        solid = rep.RepresentationIdentifier in ("Body", "Facetation", None) or rep.RepresentationType in ("SweptSolid", "Brep", "Tessellation")
        try:
            items = [self.item(i, m) for i in rep.Items]
        except Own:
            if solid:
                raise
            return None
        return ifc.createIfcShapeRepresentation(rep.ContextOfItems, rep.RepresentationIdentifier, rep.RepresentationType, items)

    def item(self, i, m):
        new = self._item(i, m)
        for s in i.StyledByItem:
            if not new.StyledByItem:
                self.ifc.createIfcStyledItem(new, s.Styles, s.Name)
        return new

    def _item(self, i, m):
        ifc = self.ifc
        if i.is_a("IfcMappedItem"):
            source = i.MappingSource
            inside = m @ up.get_mappeditem_transformation(i)
            rep = self.shape(source.MappedRepresentation, inside)
            if rep is None:
                raise Own("a symbol in it can't follow")
            return ifc.createIfcMappedItem(ifc.createIfcRepresentationMap(source.MappingOrigin, rep), i.MappingTarget)
        if i.is_a("IfcExtrudedAreaSolid") and i.is_a() == "IfcExtrudedAreaSolid":
            made = self._extrusion(i, m)
            if made is not None:
                return made
        if i.is_a() in POINTS:
            return self._points(i, m)
        if i.is_a("IfcTessellatedFaceSet"):
            new = self._copy(i)
            new.Coordinates = ifc.create_entity(i.Coordinates.is_a(), self._through(m, np.array(i.Coordinates.CoordList, float)).tolist())
            return new
        if i.is_a("IfcBoundingBox"):
            a = np.array(i.Corner.Coordinates, float)
            q = self._through(m, np.array([a, a + [i.XDim, i.YDim, i.ZDim]]))
            return ifc.createIfcBoundingBox(ifc.createIfcCartesianPoint(q.min(0).tolist()), *np.ptp(q, axis=0).tolist())
        if i.is_a("IfcPolyline"):
            return self._points(i, m)
        if i.is_a("IfcGeometricSet"):
            return ifc.create_entity(i.is_a(), [self.item(x, m) for x in i.Elements])
        if i.is_a("IfcSolidModel") or i.is_a("IfcBooleanResult") or i.is_a("IfcCsgPrimitive3D"):
            return self._whole(i, m)
        raise Own(f"it has an {i.is_a()} in it")

    def _copy(self, x):
        return self.ifc.create_entity(x.is_a(), *list(x))

    def _points(self, i, m):
        """The same faces or lines with new points."""
        ifc, done = self.ifc, {}
        old = [x for x in ifc.traverse(i) if x.is_a("IfcCartesianPoint")]
        old = list({x.id(): x for x in old}.values())
        pts = np.array([[*x.Coordinates, 0.0][:3] for x in old], float)
        for x, q in zip(old, self._through(m, pts)):
            done[x.id()] = ifc.createIfcCartesianPoint([float(c) for c in q[:len(x.Coordinates)]])

        def again(x):
            if isinstance(x, (tuple, list)):
                return [again(y) for y in x]
            if not isinstance(x, ifcopenshell.entity_instance) or not x.id():
                return x
            if x.id() not in done:
                done[x.id()] = ifc.create_entity(x.is_a(), *[again(y) for y in x])
            return done[x.id()]
        return again(i)

    def _extrusion(self, i, m):
        """An extrusion of a straight-edged outline whose ends move as a whole; None when it isn't one."""
        ifc, area = self.ifc, i.SweptArea
        at = np.array(up.get_axis2placement(i.Position), float) if i.Position else np.eye(4)
        rings = _outlines(area)
        if rings is None:
            return None
        d = np.array(i.ExtrudedDirection.DirectionRatios, float)
        d = d / np.linalg.norm(d) * i.Depth
        low = [np.c_[r, np.zeros(len(r))] for r in rings]
        new = [self._through(m @ at, r) for r in low]
        top = [self._through(m @ at, r + d) for r in low]
        flat, way = np.concatenate(new), np.concatenate(top) - np.concatenate(new)
        if np.ptp(flat[:, 2]) * self.mm > 0.01 or np.ptp(way, axis=0).max() * self.mm > 0.01:
            return None
        lift, way = flat[0, 2], way[0]
        o = at[:3, 3] + at[:3, 2] * lift
        pos = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint(o.tolist()), ifc.createIfcDirection(at[:3, 2].tolist()), ifc.createIfcDirection(at[:3, 0].tolist()))
        line = [ifc.createIfcPolyline([ifc.createIfcCartesianPoint(p[:2].tolist()) for p in [*r, r[0]]]) for r in new]
        if len(line) > 1:
            profile = ifc.createIfcArbitraryProfileDefWithVoids("AREA", area.ProfileName, line[0], line[1:])
        else:
            profile = ifc.createIfcArbitraryClosedProfileDef("AREA", area.ProfileName, line[0])
        return ifc.createIfcExtrudedAreaSolid(profile, pos, ifc.createIfcDirection((way / np.linalg.norm(way)).tolist()), float(np.linalg.norm(way)))

    def _whole(self, i, m):
        """Any other solid: a round bar moves or gets longer, everything else can only go along in one piece."""
        s = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), i)
        v = np.array(s.verts).reshape(-1, 3) * 1000 / self.mm
        go = self._through(m, v) - v
        if i.is_a() == "IfcExtrudedAreaSolid":
            at = np.array(up.get_axis2placement(i.Position), float) if i.Position else np.eye(4)
            q = np.c_[v, np.ones(len(v))] @ np.linalg.inv(at).T
            ends = [np.abs(q[:, 2] - z) * self.mm < 0.05 for z in (0.0, i.ExtrudedDirection.DirectionRatios[2] * i.Depth)]
            if np.abs(np.array(i.ExtrudedDirection.DirectionRatios)[:2]).max() < 1e-6 and (ends[0] | ends[1]).all() and all(np.ptp(go[e], axis=0).max() * self.mm < 0.05 for e in ends):
                a, b = go[ends[0]].mean(0), go[ends[1]].mean(0)
                if np.linalg.norm(np.cross(b - a, at[:3, 2])) * self.mm < 0.05:
                    o = self.ifc.createIfcCartesianPoint((at[:3, 3] + a).tolist())
                    pos = self.ifc.createIfcAxis2Placement3D(o, self.ifc.createIfcDirection(at[:3, 2].tolist()), self.ifc.createIfcDirection(at[:3, 0].tolist()))
                    long = i.Depth + float((b - a) @ at[:3, 2]) * np.sign(i.ExtrudedDirection.DirectionRatios[2])
                    return self.ifc.createIfcExtrudedAreaSolid(i.SweptArea, pos, i.ExtrudedDirection, long)
        if np.ptp(go, axis=0).max() * self.mm < 0.05:
            zero = self.ifc.createIfcCartesianPoint((0.0, 0.0, 0.0))
            rep = next((r for r in self.ifc.get_inverse(i) if r.is_a("IfcShapeRepresentation")), None)
            if rep is None:
                raise Own(f"it has an {i.is_a()} in it")
            alone = self.ifc.createIfcShapeRepresentation(rep.ContextOfItems, rep.RepresentationIdentifier, rep.RepresentationType, [i])
            source = self.ifc.createIfcRepresentationMap(self.ifc.createIfcAxis2Placement3D(zero, None, None), alone)
            to = self.ifc.createIfcCartesianPoint(go.mean(0).tolist())
            return self.ifc.createIfcMappedItem(source, self.ifc.createIfcCartesianTransformationOperator3D(None, None, to, 1.0, None))
        raise Own(f"it has an {i.is_a()} in it that would be distorted")


def _outlines(area):
    """The straight-edged rings of a profile as points, or None."""
    if area.is_a() == "IfcRectangleProfileDef":
        x, y = area.XDim / 2, area.YDim / 2
        r = np.array([[-x, -y], [x, -y], [x, y], [-x, y]])
        if area.Position:
            at = np.array(up.get_axis2placement(area.Position), float)
            r = r @ at[:2, :2].T + at[:2, 3]
        return [r]
    if area.is_a() not in ("IfcArbitraryClosedProfileDef", "IfcArbitraryProfileDefWithVoids"):
        return None
    out = []
    for c in (area.OuterCurve, *(getattr(area, "InnerCurves", None) or ())):
        if c.is_a("IfcPolyline"):
            p = np.array([x.Coordinates for x in c.Points], float)
        elif c.is_a("IfcIndexedPolyCurve") and all(s.is_a("IfcLineIndex") for s in c.Segments or ()):
            p = np.array(c.Points.CoordList, float)
            if c.Segments:
                order = [k for s in c.Segments for k in s.wrappedValue[:-1]]
                p = p[np.array(order) - 1]
        else:
            return None
        p = p[:, :2]
        out.append(p[:-1] if np.abs(p[0] - p[-1]).max() < 1e-9 else p)
    return out
