"""One-step building elements for the worker: wall, slab, opening (optionally filled by a door or window, and a door
optionally with a swing), slab_opening, column, beam, stair, railing and roof.

Each replaces the 4-6 raw `api` features a job needed before. Job numbers are mm; positions are absolute in the
model's XY with heights relative to the container storey. Works in mm or metre models and in IFC2X3 or IFC4.
"""
import math

import numpy as np
import ifcopenshell
import ifcopenshell.api as api
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.type
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

import framing
import railings
import ramps
import shapes
from common import matrix_mm

OPENING_PAD_MM = 50  # an opening sticks out this far on both faces so it cuts cleanly
SWINGS = ("SINGLE_SWING_LEFT", "SINGLE_SWING_RIGHT")  # the operation types ifcopenshell.draw draws a swing for


def num(res, v):
    return float(res.value(v))


def world_si(ifc, product):
    """Product's world placement as a 4x4 matrix in SI metres."""
    if product.ObjectPlacement is None:
        return np.eye(4)
    m = np.array(up.get_local_placement(product.ObjectPlacement), dtype=float)
    m[:3, 3] *= uu.calculate_unit_scale(ifc)
    return m


def model_units(ifc, mm):
    """mm -> the model's length unit (for attributes such as OverallWidth)."""
    return mm * 0.001 / uu.calculate_unit_scale(ifc)


def declare_radians(ifc):
    """Say what angles are in, for a model that doesn't: IfcOpenShell sweeps a solid backwards when no unit is given."""
    if uu.get_project_unit(ifc, "PLANEANGLEUNIT") is None:
        given = ifc.by_type("IfcProject")[0].UnitsInContext
        given.Units = [*given.Units, ifc.createIfcSIUnit(None, "PLANEANGLEUNIT", None, "RADIAN")]


def contain(ifc, container, el):
    if container.is_a("IfcSpatialStructureElement") or container.is_a("IfcSpatialElement"):
        api.spatial.assign_container(ifc, relating_structure=container, products=[el])
    else:
        raise ValueError(f"container must be a storey/building/site/space, not {container.is_a()}")


def wall(ifc, res, body, f):
    """Wall along start_mm -> end_mm. align: which side of that line the wall body lies on, looking from start to
    end ("center" default, "left", "right"). base_mm lifts the wall above the storey. through_mm bends it: the line is
    then the arc through that point."""
    if "through_mm" in f:
        return curved_wall(ifc, res, body, f)
    (x0, y0), (x1, y1) = ([num(res, c) for c in f["start_mm"]], [num(res, c) for c in f["end_mm"]])
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1:
        raise ValueError(f"wall '{f['name']}': start and end are {length:.2f} mm apart")
    t, h = num(res, f["thickness_mm"]), num(res, f["height_mm"])
    if t <= 0 or h <= 0:
        raise ValueError(f"wall '{f['name']}': thickness and height must be positive")
    container = res.element(f["container"])
    shift = {"center": -t / 2, "left": 0.0, "right": -t}[f.get("align", "center")]
    nx, ny = -(y1 - y0) / length, (x1 - x0) / length  # left normal = the wall's local +Y (thickness side)
    z = world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))
    el = api.root.create_entity(ifc, ifc_class=f.get("ifc_class", "IfcWall"), name=f["name"])
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=matrix_mm(
        [x0 + nx * shift, y0 + ny * shift, z], math.degrees(math.atan2(y1 - y0, x1 - x0))))
    rep = api.geometry.add_wall_representation(ifc, context=body, length=length / 1000, height=h / 1000, thickness=t / 1000)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    return el


def curved_wall(ifc, res, body, f):
    """A wall along an arc. Its placement is at the start of its line, local X along the wall there; the profile is two
    true arcs, so the curve stays exact in the IFC."""
    start, through, end = ([num(res, c) for c in f[k]] for k in ("start_mm", "through_mm", "end_mm"))
    t, h = num(res, f["thickness_mm"]), num(res, f["height_mm"])
    if t <= 0 or h <= 0:
        raise ValueError(f"wall '{f['name']}': thickness and height must be positive")
    try:
        a = shapes.curved_wall(start, through, end, t, f.get("align", "center"))
    except ValueError as exc:
        raise ValueError(f"wall '{f['name']}': {exc}") from None
    container = res.element(f["container"])
    z = world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))
    way = 1 if a["sweep"] > 0 else -1
    el = api.root.create_entity(ifc, ifc_class=f.get("ifc_class", "IfcWall"), name=f["name"])
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=matrix_mm(
        [*start, z], math.degrees(a["start_angle"]) + way * 90))
    u = lambda v: float(model_units(ifc, v))  # noqa: E731
    first, last = -way * math.pi / 2, -way * math.pi / 2 + a["sweep"]  # seen from the centre, in the wall's own axes
    inner, outer = sorted((a["r_left"], a["r_right"]))
    centre = (0.0, way * a["radius"])
    at = lambda r, ang: (centre[0] + r * math.cos(ang), centre[1] + r * math.sin(ang))  # noqa: E731
    low, high = min(first, last), max(first, last)

    def arc(r, forward):
        circle = ifc.createIfcCircle(ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint([u(v) for v in centre])), u(r))
        ends = [(ifc.createIfcCartesianPoint([u(v) for v in at(r, ang)]),) for ang in (low, high)]
        curve = ifc.createIfcTrimmedCurve(circle, ends[0], ends[1], True, "CARTESIAN")
        return ifc.createIfcCompositeCurveSegment("CONTINUOUS", forward, curve)

    def line(p, q):
        curve = ifc.createIfcPolyline([ifc.createIfcCartesianPoint([u(v) for v in r]) for r in (p, q)])
        return ifc.createIfcCompositeCurveSegment("CONTINUOUS", True, curve)
    outline = ifc.createIfcCompositeCurve([arc(outer, True), line(at(outer, high), at(inner, high)),
                                           arc(inner, False), line(at(inner, low), at(outer, low))], False)
    origin = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint((0.0, 0.0, 0.0)))
    solid = ifc.createIfcExtrudedAreaSolid(ifc.createIfcArbitraryClosedProfileDef("AREA", None, outline), origin,
                                           ifc.createIfcDirection((0.0, 0.0, 1.0)), u(h))
    api.geometry.assign_representation(ifc, product=el, representation=ifc.createIfcShapeRepresentation(
        body, body.ContextIdentifier, "SweptSolid", [solid]))
    return el


