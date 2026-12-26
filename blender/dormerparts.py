"""Dormers and roof windows written as IFC: the hole in the sloping slab, the walls, the window and the small roof over it. dormers.py says
where each piece goes; dormercheck.py measures the result."""
import numpy as np
import shapely

import dormers
import elements
from elements import api, num, ue
from moves import meshes, tilted
from storeys import own_history


def _corners(rows):
    """[(u, n, z)] -> array."""
    return np.array(rows, float)


PARTS = {}  # GlobalId of a dormer's front wall, or of a roof window -> the GlobalIds of what was made with it, for the verifier


class Face:
    """The sloping slab over (or under) a point on plan, in dormers.py's axes: u along its eaves, n down its slope, z up, all from the model's origin."""

    def __init__(self, ifc, host, at):
        slabs = [e for e in (ue.get_parts(host) or [host]) if e.is_a("IfcSlab") and e.Representation]
        spot, found = shapely.Point(at), []
        for e, (v, t) in ((e, m) for e in slabs for m in [meshes([e])[e.id()]]):
            if tilted(v, t) and shapely.union_all(shapely.polygons(self._up(v, t)[0][:, :, :2])).buffer(0.5).contains(spot):
                found.append((e, v, t))
        if not found:
            raise ValueError(f"there is no sloping slab of {host.Name or host.is_a()} at at_mm ({at[0]:.0f}, {at[1]:.0f}): give a point on the slope, seen from above")
        if len(found) > 1:
            raise ValueError(f"the roof is in layers there ({', '.join(e.Name or e.is_a() for e, _, _ in found)}), which this step can't cut")
        self.slab, v, t = found[0]
        faces, way = self._up(v, t)
        flat = np.hypot(way[0], way[1])
        self.n, self.slope = way[:2] / flat, float(flat / way[2])
        self.u = np.array([-self.n[1], self.n[0]])
        q = self.turn(v)
        level = q[:, 2] + q[:, 1] * self.slope
        layers = np.unique(np.round(level, 0))
        if np.ptp(level) < 1 or any(min(abs(x - layers[0]), abs(x - layers[-1])) > 1.5 for x in layers):
            raise ValueError(f"{self.slab.Name or 'the slab'} isn't one flat sheet of the same thickness, so this step can't put a dormer or a window in it")
        rims = shapely.union_all(shapely.polygons(self.turn(faces.reshape(-1, 3)).reshape(-1, 3, 3)[:, :, :2]), grid_size=0.01)
        self.main = {"ring": list(rims.exterior.coords)[:-1], "z0": float(level.min()), "slope": self.slope, "deep": float(np.ptp(level))}
        self.at = tuple(float(x) for x in self.turn(np.array([[*at, 0.0]]))[0, :2])

    @staticmethod
    def _up(v, t):
        c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        size = np.linalg.norm(c, axis=1)
        up = c[:, 2] > 0.02 * np.maximum(size, 1e-9)
        big = np.argmax(np.where(up, size, 0))
        return v[t[up]], c[big] / size[big]

    def turn(self, v):
        return np.column_stack([v[:, :2] @ self.u, v[:, :2] @ self.n, v[:, 2]])

    def world(self, u, n, z=0.0):
        return np.array([*(u * self.u + n * self.n), z])

    def taken(self):
        """What is in the slab already: {name: plan}, the holes and the roofs of the dormers over it."""
        out, ring = {}, shapely.Polygon(self.main["ring"])
        for rel in self.slab.HasOpenings:
            op = rel.RelatedOpeningElement
            if op.Representation:
                v, t = meshes([op])[op.id()]
                name = next((r.RelatedBuildingElement.Name for r in op.HasFillings), None) or (op.Name or "a hole").removeprefix("Opening ")
                out[name] = shapely.union_all(shapely.polygons(self.turn(v)[t][:, :, :2])).convex_hull
        roof = ue.get_aggregate(self.slab)
        for e in (ue.get_parts(roof) if roof else []):
            if e != self.slab and e.is_a("IfcSlab") and e.Representation:
                v, t = meshes([e])[e.id()]
                over = shapely.union_all(shapely.polygons(self.turn(v)[t][:, :, :2]), grid_size=0.01)
                if over.intersection(ring).area > 1e4:
                    name = (e.Name or "another roof").split(" roof")[0]
                    out[name] = shapely.union_all([over, *([out[name]] if name in out else [])])
        return out


