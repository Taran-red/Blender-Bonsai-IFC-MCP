"""add_storey: another storey on top of a finished building.

The top storey's walls, floors, columns, beams and rooms are copied up with their windows and inner doors, and everything above
those walls goes up by the same distance. How far that is comes from the building: the new walls stand over the old ones as the
old ones stand over the storey below. Stairs, furniture and equipment are not copied, nor are doors that lead outside.
"""
import re

import numpy as np
import shapely

import ifcopenshell.api.aggregate
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu
from ifcopenshell import api

from moves import _storey, meshes, tilted

TOL = 25.0  # mm: other tools' models have small gaps
COPIED = ("IfcWall", "IfcSlab", "IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcCurtainWall", "IfcCovering", "IfcSpace")
BARS = ("IfcBeam", "IfcMember", "IfcPlate")
SHARED = ("IfcRepresentationContext", "IfcRepresentationMap")  # copies use the same ones
BETWEEN = ("IfcRelSpaceBoundary", "IfcRelConnectsElements", "IfcRelCoversBldgElements", "IfcRelCoversSpaces", "IfcRelInterferesElements",
           "IfcRelReferencedInSpatialStructure", "IfcRelConnectsStructuralElement", "IfcRelConnectsStructuralActivity")


def _is(el, classes):
    return any(el.is_a(c) for c in classes)


def _whole(el):
    """The assembly an element is part of, or itself."""
    while (up_ := ue.get_aggregate(el)) is not None and up_.is_a("IfcElement"):
        el = up_
    return el


def _depth(el):
    """How many placements its own hangs on."""
    n, at = 0, el.ObjectPlacement
    while (at := getattr(at, "PlacementRelTo", None)) is not None:
        n += 1
    return n