def curve_of(ifc, host):
    """A wall that curved_wall() made, read back (mm, in its own axes): the line starts at the origin along +X and bends
    around (0, centre_y). None for any other element."""
    reps = host.Representation.Representations if host.Representation else ()
    body = next((r for r in reps if r.RepresentationIdentifier == "Body"), None)
    solid = body.Items[0] if body and len(body.Items) == 1 and body.Items[0].is_a("IfcExtrudedAreaSolid") else None
    outline = getattr(solid.SweptArea, "OuterCurve", None) if solid else None
    if outline is None or not outline.is_a("IfcCompositeCurve") or len(outline.Segments) != 4:
        return None
    arcs = [s.ParentCurve for s in outline.Segments if s.ParentCurve.is_a("IfcTrimmedCurve") and s.ParentCurve.BasisCurve.is_a("IfcCircle")]
    if len(arcs) != 2:
        return None
    mm = uu.calculate_unit_scale(ifc) * 1000
    (cx, cy), other = ([float(c) * mm for c in a.BasisCurve.Position.Location.Coordinates] for a in arcs)
    if math.dist((cx, cy), other) > 0.01 or abs(cx) > 0.01 or abs(cy) < 1:
        return None
    ends = [np.array(t[0].Coordinates, float) * mm - (cx, cy) for t in (arcs[0].Trim1, arcs[0].Trim2)]
    turn = (math.atan2(*ends[1][::-1]) - math.atan2(*ends[0][::-1])) % (2 * math.pi)
    inner, outer = sorted(a.BasisCurve.Radius * mm for a in arcs)
    return {"centre_y": cy, "radius": abs(cy), "inner": inner, "outer": outer, "length": abs(cy) * turn, "height": solid.Depth * mm}


def curved_quantities(ifc, host):
    """A curved wall's length along the middle of its thickness, its thickness and height in SI (None for other walls):
    the quantity rules measure a wall's bounding box."""
    c = curve_of(ifc, host)
    if c is None:
        return None
    return {"length": c["length"] / c["radius"] * (c["inner"] + c["outer"]) / 2000, "thickness": (c["outer"] - c["inner"]) / 1000,
            "height": c["height"] / 1000}


def slab(ifc, res, body, f):
    """Slab from an XY outline (mm), depth_mm thick, its top at top_mm above the storey (default 0)."""
    outline = [[num(res, c) for c in p] for p in f["outline_mm"]]
    if len(outline) > 3 and outline[0] == outline[-1]:
        outline = outline[:-1]
    area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1]))
    if abs(area2) < 1:
        raise ValueError(f"slab '{f['name']}': outline has no area")
    if area2 < 0:
        outline.reverse()  # keep it counter-clockwise so the extrusion faces up
    depth = num(res, f["depth_mm"])
    container = res.element(f["container"])
    z = world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("top_mm", 0)) - depth
    el = api.root.create_entity(ifc, ifc_class=f.get("ifc_class", "IfcSlab"), name=f["name"],
                                predefined_type=f.get("predefined_type", "FLOOR"))
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, matrix=matrix_mm([0, 0, z]), is_si=True)
    rep = api.geometry.add_slab_representation(ifc, context=body, depth=depth / 1000,
                                               polyline=[(x / 1000, y / 1000) for x, y in outline])
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    return el


def host_extent(host):
    """Host's own geometry in its local axes (SI metres): (min xyz, max xyz). Works for walls from any tool."""
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", False)
    v = np.array(ifcopenshell.geom.create_shape(s, host).geometry.verts).reshape(-1, 3)
    return v.min(0), v.max(0)