def _slab(ifc, face, body, name, corners):
    """A sloping slab like the one the dormer stands in, over these corners of its underside."""
    main = face.slab
    el = api.root.copy_class(ifc, product=main)
    for rel in list(el.HasOpenings):
        api.feature.remove_feature(ifc, feature=rel.RelatedOpeningElement)
    own_history(ifc, el, main)
    el.Name, el.Tag = name, None
    pts = np.array([face.world(*c) for c in corners])
    way = np.cross(pts, np.roll(pts, -1, axis=0)).sum(0)
    if way[2] < 0:
        pts, way = pts[::-1], -way
    way /= np.linalg.norm(way)
    ex = (pts[1] - pts[0]) / np.linalg.norm(pts[1] - pts[0])
    ey = np.cross(way, ex)
    place = elements.world_si(ifc, main)
    turn, at = place[:3, :3], place[:3, 3] * 1000
    solid = elements.extruded(ifc, [((q - pts[0]) @ ex, (q - pts[0]) @ ey) for q in pts], face.main["deep"], origin=turn.T @ (pts[0] - at),
                              axis=turn.T @ way, ref=turn.T @ ex, direction=(ex[2], ey[2], way[2]))
    old = next(r for r in main.Representation.Representations if r.RepresentationIdentifier in ("Body", None))
    for styled in (s for i in old.Items for s in i.StyledByItem):
        ifc.createIfcStyledItem(solid, styled.Styles, styled.Name)
        break
    el.Representation = ifc.createIfcProductDefinitionShape(None, None, [ifc.createIfcShapeRepresentation(old.ContextOfItems, old.RepresentationIdentifier, "SweptSolid", [solid])])
    return el


def _wall(ifc, body, storey, name, at, along, rep):
    """A wall whose own x axis runs `along` on plan from `at` (world mm), y across it to its left."""
    el = api.root.create_entity(ifc, ifc_class="IfcWall", name=name)
    elements.contain(ifc, storey, el)
    m = np.eye(4)
    m[:2, 0], m[:2, 1], m[:3, 3] = along, (-along[1], along[0]), np.array(at) / 1000
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    return el


def _host(ifc, res, f):
    host = res.element(f["host"])
    face = Face(ifc, host, tuple(num(res, c) for c in f["at_mm"]))
    storey = ue.get_container(face.slab) or ue.get_container(ue.get_aggregate(face.slab) or face.slab)
    if storey is None:
        raise ValueError(f"{face.slab.Name or 'the roof'} is not in a storey, so there is nowhere to put the window")
    return face, storey


def _cut(ifc, slab, name, matrix, rep):
    op = api.root.create_entity(ifc, ifc_class="IfcOpeningElement", name=f"Opening {name}")
    api.geometry.edit_object_placement(ifc, product=op, is_si=True, matrix=matrix)
    api.geometry.assign_representation(ifc, product=op, representation=rep)
    api.feature.add_feature(ifc, feature=op, element=slab)
    return op