class NewStorey:
    def __init__(self, ifc, name, like=None):
        self.ifc, self.new_name = ifc, name
        self.metres = uu.calculate_unit_scale(ifc)
        shapes = [e for c in ("IfcElement", "IfcSpace") for e in ifc.by_type(c) if e.Representation and not e.is_a("IfcFeatureElement")]
        self.mesh = meshes(shapes)
        self.box = {}
        for i, (v, tri) in self.mesh.items():
            if len(tri):  # an assembly is as big as its parts
                for k in {i, _whole(ifc.by_id(i)).id()}:
                    lo, hi = self.box.get(k, (v.min(0), v.max(0)))
                    self.box[k] = np.minimum(lo, v.min(0)), np.maximum(hi, v.max(0))
        self.storeys = sorted(ifc.by_type("IfcBuildingStorey"), key=self.level)
        if any((s.Name or "").strip().lower() == name.strip().lower() for s in self.storeys):
            raise ValueError(f"there is already a storey called '{name}'")
        walled = [s for s in self.storeys if self.walls(s)]
        if not walled:
            raise ValueError("no storey has walls to copy")
        self.like = like or walled[-1]
        if self.like not in walled:
            raise ValueError(f"'{self.like.Name}' has no walls to copy")
        if self.like != walled[-1]:
            raise ValueError(f"'{self.like.Name}' has '{walled[-1].Name}' above it: a new storey goes on top, so copy '{walled[-1].Name}' (leave `like` out)")
        self.z = self.level(self.like)
        self.top = self.wall_top(self.like)
        self.floors = [e for e in self.mine() if e.is_a("IfcSlab") and not self.roofish(e) and self.box[e.id()][0][2] < self.z + 500]
        if not self.floors:
            raise ValueError(f"'{self.like.Name}' has no floor slab to copy: the new storey would have no floor. Add a slab to it first")
        below = walled[-2] if len(walled) > 1 else None
        if below is not None:
            joint = self.z - self.wall_top(below)
            if joint < -TOL:
                raise ValueError(f"walls of '{below.Name}' run up past the level of '{self.like.Name}', so it isn't clear how high the new storey should start")
        else:
            joint = self.z - min(self.box[e.id()][0][2] for e in self.floors)
        self.by = self.top + joint - self.z
        self.sort()

    # ---- reading the building

    def level(self, storey):
        if storey.ObjectPlacement:
            return float(up.get_local_placement(storey.ObjectPlacement)[2, 3]) * self.metres * 1000
        return (storey.Elevation or 0.0) * self.metres * 1000

    def name(self, el):
        return f"'{el.Name or el.GlobalId}'"

    def mine(self, storey=None):
        """What belongs to a storey: whole assemblies, no doors and windows."""
        out = {}
        for i in self.box:
            e = self.ifc.by_id(i)
            if not getattr(e, "FillsVoids", ()) and _whole(e) == e and _storey(e) == (storey or self.like):
                out[i] = e
        return list(out.values())

    def walls(self, storey):
        return [e for e in self.mine(storey) if e.is_a("IfcWall") and self.box[e.id()][0][2] < self.level(storey) + 1000]

    def wall_top(self, storey):
        """How high the storey's walls go. ValueError for one with a sloping top."""
        tops = []
        for w in self.walls(storey):
            lo, hi = self.box[w.id()]
            if w.id() in self.mesh and storey == self.like:
                z = self.mesh[w.id()][0][:, 2]
                if ((z > (lo[2] + hi[2]) / 2) & (z < hi[2] - TOL)).any():
                    raise ValueError(f"the wall {self.name(w)} runs up into the roof, so its top isn't level: make it end at the height of the others first, "
                                     "with a wall of its own above it")
            tops.append(hi[2])
        return max(tops)

    def roofish(self, e):
        if e.is_a("IfcRoof") or e.is_a("IfcSlab") and ue.get_predefined_type(e) == "ROOF":
            return True
        return e.is_a("IfcSlab") and e.id() in self.mesh and tilted(*self.mesh[e.id()])

    def _slopes(self, e):
        return any(p.is_a("IfcSlab") and p.id() in self.mesh and tilted(*self.mesh[p.id()]) for p in (e, *ue.get_parts(e)))

    def sort(self):
        """What is copied, what goes up and what stays as it is."""
        self.copied, self.raised, self.left_out = [], [], []
        plate = self._plan(self.floors)
        higher = [s for s in self.storeys if self.level(s) > self.z + 1]
        for i in self.box:
            e = self.ifc.by_id(i)
            if getattr(e, "FillsVoids", ()) or _whole(e) != e:
                continue
            storey, (lo, hi) = _storey(e), self.box[i]
            above = lo[2] > self.top - TOL
            if storey in higher:
                self.raised.append(e)
            elif storey != self.like:
                container = ue.get_container(e)
                if not (container is not None and container.is_a("IfcSite")) and (above or (lo[2] + hi[2]) / 2 > self.top or self._slopes(e) and hi[2] > self.top):
                    self.raised.append(e)
                elif hi[2] > self.top + TOL and not (container is not None and container.is_a("IfcSite")):
                    self._leave(e, "it belongs to a lower storey and reaches up past the top storey's walls")
            elif above or self._slopes(e) and self.roofish(e) or _is(e, BARS) and (lo[2] + hi[2]) / 2 > self.top:
                self.raised.append(e)
            elif self.roofish(e) or e.is_a("IfcSlab") and lo[2] > self.z + 500 and self._plan([e]).area > 0.5 * plate.area:
                raise ValueError(f"the walls run up past the flat roof {self.name(e)} (a parapet), so it can't be told what goes up and what is copied: "
                                 "remove the parapet or the roof first and build it again afterwards")
            elif not _is(e, COPIED):
                self._leave(e, "stairs, furniture, equipment and the like aren't copied")
            elif hi[2] > self.top + TOL:
                raise ValueError(f"{self.name(e)} runs up into the roof past the walls: make it end at their height first")
            else:
                self.copied.append(e)

    def _leave(self, e, why):
        self.left_out.append({"guid": e.GlobalId, "name": e.Name or e.GlobalId, "class": e.is_a(), "why": why})

    def _plan(self, els):
        tris = [self.mesh[p.id()][0][self.mesh[p.id()][1]][:, :, :2] for e in els for p in (e, *ue.get_parts(e)) if p.id() in self.mesh]
        if not tris:
            return shapely.Polygon()
        t = np.concatenate(tris)
        a, b = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        return shapely.union_all(shapely.polygons(t[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1]), grid_size=0.01)

    def leads_outside(self, door, wall):
        """Only one side of it is closed in by walls. Where the walls don't close in a building at all: nothing but the open on one
        side, that is no floor to step onto, or no other wall however far one looks."""
        if wall.id() not in self.mesh or door.id() not in self.box:
            return False
        v, tri = self.mesh[wall.id()]
        c = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]])
        n = c[np.argmax(np.linalg.norm(c * (1, 1, 0), axis=1))][:2]
        n = n / np.linalg.norm(n)
        at, faces = np.mean(self.box[door.id()], axis=0)[:2], v[:, :2] @ n
        ring = self._plan(self.walls(self.like)).buffer(TOL, join_style="mitre")
        closed = shapely.union_all([shapely.Polygon(hole) for p in getattr(ring, "geoms", [ring]) for hole in p.interiors])
        rooms = [closed.covers(shapely.Point(at + n * (d - at @ n))) for d in (faces.max() + 2 * TOL, faces.min() - 2 * TOL)]
        if any(rooms):
            return not all(rooms)
        others = self._plan([w for w in self.walls(self.like) if w != wall])
        floor = self._plan(self.floors)
        for way, start in ((n, faces.max() - at @ n), (-n, at @ n - faces.min())):
            near = at + way * (start + 1)
            if not floor.covers(shapely.Point(at + way * (start + 500))) or not others.intersects(shapely.LineString([near, at + way * 1e6])):
                return True
        return False

    # ---- building

    def build(self):
        ifc, like = self.ifc, self.like
        self._raise([s for s in self.storeys if self.level(s) > self.z + 1])
        self.storey = api.root.create_entity(ifc, ifc_class="IfcBuildingStorey", name=self.new_name)
        api.aggregate.assign_object(ifc, relating_object=ue.get_aggregate(like), products=[self.storey])
        if like.ObjectPlacement:
            self._put(self.storey, self._where(like))
        self.storey.Elevation = float((self.level(like) + self.by) / 1000 / self.metres)
        self.pairs, self.memo = {}, {}
        for e in self.copied:
            self._copy_whole(e)
        by_id = {o.id(): n for o, n in self.pairs.items()}
        for rel in ifc.by_type("IfcRelConnectsPathElements"):
            a, b = rel.RelatingElement.id(), rel.RelatedElement.id()
            if a in by_id and b in by_id:
                new = ue.copy(ifc, rel)
                new.RelatingElement, new.RelatedElement = by_id[a], by_id[b]
        for e in self.raised:
            if _storey(e) == like:  # with the windows in it, which belong to a storey themselves
                inside = [x for x in ue.get_decomposition(e) if x.is_a("IfcElement") and ue.get_container(x, should_get_direct=True) == like]
                api.spatial.assign_container(ifc, relating_structure=self.storey, products=[e, *inside])
        return self.storey

    def _where(self, el):
        """Its place in the model, metres, one storey up."""
        m = np.array(up.get_local_placement(el.ObjectPlacement), float)
        m[:3, 3] *= self.metres
        m[2, 3] += self.by / 1000
        return m

    def _put(self, el, m):
        api.geometry.edit_object_placement(self.ifc, product=el, matrix=m, is_si=True)

    def _raise(self, storeys):
        goes = {x.id(): x for e in self.raised for x in (e, *ue.get_decomposition(e))} | {s.id(): s for s in storeys}
        to = [(x, self._where(x)) for x in goes.values() if getattr(x, "ObjectPlacement", None)]
        for s in storeys:
            if s.Elevation is not None:
                s.Elevation = float(s.Elevation + self.by / 1000 / self.metres)
        for x, m in sorted(to, key=lambda p: _depth(p[0])):  # what hangs on another goes along with it: that one first, then its own place
            self._put(x, m)

    def _copy_whole(self, old, whole=None):
        new = self._copy(old)
        if whole is not None:
            api.aggregate.assign_object(self.ifc, relating_object=whole, products=[new])
        elif old.is_a("IfcSpace"):
            api.aggregate.assign_object(self.ifc, relating_object=self.storey, products=[new])
        else:
            api.spatial.assign_container(self.ifc, relating_structure=self.storey, products=[new])
        self._place(old, new)
        for part in ue.get_parts(old):
            self._copy_whole(part, new)
        for rel in getattr(old, "HasOpenings", ()):
            self._copy_opening(rel.RelatedOpeningElement, old, new)
        if new.is_a("IfcSlab") and ue.get_predefined_type(new) == "BASESLAB":
            new.PredefinedType = "FLOOR"
        return new

    def _copy_opening(self, old, host, new_host):
        fills = [r.RelatedBuildingElement for r in old.HasFillings]
        doors = [d for d in fills if d.is_a("IfcDoor") and self.leads_outside(d, host)]
        for d in doors:
            self._leave(d, "it leads outside, and there is nothing to step onto up there")
        if doors:
            return
        new = self._copy(old)
        new.VoidsElements[0].RelatingBuildingElement = new_host
        self._place(old, new)
        for f in fills:
            c = self._copy(f)
            api.feature.add_filling(self.ifc, opening=new, element=c)
            if ue.get_container(f, should_get_direct=True) is not None:
                api.spatial.assign_container(self.ifc, relating_structure=self.storey, products=[c])
            self._place(f, c)

    def _place(self, old, new):
        if old.ObjectPlacement:
            self._put(new, self._where(old))

    def _copy(self, old):
        """One product with its type, material, properties and look. Its place comes later."""
        ifc = self.ifc
        el = api.root.copy_class(ifc, product=old)
        for rel in list(getattr(el, "HasOpenings", ())):
            api.feature.remove_feature(ifc, feature=rel.RelatedOpeningElement)
        untie(ifc, el)
        say_inside(ifc, el)
        own_history(ifc, el, old)
        el.Name = self._called(old)
        if hasattr(el, "Tag"):
            el.Tag = None  # the other program's number of the old one
        if old.Representation:
            el.Representation = self._deep(old.Representation)
        self.pairs[old] = el
        return el

    def _called(self, old):
        here, name = (self.like.Name or "").strip(), old.Name or ""
        if here and re.search(rf"\b{re.escape(here)}\b", name):
            return re.sub(rf"\b{re.escape(here)}\b", lambda _: self.new_name, name)
        return f"{name} {self.new_name}".strip()

    def _deep(self, e):
        """Its shape again, item by item, with colours and layers, so that changing one storey leaves the other alone."""
        if isinstance(e, tuple):
            return tuple(self._deep(x) for x in e)
        if not hasattr(e, "is_a") or not e.id() or _is(e, SHARED):
            return e
        if e.id() in self.memo:
            return self.memo[e.id()]
        ifc = self.ifc
        new = self.memo[e.id()] = ifc.create_entity(e.is_a())
        for i, value in enumerate(e):
            if value is not None:
                try:
                    new[i] = self._deep(value)
                except TypeError:  # derived in this class
                    pass
        for styled in getattr(e, "StyledByItem", ()):
            ifc.createIfcStyledItem(new, styled.Styles, styled.Name)
        for layer in ifc.get_inverse(e) if e.is_a("IfcRepresentation") or e.is_a("IfcRepresentationItem") else ():
            if layer.is_a("IfcPresentationLayerAssignment"):
                layer.AssignedItems = [*layer.AssignedItems, new]
        return new