def opening(ifc, res, body, f):
    """Rectangular opening in a wall: offset_mm along the wall from its start, sill_mm above its base, through its
    whole thickness. fill: {"ifc_class": "IfcDoor"|"IfcWindow", ...} adds the door/window. Returns the fill (or
    the opening when there is none). In a curved wall offset_mm runs along its line and the opening is a straight box,
    square to the wall in its middle."""
    host = res.element(f["host"])
    along, sill = num(res, f["offset_mm"]), num(res, f.get("sill_mm", 0))
    width, height = num(res, f["width_mm"]), num(res, f["height_mm"])
    lo, hi = host_extent(host)
    lo_mm, hi_mm = lo * 1000, hi * 1000
    curve = curve_of(ifc, host)
    if curve:  # below, x runs along the wall's line and y across it, 0 on the line and positive to the left
        way = 1 if curve["centre_y"] > 0 else -1
        faces = sorted(way * (curve["radius"] - r) for r in (curve["inner"], curve["outer"]))
        lo_mm, hi_mm = np.array([0, faces[0], lo_mm[2]]), np.array([curve["length"], faces[1], hi_mm[2]])
    if along < lo_mm[0] - 0.5 or along + width > hi_mm[0] + 0.5:
        raise ValueError(f"opening '{f['name']}' runs {along:.0f}-{along + width:.0f} mm along the host, "
                         f"which is {lo_mm[0]:.0f}-{hi_mm[0]:.0f} mm long")
    if sill < lo_mm[2] - 0.5 or sill + height > hi_mm[2] + 0.5:
        raise ValueError(f"opening '{f['name']}' spans {sill:.0f}-{sill + height:.0f} mm high, "
                         f"the host {lo_mm[2]:.0f}-{hi_mm[2]:.0f} mm")
    host_m, pad = world_si(ifc, host), OPENING_PAD_MM
    if curve:
        if width / 2 >= curve["inner"]:
            raise ValueError(f"opening '{f['name']}' is too wide for its curved wall (inner radius {curve['inner']:.0f} mm)")
        turn = way * (along + width / 2) / curve["radius"]
        middle = matrix_mm([curve["radius"] * math.sin(abs(turn)), way * curve["radius"] * (1 - math.cos(turn)), 0], math.degrees(turn))
        host_m = host_m @ middle @ matrix_mm([-along - width / 2, 0, 0])
        bend = curve["inner"] - math.sqrt(curve["inner"] ** 2 - width ** 2 / 4)  # the faces curve away from a straight box
        pad += bend
    op = api.root.create_entity(ifc, ifc_class="IfcOpeningElement", name=f"Opening {f['name']}")
    api.geometry.edit_object_placement(ifc, product=op, is_si=True,
                                       matrix=host_m @ matrix_mm([along, lo_mm[1] - pad, sill]))
    rep = api.geometry.add_wall_representation(ifc, context=body, length=width / 1000, height=height / 1000,
                                               thickness=(hi_mm[1] - lo_mm[1] + 2 * pad) / 1000)
    api.geometry.assign_representation(ifc, product=op, representation=rep)
    api.feature.add_feature(ifc, feature=op, element=host)
    fill = f.get("fill")
    if not fill:
        return op
    el = api.root.create_entity(ifc, ifc_class=fill["ifc_class"], name=fill.get("name", f["name"]))
    container = ue.get_container(host)
    if container is None:
        raise ValueError(f"host of opening '{f['name']}' is not in a storey, so the {fill['ifc_class']} has nowhere to go")
    contain(ifc, container, el)
    if fill.get("operation_type"):
        swing_door(ifc, body, el, host_m, along, sill, width, height, lo_mm[1], hi_mm[1], fill)
        api.feature.add_filling(ifc, opening=op, element=el)
        return el
    ft = num(res, fill.get("thickness_mm", 60))
    mid = (lo_mm[1] + hi_mm[1]) / 2
    api.geometry.edit_object_placement(ifc, product=el, is_si=True,
                                       matrix=host_m @ matrix_mm([along, mid - ft / 2, sill]))
    rep = api.geometry.add_wall_representation(ifc, context=body, length=width / 1000, height=height / 1000, thickness=ft / 1000)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    el.OverallWidth, el.OverallHeight = model_units(ifc, width), model_units(ifc, height)
    api.feature.add_filling(ifc, opening=op, element=el)
    return el


def door_type(ifc, operation_type):
    """One door type per operation type, reused: ifcopenshell.draw reads the swing from the type, not the door."""
    cls = "IfcDoorStyle" if ifc.schema == "IFC2X3" else "IfcDoorType"
    name = f"Door {operation_type}"
    for t in ifc.by_type(cls):
        if t.Name == name and t.OperationType == operation_type:
            return t
    t = api.root.create_entity(ifc, ifc_class=cls, name=name)
    t.OperationType = operation_type
    if cls == "IfcDoorStyle":  # IFC2X3 requires these
        t.ConstructionType, t.ParameterTakesPrecedence, t.Sizeable = "NOTDEFINED", False, False
    else:
        t.PredefinedType = "DOOR"
    return t


def door_shape(ifc, body, op_type, width, height, depth):
    """Lining as deep as the wall, panel flush with the face it opens towards (local +Y), no casings, so it is exactly this wide."""
    u = lambda v: model_units(ifc, v)  # noqa: E731  mm -> the model's unit, as add_door_representation expects
    return api.geometry.add_door_representation(
        ifc, context=body, overall_width=u(width), overall_height=u(height), operation_type=op_type,
        lining_properties={"LiningDepth": u(depth), "CasingThickness": 0.0, "ThresholdDepth": u(depth),
                           "LiningToPanelOffsetY": u(max(depth - 35.0, 0.0))},
        panel_properties={"PanelDepth": u(min(35.0, depth))})


