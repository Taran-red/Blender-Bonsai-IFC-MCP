"""One-step building elements for the worker: wall, slab, opening (optionally filled by a door or window).

Each replaces the 4-6 raw `api` features a job needed before. Job numbers are mm; positions are absolute in the
model's XY with heights relative to the container storey. Works in mm or metre models and in IFC2X3 or IFC4.
"""
import math

import numpy as np
import ifcopenshell
import ifcopenshell.api as api
import ifcopenshell.api.feature
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

from common import matrix_mm

OPENING_PAD_MM = 50  # an opening sticks out this far on both faces so it cuts cleanly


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


def contain(ifc, container, el):
    if container.is_a("IfcSpatialStructureElement") or container.is_a("IfcSpatialElement"):
        api.spatial.assign_container(ifc, relating_structure=container, products=[el])
    else:
        raise ValueError(f"container must be a storey/building/site/space, not {container.is_a()}")


def wall(ifc, res, body, f):
    """Wall along start_mm -> end_mm. align: which side of that line the wall body lies on, looking from start to
    end ("center" default, "left", "right"). base_mm lifts the wall above the storey."""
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
    the opening when there is none)."""
    host = res.element(f["host"])
    along, sill = num(res, f["offset_mm"]), num(res, f.get("sill_mm", 0))
    width, height = num(res, f["width_mm"]), num(res, f["height_mm"])
    lo, hi = host_extent(host)
    lo_mm, hi_mm = lo * 1000, hi * 1000
    if along < lo_mm[0] - 0.5 or along + width > hi_mm[0] + 0.5:
        raise ValueError(f"opening '{f['name']}' runs {along:.0f}-{along + width:.0f} mm along the host, "
                         f"which is {lo_mm[0]:.0f}-{hi_mm[0]:.0f} mm long")
    if sill < lo_mm[2] - 0.5 or sill + height > hi_mm[2] + 0.5:
        raise ValueError(f"opening '{f['name']}' spans {sill:.0f}-{sill + height:.0f} mm high, "
                         f"the host {lo_mm[2]:.0f}-{hi_mm[2]:.0f} mm")
    host_m = world_si(ifc, host)
    op = api.root.create_entity(ifc, ifc_class="IfcOpeningElement", name=f"Opening {f['name']}")
    api.geometry.edit_object_placement(ifc, product=op, is_si=True,
                                       matrix=host_m @ matrix_mm([along, lo_mm[1] - OPENING_PAD_MM, sill]))
    rep = api.geometry.add_wall_representation(ifc, context=body, length=width / 1000, height=height / 1000,
                                               thickness=(hi_mm[1] - lo_mm[1] + 2 * OPENING_PAD_MM) / 1000)
    api.geometry.assign_representation(ifc, product=op, representation=rep)
    api.feature.add_feature(ifc, feature=op, element=host)
    fill = f.get("fill")
    if not fill:
        return op
    ft = num(res, fill.get("thickness_mm", 60))
    el = api.root.create_entity(ifc, ifc_class=fill["ifc_class"], name=fill.get("name", f["name"]))
    container = ue.get_container(host)
    if container is None:
        raise ValueError(f"host of opening '{f['name']}' is not in a storey, so the {fill['ifc_class']} has nowhere to go")
    contain(ifc, container, el)
    mid = (lo_mm[1] + hi_mm[1]) / 2
    api.geometry.edit_object_placement(ifc, product=el, is_si=True,
                                       matrix=host_m @ matrix_mm([along, mid - ft / 2, sill]))
    rep = api.geometry.add_wall_representation(ifc, context=body, length=width / 1000, height=height / 1000, thickness=ft / 1000)
    api.geometry.assign_representation(ifc, product=el, representation=rep)
    el.OverallWidth, el.OverallHeight = model_units(ifc, width), model_units(ifc, height)
    api.feature.add_filling(ifc, opening=op, element=el)
    return el