def untie(ifc, el):
    """A copy without what tied the old one to its neighbours."""
    for rel in list(ifc.get_inverse(el)):
        if _is(rel, BETWEEN):
            many = next((k for k, v in rel.get_info().items() if isinstance(v, tuple) and el in v), None)
            if many and len(rel.get_info()[many]) > 1:
                setattr(rel, many, [x for x in getattr(rel, many) if x != el])
            else:
                ifc.remove(rel)


def say_inside(ifc, el):
    """IFC2X3 wants to know of every room whether it is inside; other programs often leave that out."""
    if ifc.schema == "IFC2X3" and el.is_a("IfcSpace") and el.InteriorOrExteriorSpace is None:
        el.InteriorOrExteriorSpace = "INTERNAL"


def own_history(ifc, el, old):
    """A copied property set brings a copy of who made it, down to the program: use the one there is."""
    for rel in getattr(el, "IsDefinedBy", ()):
        made = rel.RelatingPropertyDefinition if rel.is_a("IfcRelDefinesByProperties") else None
        if made is not None and made.OwnerHistory and made.OwnerHistory != old.OwnerHistory:
            copy, made.OwnerHistory = made.OwnerHistory, old.OwnerHistory
            if not ifc.get_total_inverses(copy):
                ue.remove_deep2(ifc, copy)


def add_storey(ifc, res, body, f, made=None):
    new = NewStorey(ifc, f["name"], res.element(f["like"]) if "like" in f else None)
    storey = new.build()
    if made is not None:
        made.update(by=new.by, storey=storey, pairs={o.GlobalId: n.GlobalId for o, n in new.pairs.items()}, left_out=new.left_out,
                    raised=[e.GlobalId for e in new.raised])
    return storey