def swing_door(ifc, body, el, host_m, along, sill, width, height, y_lo, y_hi, fill):
    """A door shaped by door_shape and typed with its operation type.
    opens_to: the side of the wall, looking from its start to its end, the door swings into. The door's local +Y
    points that way, and SINGLE_SWING_LEFT/RIGHT put the hinge on the left/right looking along local +Y (IFC)."""
    op_type = fill["operation_type"]
    if op_type not in SWINGS:
        raise ValueError(f"door '{el.Name}': operation_type {op_type!r} is not one of {', '.join(SWINGS)}")
    if el.is_a() != "IfcDoor":
        raise ValueError(f"'{el.Name}': operation_type is for doors, not {el.is_a()}")
    rep = door_shape(ifc, body, op_type, width, height, y_hi - y_lo)
    if fill.get("opens_to", "left") == "left":
        local = matrix_mm([along, y_lo, sill])
    else:  # turned half a turn: local +Y now points to the wall's right side
        local = matrix_mm([along + width, y_hi, sill], 180.0)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=host_m @ local)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    el.OverallWidth, el.OverallHeight = model_units(ifc, width), model_units(ifc, height)
    if hasattr(el, "OperationType"):  # IFC4+: the occurrence says it too
        el.PredefinedType, el.OperationType = "DOOR", op_type
    api.type.assign_type(ifc, related_objects=[el], relating_type=door_type(ifc, op_type))


def extruded(ifc, outline, depth, origin=(0, 0, 0), axis=(0, 0, 1), ref=(1, 0, 0), direction=(0, 0, 1)):
    """A solid: an outline (mm, in the plane through origin with normal axis and x axis ref) extruded by depth (mm)
    along direction (in that plane's own axes)."""
    u = lambda v: float(model_units(ifc, v))  # noqa: E731
    points = [ifc.createIfcCartesianPoint((u(x), u(y))) for x, y in outline]
    profile = ifc.createIfcArbitraryClosedProfileDef("AREA", None, ifc.createIfcPolyline([*points, points[0]]))
    position = ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint([u(v) for v in origin]),
                                             ifc.createIfcDirection([float(v) for v in axis]),
                                             ifc.createIfcDirection([float(v) for v in ref]))
    return ifc.createIfcExtrudedAreaSolid(profile, position, ifc.createIfcDirection([float(v) for v in direction]), u(depth))


def extrusion(ifc, body, *outline_and_depth, **placed):
    """Body representation of one extruded() solid."""
    return ifc.createIfcShapeRepresentation(body, body.ContextIdentifier, "SweptSolid", [extruded(ifc, *outline_and_depth, **placed)])


def part_of(ifc, whole, ifc_class, name, matrix, rep, **kw):
    """A part with geometry inside an assembly-like element (a stair's flight, a roof's slab)."""
    el = api.root.create_entity(ifc, ifc_class=ifc_class, name=name, **kw)
    api.aggregate.assign_object(ifc, relating_object=whole, products=[el])
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=matrix)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    return el


def set_kind(el, kind):
    """The stair's or roof's shape: PredefinedType, or ShapeType in IFC2X3."""
    setattr(el, "PredefinedType" if hasattr(el, "PredefinedType") else "ShapeType", kind)


def slab_opening(ifc, res, body, f):
    """A hole straight down through a slab (or anything flat), outline_mm in the model's XY."""
    host = res.element(f["host"])
    outline = [(num(res, p[0]), num(res, p[1])) for p in f["outline_mm"]]
    if len(outline) > 3 and outline[0] == outline[-1]:
        outline = outline[:-1]
    if abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1]))) < 1:
        raise ValueError(f"slab opening '{f['name']}': outline has no area")
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    v = np.array(ifcopenshell.geom.create_shape(s, host).geometry.verts).reshape(-1, 3) * 1000
    lo, hi = v.min(0), v.max(0)
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    if min(xs) < lo[0] - 0.5 or max(xs) > hi[0] + 0.5 or min(ys) < lo[1] - 0.5 or max(ys) > hi[1] + 0.5:
        raise ValueError(f"slab opening '{f['name']}' spans x {min(xs):.0f} to {max(xs):.0f}, y {min(ys):.0f} to {max(ys):.0f}, "
                         f"outside its host (x {lo[0]:.0f} to {hi[0]:.0f}, y {lo[1]:.0f} to {hi[1]:.0f})")
    op = api.root.create_entity(ifc, ifc_class="IfcOpeningElement", name=f["name"])
    api.geometry.edit_object_placement(ifc, product=op, is_si=True, matrix=matrix_mm([0, 0, lo[2] - OPENING_PAD_MM]))
    api.geometry.assign_representation(ifc, product=op, representation=extrusion(
        ifc, body, outline, hi[2] - lo[2] + 2 * OPENING_PAD_MM))
    api.feature.add_feature(ifc, feature=op, element=host)
    return op


