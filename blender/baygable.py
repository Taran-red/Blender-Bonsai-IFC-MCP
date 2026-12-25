"""The roof over a bay that stands out under the low side of a pitched roof: a small gable of its own, with the main roof's pitch,
thickness, overhang and eaves height, that runs into it along two valleys. baygablecheck.py measures it.
"""
import numpy as np
import shapely

import elements
from moves import meshes, solids, tilted
from storeys import own_history

SITS = 300  # mm: the roof's underside may cross the wall's outer face this far above or below the wall's top
LEFT = 100  # mm: what has to be left of the main roof's plane between the new ridge and its own


class BayGable:
    """Looks at the roof before anything moves (so that a refusal says why), builds afterwards."""

    def __init__(self, move):
        self.move = move
        self.wall = w = max(move.walls, key=lambda x: move.whole[x.id()][1][2])
        self.cut = c = move.cuts[w.id()]
        if move.out[w.id()] != 1:
            raise ValueError(f"roof: only a part of an outside wall that stands out from the building needs one; {move.name(w)} isn't outside, or moves inwards")
        self.mid, self.half, self.front = (c.a + c.b) / 2, (c.b - c.a) / 2, c.hi[1]
        self.main = self._over_the_wall()
        self.plan = self._cut_out()

    def _over_the_wall(self):
        """The one sloping slab over the wall, and in numbers: its underside is `z0` high at the wall's outer face and falls by `slope`."""
        move, f, spot, found = self.move, self.move.f, shapely.Point(self.mid, self.front - 1), []
        for e in move.els:
            if not e.is_a("IfcSlab") or not tilted(*move.mesh[e.id()]):
                continue
            v, tri = f.along(move.mesh[e.id()][0]), move.mesh[e.id()][1]
            if any(shapely.Polygon(t).buffer(0.1).contains(spot) for t in v[tri][:, :, :2]) and v[:, 2].max() > self.cut.hi[2] - 50:
                found.append(e)
        name = move.name(self.wall)
        none = f"roof: there is no sloping roof over the bay in {name}: a gable (`shape`) is for a bay under a pitched roof; under another storey give pitch_deg and thickness_mm"
        if not found:
            raise ValueError(none)
        if len(found) > 1:
            raise ValueError(f"roof: the roof over {name} is in layers ({', '.join(map(move.name, found))}), which this step can't cut")
        slab = found[0]
        try:
            parts = solids(move.ifc, slab)
        except TypeError as exc:
            raise ValueError(f"roof: the shape of {move.name(slab)} ({exc}) can't be cut by this step") from None
        cut = any(i.is_a("IfcBooleanResult") for r in slab.Representation.Representations for i in r.Items)
        if len(parts) != 1 or cut or abs(parts[0].way[2]) < 0.99999:
            raise ValueError(f"roof: {move.name(slab)} isn't one plain slab with plumb edges, so this step can't cut valleys into it")
        s = self.solid = parts[0]
        n = np.cross(s.m[:3, 0], s.m[:3, 1])
        n *= np.sign(n[2])
        if abs(n @ f.u) > 1e-4 or n @ f.n < 0:
            what = "its gable end or a hip is over this wall" if abs(n @ f.u) > 1e-4 else "this is its high side"
            raise ValueError(f"roof: {move.name(slab)} doesn't slope down to {name} ({what}), so a gable can't run into it: move the whole wall")
        self.slope, corners = float(n @ f.n / n[2]), f.along(s.corners())
        self.lift = min(0.0, float(s.way[2]) * s.depth)  # from the outline's plane to the underside
        self.z0 = float(corners[0][2] + (corners[0][1] - self.front) * self.slope) + self.lift
        if self.z0 - self.cut.hi[2] > 1000:  # the roof of a storey above
            raise ValueError(none)
        if abs(self.z0 - self.cut.hi[2]) > SITS:
            raise ValueError(f"roof: {move.name(slab)} doesn't sit on {name}: its underside is {self.z0 - self.cut.hi[2]:+.0f} mm from the wall's top")
        return slab

    def _main(self, n):
        return self.z0 - (n - self.front) * self.slope

    def _cut_out(self):
        """The main slab's plan with the bay's triangle taken out. Along the wall and outwards."""
        move, c = self.move, self.cut
        ring = shapely.Polygon(move.f.along(self.solid.corners())[:, :2])
        line = ring.intersection(shapely.LineString([(self.mid, ring.bounds[1] - 1), (self.mid, ring.bounds[3] + 1)]))
        ridge, eaves = ring.bounds[1], line.bounds[3]
        self.over = eaves - self.front
        if self.over < -1:
            raise ValueError(f"roof: {move.name(self.main)} ends before {move.name(self.wall)}'s outer face")
        if self.front - self.half < ridge + LEFT:
            raise ValueError(f"roof: a gable {2 * self.half:.0f} mm wide would be as high as the ridge of {move.name(self.main)}: "
                             f"make the part at most {max(2 * (self.front - ridge - LEFT), 0):.0f} mm wide")
        self.apex = self.front - self.half
        triangle = shapely.Polygon([(c.a - self.over, eaves), (self.mid, self.apex), (c.b + self.over, eaves)])
        plan = ring.difference(triangle, grid_size=0.001)
        if not ring.buffer(0.5, join_style="mitre").contains(triangle) or plan.geom_type != "Polygon" or plan.interiors:
            raise ValueError(f"roof: the bay is too close to an end, a hip or another gable of {move.name(self.main)} for the gable to run into it: move it along the wall, or make it narrower")
        for rel in self.main.HasOpenings:
            op = rel.RelatedOpeningElement
            if op.Representation:
                lo, hi = move.f.span(meshes([op])[op.id()][0])
                if shapely.box(lo[0], lo[1], hi[0], hi[1]).intersects(triangle):
                    what = next((r.RelatedBuildingElement for r in op.HasFillings), op)
                    raise ValueError(f"roof: the gable would run into {move.name(what)} in {move.name(self.main)}")
        return plan

    # ---- building

    def build(self):
        """{"slabs", "gable", "roof"}: the two new planes, the wall under them, and the roof they belong to."""
        c, f, move = self.cut, self.move.f, self.move
        s, old = self.solid, self.solid.corners()
        end = self.front + f.far + self.over
        eaves = self.front + self.over
        planes = []
        for side, edge, way in (("left", c.a, 1.0), ("right", c.b, -1.0)):
            ring = [(edge - way * self.over, eaves), (self.mid, self.apex), (self.mid, end), (edge - way * self.over, end)]
            planes.append(self._plane(f"{self.wall.Name or 'Wall'} bay roof {side}", [(u, n, self.z0 + (u - edge) * way * self.slope) for u, n in ring]))
        flat = []
        for u, n in shapely.get_coordinates(self.plan.simplify(0.01).exterior)[:-1]:
            p = u * f.u + n * f.n + np.array([0, 0, self._main(n) - self.lift])
            p = next((q for q in old if np.linalg.norm(p - q) < 0.05), p)
            flat.append(((p - s.m[:3, 3]) @ s.m[:3, :3])[:2])
        s.points = flat if _area(flat) > 0 else flat[::-1]
        s.shift, s.meets = [np.zeros(3) for _ in flat], [None] * len(flat)
        s.write()
        return {"slabs": planes, "gable": self._front(), "roof": elements.ue.get_aggregate(self.main), "main": self.main}

    def _plane(self, name, corners):
        """A slab like the main one over these corners of its underside: (along the wall, outwards, height)."""
        ifc, f, main = self.move.ifc, self.move.f, self.main
        el = elements.api.root.copy_class(ifc, product=main)
        for rel in list(el.HasOpenings):
            elements.api.feature.remove_feature(ifc, feature=rel.RelatedOpeningElement)
        own_history(ifc, el, main)
        el.Name, el.Tag = name, None
        place = np.array(elements.up.get_local_placement(main.ObjectPlacement), float)
        turn, at = place[:3, :3], place[:3, 3] * self.solid.mm
        pts = np.array([u * f.u + n * f.n + np.array([0, 0, z]) for u, n, z in corners])
        way = np.cross(pts, np.roll(pts, -1, axis=0)).sum(0)
        if way[2] < 0:
            pts, way = pts[::-1], -way
        way /= np.linalg.norm(way)
        ex = (pts[1] - pts[0]) / np.linalg.norm(pts[1] - pts[0])
        ey = np.cross(way, ex)
        item = self.solid.item
        solid = elements.extruded(ifc, [((q - pts[0]) @ ex, (q - pts[0]) @ ey) for q in pts], self.solid.depth, origin=turn.T @ (pts[0] - at),
                                  axis=turn.T @ way, ref=turn.T @ ex, direction=(ex[2], ey[2], way[2]))
        for styled in item.StyledByItem:
            ifc.createIfcStyledItem(solid, styled.Styles, styled.Name)
        body = next(r for r in main.Representation.Representations if r.RepresentationIdentifier in ("Body", None))
        el.Representation = ifc.createIfcProductDefinitionShape(None, None, [ifc.createIfcShapeRepresentation(body.ContextOfItems, body.RepresentationIdentifier, "SweptSolid", [solid])])
        return el

    def _front(self):
        """The wall in the gable, on top of the wall that moved."""
        c, f, wide = self.cut, self.move.f, 2 * self.half
        up, tip = self.z0 - c.hi[2], self.z0 - c.hi[2] + self.half * self.slope
        if up > 0.5:
            ring = [(0, 0), (wide, 0), (wide, up), (self.half, tip), (0, up)]
        else:
            x = -min(up, 0.0) / self.slope
            ring = [(x, 0), (wide - x, 0), (self.half, tip)]
        like, (s, on) = self.move.like[self.wall.id()], self.move.runs[self.wall.id()]
        at = (c.a if s > 0 else c.b) * f.u + (on + f.far) * f.n + np.array([0, 0, c.hi[2]])
        return self.move._wall(like, f"{self.wall.Name or 'Wall'} bay gable", at, s * f.u, wide, side=ring)


def _area(p):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, [*p[1:], p[0]]))
