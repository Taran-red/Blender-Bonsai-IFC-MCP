"""The roof over a bay that moving part of a wall made: a lean-to, or a flat one, tight against the wall above, with a
triangular wall on each end wall up to it. bayroofcheck.py measures it.
"""
import math

import numpy as np
import shapely

import elements
from moves import FLOOR, meshes

STEEPEST = 60
APART = 300  # the wall above may stand this far in or out from where the wall was, mm


def read(res, f):
    """The job's numbers: (pitch, thickness, overhang)."""
    pitch, thick, over = (float(res.value(f.get(k, 0))) for k in ("pitch_deg", "thickness_mm", "overhang_mm"))
    if not 0 <= pitch <= STEEPEST:
        raise ValueError(f"roof: a pitch of {pitch:g} degrees isn't possible: 0 to {STEEPEST} (0 is flat)")
    if thick <= 0:
        raise ValueError("roof: the thickness must be more than 0")
    if over < 0:
        raise ValueError("roof: the overhang can't be less than 0")
    return pitch, thick, over


class BayRoof:
    """Looks at the wall above before anything moves (so that a refusal says why), builds afterwards."""

    def __init__(self, move, pitch, thick, over):
        self.move, self.pitch, self.thick, self.over = move, pitch, thick, over
        self.wall = w = max(move.walls, key=lambda x: move.whole[x.id()][1][2])
        self.cut = c = move.cuts[w.id()]
        name = move.name(w)
        if move.out[w.id()] != 1:
            raise ValueError(f"roof: only a part of an outside wall that stands out from the building needs one; {name} isn't outside, or moves inwards")
        above = [(e, b) for e in move.els if e.is_a("IfcWall") and e.id() not in move.moving for b in [move.whole[e.id()]]
                 if c.hi[2] - 50 <= b[0][2] <= c.hi[2] + FLOOR and b[1][0] - b[0][0] > b[1][1] - b[0][1]
                 and abs(b[1][1] - c.hi[1]) <= APART and min(b[1][0], c.b) - max(b[0][0], c.a) > move.tol]
        held = shapely.union_all([shapely.box(b[0][0] - 1, 0, b[1][0] + 1, 1) for _, b in above]) if above else shapely.Polygon()
        if not held.buffer(0.01).contains(shapely.box(c.a, 0, c.b, 1)):
            raise ValueError(f"roof: there is no wall above the whole bay in {name} for the roof to stand against" +
                             (": move this storey's wall only (`storeys`: \"this\")" if len(move.walls) > 1 else ""))
        faces = [b[1][1] for _, b in above]
        if max(faces) - min(faces) > 1:
            raise ValueError(f"roof: the walls above the bay in {name} aren't in line: {max(faces) - min(faces):.0f} mm apart")
        self.above, self.face = above, max(faces)
        self.outer = c.hi[1] + move.f.far
        self.run = self.outer - self.face

    def _base(self):
        """Top of the floor slab over the bay, or of the wall when there is none."""
        c, f, top = self.cut, self.move.f, self.cut.hi[2]
        spot = shapely.Point((c.a + c.b) / 2, (self.face + self.outer) / 2)
        for v, tri in meshes([e for e in self.move.els if e.is_a("IfcSlab") or e.is_a("IfcCovering")]).values():
            p = f.along(v)
            if c.hi[2] - 50 <= p[:, 2].min() <= c.hi[2] + FLOOR and any(shapely.Polygon(t).buffer(0.1).contains(spot) for t in p[tri][:, :, :2]):
                top = max(top, p[:, 2].max())
        return float(top)

    def _up(self, pitch):
        """How far up the wall above the roof reaches."""
        a = math.radians(pitch)
        return self.run * math.tan(a) + self.thick / math.cos(a)

    def _room(self, base):
        c, limit = self.cut, (min(b[1][2] for _, b in self.above), None)
        holes = [r.RelatedOpeningElement for e, _ in self.above for r in e.HasOpenings if r.RelatedOpeningElement.Representation]
        for i, (v, _) in meshes(holes).items():
            lo, hi = self.move.f.span(v)
            if hi[0] > c.a - self.over and lo[0] < c.b + self.over and hi[2] > base and lo[2] < limit[0]:
                op = next(h for h in holes if h.id() == i)
                limit = lo[2], next((r.RelatedBuildingElement for r in op.HasFillings), op)
        if base + self._up(self.pitch) <= limit[0] + 0.5:
            return
        what = f"cover {self.move.name(limit[1])} in the wall above" if limit[1] else f"reach over the top of {self.move.name(self.above[0][0])}"
        fits = next((p for p in range(math.ceil(self.pitch), -1, -1) if base + self._up(p) <= limit[0]), None)
        raise ValueError(f"roof: at {self.pitch:g} degrees it would {what}: " + (f"at most {fits} degrees" if fits is not None else
                         f"there are only {max(limit[0] - base, 0):.0f} mm, too few even for a flat one {self.thick:g} mm thick"))

    def build(self):
        """{"slab", "roof", "cheeks"}"""
        move, c, f, ifc = self.move, self.cut, self.move.f, self.move.ifc
        base, slope = self._base(), math.tan(math.radians(self.pitch))
        self._room(base)
        body = next(r.ContextOfItems for r in self.wall.Representation.Representations if r.RepresentationIdentifier in ("Body", None))
        name = f"{self.wall.Name or 'Wall'} bay roof"
        m = np.eye(4)
        m[:3, 0], m[:3, 1] = -f.u, f.n
        m[:3, 3] = ((c.b + self.over) * f.u + self.face * f.n + np.array([0, 0, base])) / 1000
        roof = elements.api.root.create_entity(ifc, ifc_class="IfcRoof", name=name)
        elements.set_kind(roof, "SHED_ROOF" if self.pitch else "FLAT_ROOF")
        elements.contain(ifc, elements.ue.get_container(self.above[0][0]), roof)  # the storey it starts at
        elements.api.geometry.edit_object_placement(ifc, product=roof, is_si=True, matrix=m)
        long, deep, turn = c.b - c.a + 2 * self.over, self.run + self.over, math.radians(self.pitch)
        solid = elements.extruded(ifc, [(0, 0), (long, 0), (long, deep / math.cos(turn)), (0, deep / math.cos(turn))], self.thick / math.cos(turn),
                                  origin=(0, 0, self.run * slope), axis=(0, math.sin(turn), math.cos(turn)), ref=(1, 0, 0),
                                  direction=(0, -math.sin(turn), math.cos(turn)))  # straight up: plumb against the wall and at the eaves
        slab = elements.part_of(ifc, roof, "IfcSlab", f"{name} slab", m, ifc.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid]), predefined_type="ROOF")
        return {"slab": slab, "roof": roof, "cheeks": self._cheeks(base, self.run * slope)}

    def _cheeks(self, base, rise):
        if rise < 1:
            return []
        c, f = self.cut, self.move.f
        wall, across, _, line = self.move.like[self.wall.id()]
        out = [self.move._wall((wall, across, (0.0, rise), line), f"{self.wall.Name or 'Wall'} bay roof side {i}",
                               (u - across[0]) * f.u + self.face * f.n + np.array([0, 0, base]), f.n, self.run, side=[(0, 0), (self.run, 0), (0, rise)])
               for i, u in enumerate((c.a, c.b - c.t), 1)]
        for el in out:
            elements.contain(self.move.ifc, elements.ue.get_container(self.above[0][0]), el)
        return out