def stair_kind(landings):
    """IFC's name for the shape a stair's landings give it."""
    turns = [p["turn"] for p in landings]
    if not turns:
        return "STRAIGHT_RUN_STAIR"
    if len(turns) == 1:
        return {"none": "TWO_STRAIGHT_RUN_STAIR", "left": "QUARTER_TURN_STAIR", "right": "QUARTER_TURN_STAIR"}.get(turns[0], "HALF_TURN_STAIR")
    quarters = turns in (["left"] * len(turns), ["right"] * len(turns))
    return {2: "TWO_QUARTER_TURN_STAIR", 3: "THREE_QUARTER_TURN_STAIR"}.get(len(turns) if quarters else 0, "NOTDEFINED")


STAIRS = {}  # GlobalId -> (its flights and landings, its width, its axes in the world): what a railing on it follows


def stair(ifc, res, body, f):
    """A stair: an IfcStair holding an IfcStairFlight per flight and an IfcSlab (LANDING) per landing. start_mm is the foot
    of the first riser on the line the stair follows; direction_deg the way up (0 = +X, anticlockwise); align as for
    walls. landings: each `after` a riser, turning none, left, right, half_left or half_right."""
    height, width = num(res, f["height_mm"]), num(res, f["width_mm"])
    landings = [{"after": num(res, p["after"]), "turn": p["turn"],
                 **{k: num(res, p[k + "_mm"]) for k in ("length", "gap") if k + "_mm" in p}} for p in f.get("landings", [])]
    try:
        s = shapes.stair_flights(height, num(res, f.get("going_mm", 280)), num(res, f.get("waist_mm", 150)), width, landings,
                                 num(res, f["risers"]) if "risers" in f else None)
    except ValueError as exc:
        raise ValueError(f"stair '{f['name']}': {exc}") from None
    container = res.element(f["container"])
    x, y = (num(res, c) for c in f["start_mm"])
    z = world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))
    aside = {"center": 0.0, "left": width / 2, "right": -width / 2}[f.get("align", "center")]
    m = matrix_mm([x, y, z], num(res, f.get("direction_deg", 0))) @ matrix_mm([0, aside, 0])
    el = api.root.create_entity(ifc, ifc_class="IfcStair", name=f["name"])
    set_kind(el, stair_kind(landings))
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    STAIRS[el.GlobalId] = (s, width, m)
    for i, run in enumerate(s["flights"], 1):
        # The side profile stands upright (its y is up) and is extruded across the stair, towards local -Y.
        flight = part_of(ifc, el, "IfcStairFlight", f"{f['name']} Flight" + (f" {i}" if landings else ""),
                         m @ matrix_mm([*run["at"], run["base"]], run["heading"]),
                         extrusion(ifc, body, run["profile"], width, origin=(0, width / 2, 0), axis=(0, -1, 0)))
        if hasattr(flight, "PredefinedType"):
            flight.PredefinedType = "STRAIGHT"
        setattr(flight, "NumberOfRisers" if hasattr(flight, "NumberOfRisers") else "NumberOfRiser", run["risers"])
        flight.NumberOfTreads, flight.RiserHeight = run["risers"] - 1, model_units(ifc, s["riser"])
        flight.TreadLength = model_units(ifc, s["going"])
    for i, p in enumerate(s["landings"], 1):
        part_of(ifc, el, "IfcSlab", f"{f['name']} Landing {i}", m, extrusion(
            ifc, body, p["outline"], p["thickness"], origin=(0, 0, p["top"] - p["thickness"])), predefined_type="LANDING")
    return el


def ramp_kind(landings):
    """IFC's name for the shape a ramp's landings give it."""
    turns = [p["turn"] for p in landings]
    if len(turns) < 2:
        return {"": "STRAIGHT_RUN_RAMP", "none": "TWO_STRAIGHT_RUN_RAMP", "left": "QUARTER_TURN_RAMP", "right": "QUARTER_TURN_RAMP"}.get("".join(turns), "HALF_TURN_RAMP")
    return "TWO_QUARTER_TURN_RAMP" if turns in (["left"] * 2, ["right"] * 2) else "NOTDEFINED"


RAMPS = {}  # GlobalId -> (its runs and landings, its width, its axes in the world): what a railing on it follows


def ramp(ifc, res, body, f):
    """A ramp: an IfcRamp holding an IfcRampFlight per run and an IfcSlab (LANDING) per landing. start_mm is its foot on the line it
    follows, or end_mm the middle of its last edge at the top; direction_deg the way up its first run; landings as ramps.layout."""
    height, width = num(res, f["height_mm"]), num(res, f["width_mm"])
    landings = None if "landings" not in f else [{"turn": p["turn"], **{k: num(res, p[k + "_mm"]) for k in ("up", "length", "gap") if k + "_mm" in p}} for p in f["landings"]]
    try:
        s = ramps.layout(height, width, num(res, f.get("slope_1_in", 12)), landings, num(res, f["thickness_mm"]) if "thickness_mm" in f else None,
                         num(res, f.get("top_landing_mm", 0)))
    except ValueError as exc:
        raise ValueError(f"ramp '{f['name']}': {exc}") from None
    container = res.element(f["container"])
    x, y = (num(res, c) for c in f["end_mm" if "end_mm" in f else "start_mm"])
    z = world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))
    aside = {"center": 0.0, "left": width / 2, "right": -width / 2}[f.get("align", "center")]
    back = [-c for c in s["end"]] if "end_mm" in f else [0, aside]
    m = matrix_mm([x, y, z], num(res, f.get("direction_deg", 0))) @ matrix_mm([*back, 0])
    el = api.root.create_entity(ifc, ifc_class="IfcRamp", name=f["name"])
    set_kind(el, ramp_kind([p for p in s["landings"] if p["turn"]]))
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    RAMPS[el.GlobalId] = (s, width, m)
    for i, run in enumerate(s["runs"], 1):  # an upright side profile, extruded across the ramp towards local -Y
        flight = part_of(ifc, el, "IfcRampFlight", f"{f['name']} Run" + (f" {i}" if len(s["runs"]) > 1 else ""), m @ matrix_mm([*run["at"], 0], run["heading"]),
                         extrusion(ifc, body, run["profile"], width, origin=(0, width / 2, 0), axis=(0, -1, 0)))
        if hasattr(flight, "PredefinedType"):
            flight.PredefinedType = "STRAIGHT"
    for i, p in enumerate(s["landings"], 1):
        part_of(ifc, el, "IfcSlab", f"{f['name']} Landing {i}" if p["turn"] else f"{f['name']} Top landing", m, extrusion(
            ifc, body, p["outline"], p["top"] - p["bottom"], origin=(0, 0, p["bottom"])), predefined_type="LANDING")
    return el