def dormer(ifc, res, body, f):
    """A dormer in a sloping slab: at_mm is the middle of its front's outer face on plan. Returns its front wall."""
    n = lambda k, default: num(res, f[k]) if k in f else default  # noqa: E731
    try:
        face, storey = _host(ifc, res, f)
        wide, glass, wall = num(res, f["width_mm"]), (num(res, f["window_width_mm"]), num(res, f["window_height_mm"])), n("wall_mm", 150)
        d = dormers.layout(face.main, f.get("shape", "gable"), wide, face.at, glass, n("sill_mm", 150), n("head_mm", 100), wall, n("overhang_mm", 150),
                           float(np.tan(np.radians(num(res, f["pitch_deg"])))) if "pitch_deg" in f else None, face.taken())
    except ValueError as exc:
        raise ValueError(f"dormer '{f['name']}': {exc}") from None
    name, foot, z0, s, deep = f["name"], d["foot"], face.main["z0"], face.slope, face.main["deep"]
    made = {"slab": face.slab.GlobalId, "roofs": []}
    for p in d["planes"]:
        plane = _slab(ifc, face, body, f"{name} roof" + ("" if p["side"] == "shed" else f" {p['side']}"), p["corners"])
        made["roofs"].append(plane.GlobalId)
    ns = [q[1] for q in d["hole"]]
    low, high = z0 - max(ns) * s - elements.OPENING_PAD_MM, z0 - min(ns) * s + deep + elements.OPENING_PAD_MM
    made["hole"] = _cut(ifc, face.slab, name, elements.matrix_mm([0, 0, low]), elements.extrusion(ifc, body, [face.world(*q)[:2] for q in d["hole"]], high - low)).GlobalId
    if len(d["planes"]) == 2:
        rep = elements.extrusion(ifc, body, [(0, 0), (wide, 0), *((x, z - foot) for x, z in reversed(d["top"]))], wall, origin=(0, wall, 0), axis=(0, -1, 0))
    else:  # its top follows the roof over it, so the profile is a side view
        rep = elements.extrusion(ifc, body, [(0, 0), (wall, 0), (wall, d["head_inside"] - foot), (0, d["eaves"] - foot)], wide, axis=(1, 0, 0), ref=(0, 1, 0))
    front = _wall(ifc, body, storey, f"{name} front", face.world(d["a"], d["front"], foot), face.u, rep)
    tail = d["side"][0][0]
    for side, at, way in (("left", face.world(d["a"], tail, foot), 1), ("right", face.world(d["b"], d["inner"], foot), -1)):
        ring = [((x - tail) if way > 0 else (d["inner"] - x), z - foot) for x, z in d["side"]]
        made[side] = _wall(ifc, body, storey, f"{name} {side} side", at, way * face.n, elements.extrusion(ifc, body, ring, wall, origin=(0, wall, 0), axis=(0, -1, 0))).GlobalId
    window = elements.opening(ifc, _Known(res, front), body, {
        "name": f"{name} window", "host": front, "offset_mm": d["window"]["offset"], "sill_mm": d["window"]["sill"], "width_mm": glass[0], "height_mm": glass[1],
        "fill": {"ifc_class": "IfcWindow", "name": f"{name} window"}})
    PARTS[front.GlobalId] = {**made, "window": window.GlobalId}
    return front


class _Known:
    """The job's resolver, for a step whose host is an element that has no alias."""

    def __init__(self, res, el):
        self.res, self.el = res, el

    def element(self, _):
        return self.el

    def __getattr__(self, name):
        return getattr(self.res, name)


def roof_window(ifc, res, body, f):
    """A window that lies in the slope: at_mm is its middle on plan, height_mm runs up the slope. Returns the window."""
    try:
        face, storey = _host(ifc, res, f)
        wide, tall = num(res, f["width_mm"]), num(res, f["height_mm"])
        w = dormers.in_slope(face.main, wide, tall, face.at, face.taken())
    except ValueError as exc:
        raise ValueError(f"roof_window '{f['name']}': {exc}") from None
    c = np.array([face.world(*p) for p in w["corners"]])
    m, pad = np.eye(4), elements.OPENING_PAD_MM
    m[:3, 0], m[:3, 1] = (c[1] - c[0]) / wide, (c[3] - c[0]) / tall
    m[:3, 2] = np.cross(m[:3, 0], m[:3, 1])
    m[:3, 3] = c[0] / 1000
    ring = [(0, 0), (wide, 0), (wide, tall), (0, tall)]
    op = _cut(ifc, face.slab, f["name"], m, elements.extrusion(ifc, body, ring, w["thick"] + 2 * pad, origin=(0, 0, -w["thick"] - pad)))
    el = api.root.create_entity(ifc, ifc_class="IfcWindow", name=f["name"])
    if hasattr(el, "PredefinedType"):
        el.PredefinedType = "SKYLIGHT"
    elements.contain(ifc, storey, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    thick = min(100.0, w["thick"])
    api.geometry.assign_representation(ifc, product=el, representation=elements.extrusion(ifc, body, ring, thick, origin=(0, 0, -thick)))
    el.OverallWidth, el.OverallHeight = elements.model_units(ifc, wide), elements.model_units(ifc, tall)
    api.feature.add_filling(ifc, opening=op, element=el)
    PARTS[el.GlobalId] = {"slab": face.slab.GlobalId, "hole": op.GlobalId}
    return el