def ramp_quantities(ifc, flight):
    """A run's sizes in SI, for Qto_RampFlightBaseQuantities: the quantity rules leave them empty. As IFC defines them: the length
    along the walking line and the area of the slope itself, not of its footprint."""
    k = uu.calculate_unit_scale(ifc)
    solid = next(r for r in flight.Representation.Representations if r.RepresentationIdentifier == "Body").Items[0]
    p = np.array([q.Coordinates for q in solid.SweptArea.OuterCurve.Points], float)[:-1] * k
    after = np.roll(p, -1, axis=0)
    width, side = float(solid.Depth * k), abs(float(np.sum(p[:, 0] * after[:, 1] - after[:, 0] * p[:, 1]))) / 2
    long = float(np.hypot(np.ptp(p[:, 0]), p[p[:, 0] > p[:, 0].max() - 1e-6][:, 1].max() - p[p[:, 0] < p[:, 0].min() + 1e-6][:, 1].max()))
    return {"Length": long, "Width": width, "GrossArea": long * width, "NetArea": long * width, "GrossVolume": side * width, "NetVolume": side * width}


def railing(ifc, res, body, f):
    """A railing: an IfcRailing of posts, a top rail and balusters. on and side put it beside a stair or a ramp made in this job,
    round its landings too; path_mm is the middle line of one that stands on a floor."""
    try:
        if "on" in f:
            whole = res.element(f["on"])
            if whole.GlobalId not in {**STAIRS, **RAMPS}:
                raise ValueError(f"`on` must be a stair or ramp feature of this job, not {whole.is_a()} {whole.Name!r}")
            s, width, m = {**STAIRS, **RAMPS}[whole.GlobalId]
            where, container = (
                ramps.beside(s, width, f["side"], f.get("leave_top_landing_open", False)) if whole.GlobalId in RAMPS else railings.beside(s, width, f["side"])), ue.get_container(whole)
        else:
            container = res.element(f["container"])
            where = railings.along([[num(res, c) for c in p] for p in f["path_mm"]], f.get("closed", False))
            m = matrix_mm([0, 0, world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))])
        pieces = railings.build(where, num(res, f.get("height_mm", 1000)), num(res, f.get("gap_mm", 100)))
    except ValueError as exc:
        raise ValueError(f"railing '{f['name']}': {exc}") from None
    el = api.root.create_entity(ifc, ifc_class="IfcRailing", name=f["name"], predefined_type="GUARDRAIL")
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    solids = []
    for p in pieces:  # side profiles that stand upright, extruded across the railing towards its right
        (x, y), (c, d), half = p["at"], p["way"], p["thick"] / 2
        solids.append(extruded(ifc, p["profile"], p["thick"], origin=(x - d * half, y + c * half, 0), axis=(d, -c, 0), ref=(c, d, 0)))
    api.geometry.assign_representation(ifc, product=el, representation=ifc.createIfcShapeRepresentation(
        body, body.ContextIdentifier, "SweptSolid", solids))
    LENGTHS[el.GlobalId] = railings.length(where) / 1000
    return el


LENGTHS = {}  # GlobalId -> a railing's length along its top rail (m)


def railing_length(el):
    """A railing's length along its top rail in SI (None for one this job didn't make): the quantity rules give none."""
    return LENGTHS.get(el.GlobalId)


def roof(ifc, res, body, f):
    """A pitched roof over a rectangle: an IfcRoof holding one IfcSlab (ROOF) per plane. corner_mm and size_mm are the
    walls' outer faces, base_mm the wall tops above the storey; gable_wall_mm also builds the end walls up to it. wings
    are lower roofs at right angles that run into an eaves side: L, T, U and cross shapes."""
    length, width = (num(res, c) for c in f["size_mm"])
    pitch, options = num(res, f["pitch_deg"]), {"ridge": f.get("ridge"), "low_side": f.get("low_side")}
    options["wings"] = [{"side": w["side"], **{k: num(res, w[k + "_mm"]) for k in ("offset", "width", "length")}} for w in f.get("wings", [])]
    try:
        r = shapes.roof(f["shape"], length, width, pitch, num(res, f["thickness_mm"]), num(res, f.get("overhang_mm", 0)), **options)
        ends = shapes.gable_walls(f["shape"], length, width, pitch, num(res, f["gable_wall_mm"]), **options) if "gable_wall_mm" in f else []
    except ValueError as exc:
        raise ValueError(f"roof '{f['name']}': {exc}") from None
    container = res.element(f["container"])
    x, y = (num(res, c) for c in f["corner_mm"])
    m = matrix_mm([x, y, world_si(ifc, container)[2, 3] * 1000 + num(res, f["base_mm"])], num(res, f.get("rotation_z_deg", 0)))
    el = api.root.create_entity(ifc, ifc_class="IfcRoof", name=f["name"])
    set_kind(el, {"gable": "GABLE_ROOF", "hip": "HIP_ROOF", "shed": "SHED_ROOF"}[f["shape"]])
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    for p in r["planes"]:
        pts = np.array([(a, b, c) for (a, b), c in zip(p["outline"], p["z"])], float)
        ex = (pts[1] - pts[0]) / np.linalg.norm(pts[1] - pts[0])
        n = np.cross(pts, np.roll(pts, -1, axis=0)).sum(0)  # summed over the outline, which may have inner corners
        n /= np.linalg.norm(n)
        ey = np.cross(n, ex)
        flat = [((q - pts[0]) @ ex, (q - pts[0]) @ ey) for q in pts]
        up = (ex[2], ey[2], n[2])  # straight up, in the sloping plane's own axes: plumb eaves and clean mitres
        rep = extrusion(ifc, body, flat, r["vertical"], origin=pts[0], axis=n, ref=ex, direction=up)
        part_of(ifc, el, "IfcSlab", f"{f['name']} {p['side']}", m, rep, predefined_type="ROOF")
    t = num(res, f["gable_wall_mm"]) if ends else 0
    for w in ends:
        wall_el = api.root.create_entity(ifc, ifc_class="IfcWall", name=f"{f['name']} Gable {w['side']}")
        contain(ifc, container, wall_el)
        api.geometry.edit_object_placement(ifc, product=wall_el, is_si=True, matrix=m @ matrix_mm(
            [*w["start"], 0], math.degrees(math.atan2(w["direction"][1], w["direction"][0]))))
        api.geometry.assign_representation(ifc, product=wall_el, representation=extrusion(
            ifc, body, w["profile"], t, origin=(0, t, 0), axis=(0, -1, 0)))
    return el


def column(ifc, res, body, f):
    """An upright column standing at at_mm, base_mm above its storey. Unturned, its profile's width runs along X and its
    depth along Y."""
    x, y = (num(res, c) for c in f["at_mm"])
    container = res.element(f["container"])
    m = matrix_mm([x, y, world_si(ifc, container)[2, 3] * 1000 + num(res, f.get("base_mm", 0))], num(res, f.get("rotation_z_deg", 0)))
    return _member(ifc, res, body, f, "IfcColumn", container, m, num(res, f["height_mm"]))


def beam(ifc, res, body, f):
    """A beam from start_mm to end_mm (its middle line on plan), its top top_mm above the storey, or going up or down to end_top_mm.
    A rafter or a brace is an IfcMember; a rafter's ends are cut plumb unless the job says otherwise."""
    start, end = ([num(res, c) for c in f[k]] for k in ("start_mm", "end_mm"))
    container, top, kind = res.element(f["container"]), num(res, f["top_mm"]), f.get("kind", "beam")
    m = np.eye(4)
    try:  # along the member is its own +Z, up is +Y
        m[:3, :3], length, lean = framing.slope(start, end, num(res, f.get("end_top_mm", top)) - top, f.get("cut", CUTS.get(kind)) == "plumb")
    except ValueError as exc:
        raise ValueError(f"beam '{f['name']}': {exc}") from None
    m[:3, 3] = np.array([*start, world_si(ifc, container)[2, 3] * 1000 + top]) / 1000
    return _member(ifc, res, body, f, "IfcBeam" if kind == "beam" else "IfcMember", container, m, length, kind.upper(), lean)


CUTS = {"rafter": "plumb"}  # how a kind of beam is cut when the job doesn't say; the others square


def _member(ifc, res, body, f, ifc_class, container, m, length, sort="COLUMN", lean=0.0):
    what = f"{'column' if ifc_class == 'IfcColumn' else 'beam'} '{f['name']}'"
    said = f["profile"]
    if not isinstance(said, str):
        said = {k.removesuffix("_mm"): v if k == "shape" else num(res, v) for k, v in said.items()}
    try:
        s = framing.section(said)
    except ValueError as exc:
        raise ValueError(f"{what}: {exc}") from None
    if length < 1:
        raise ValueError(f"{what}: is {length:.2f} mm long")
    cuts, solid = [], length
    if ifc_class != "IfcColumn":  # its line is the middle of its top
        m, half, before = m.copy(), s["depth"] / 2000, 0.0
        if lean:  # longer, and both ends cut off upright through the line's ends
            before = max(lean, 0) * s["depth"] + 10
            solid = length + abs(lean) * s["depth"] + 20
            out = np.array([0.0, -lean, 1.0]) / math.hypot(1, lean)
            cuts = [{"location": (0.0, half, at / 1000), "normal": tuple(float(v) for v in way)} for at, way in ((before, -out), (before + length, out))]
        m[:3, 3] -= m[:3, 1] * half + m[:3, 2] * before / 1000
    el = api.root.create_entity(ifc, ifc_class=ifc_class, name=f["name"])
    if ifc.schema != "IFC2X3":  # there only the type says what kind it is
        set_kind(el, sort)
    contain(ifc, container, el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=m)
    kind, profile = member_type(ifc, ifc_class, s, f.get("material"), sort)
    api.type.assign_type(ifc, related_objects=[el], relating_type=kind)
    rep = api.geometry.add_profile_representation(ifc, context=body, profile=profile, depth=solid / 1000, **({"clippings": cuts} if cuts else {}))
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    return el


MEMBER_TYPES = {}  # (class, sort, section, material) -> GlobalIds of the type made for it in this job and the id of its profile


def member_type(ifc, ifc_class, s, material, sort):
    """The type that members of one section and material share, and its profile. The material is what the job says; a
    member without one gets none."""
    key = (ifc_class, sort, tuple(sorted(s.items(), key=str)), material)
    for guid, profile in MEMBER_TYPES.get(key, []):
        try:
            return ifc.by_guid(guid), ifc.by_id(profile)
        except RuntimeError:
            pass  # another file's
    u = lambda k: float(model_units(ifc, s[k]))  # noqa: E731
    what = {"i": "IfcIShapeProfileDef", "rectangle": "IfcRectangleProfileDef", "circle": "IfcCircleProfileDef",
            "box": "IfcRectangleHollowProfileDef", "pipe": "IfcCircleHollowProfileDef"}[s["shape"]]
    sizes = {"i": lambda: {"OverallWidth": u("width"), "OverallDepth": u("depth"), "WebThickness": u("web"), "FlangeThickness": u("flange"),
                           "FilletRadius": u("radius") if s["radius"] else None},
             "rectangle": lambda: {"XDim": u("width"), "YDim": u("depth")}, "circle": lambda: {"Radius": u("width") / 2},
             "box": lambda: {"XDim": u("width"), "YDim": u("depth"), "WallThickness": u("wall")},
             "pipe": lambda: {"Radius": u("width") / 2, "WallThickness": u("wall")}}[s["shape"]]()
    profile = ifc.create_entity(what, ProfileType="AREA", ProfileName=s["name"], Position=ifc.createIfcAxis2Placement2D(
        ifc.createIfcCartesianPoint((0.0, 0.0))), **sizes)
    kind = api.root.create_entity(ifc, ifc_class=ifc_class + "Type", name=s["name"], predefined_type=sort)
    stuff = None
    if material:
        stuff = next((m for m in ifc.by_type("IfcMaterial") if m.Name == material), None) or api.material.add_material(ifc, name=material)
    if ifc.schema != "IFC2X3":
        layers = api.material.add_material_set(ifc, name=s["name"], set_type="IfcMaterialProfileSet")
        api.material.add_profile(ifc, profile_set=layers, profile=profile, **({"material": stuff} if stuff else {}))
        api.material.assign_material(ifc, products=[kind], type="IfcMaterialProfileSet", material=layers)
    elif stuff:
        api.material.assign_material(ifc, products=[kind], type="IfcMaterial", material=stuff)
    MEMBER_TYPES.setdefault(key, []).append((kind.GlobalId, profile.id()))
    return kind, profile


def top_area(el, holes=True):
    """The area in m2 of everything on an element that faces up as its largest face does; holes: without them."""
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    s.set("disable-opening-subtractions", not holes)
    g = ifcopenshell.geom.create_shape(s, el).geometry
    v, t = np.array(g.verts).reshape(-1, 3), np.array(g.faces).reshape(-1, 3)
    c = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]) / 2
    size = np.linalg.norm(c, axis=1)
    up = c[np.argmax(size)] * np.sign(c[np.argmax(size), 2])
    return float(size[c @ up > 0.9999 * size * np.linalg.norm(up)].sum())  # not the low edge of a hole cut square through a slope


def sloped_quantities(ifc, slab):
    """A roof slab's own sizes in SI, along its slope: the quantity rules measure any slab by its footprint, which makes
    a pitched roof too small. Read from the solid this file builds (one outline extruded straight up)."""
    k = uu.calculate_unit_scale(ifc)
    solid = next(r for r in slab.Representation.Representations if r.RepresentationIdentifier == "Body").Items[0]
    pts = np.array([p.Coordinates for p in solid.SweptArea.OuterCurve.Points], float)[:-1] * k
    after = np.roll(pts, -1, axis=0)
    up = np.array(solid.ExtrudedDirection.DirectionRatios, float)
    return {"area": abs(float(np.sum(pts[:, 0] * after[:, 1] - after[:, 0] * pts[:, 1]))) / 2,
            "perimeter": float(np.linalg.norm(after - pts, axis=1).sum()),
            "length": float(np.ptp(pts[:, 0])), "width": float(np.ptp(pts[:, 1])),
            "thickness": float(solid.Depth * k * up[2] / np.linalg.norm(up))}
