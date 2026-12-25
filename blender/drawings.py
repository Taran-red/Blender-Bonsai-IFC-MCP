"""Drawings: floor plans, elevations and sections from the model with ifcopenshell.draw (the engine behind Bonsai's
drawings), one true-scale SVG per view (1 SVG unit = 1 mm of paper), dimensioned (dimensions.py), on a standard sheet
(paper.py) with a frame, a title block and a scale bar. Doors and windows are tagged on the plans and listed on a schedule
sheet at the end (schedule.py). Pipes above a plan's cut are dashed, and lines of pipe carry their names (pipeplan.py).

Elevations are named for the face they show (see FACADE: 0.9 swaps North and South). +Y is north unless the model
has a TrueNorth: then each face is named by its compass bearing (8 points) and every plan gets a north arrow.
ifcopenshell.draw writes every view into one SVG at the same page position, so the views are split here. Its cell
shading pass is off (`cells=False`): in this build it fails on raw SWIG ray hits. The SVG's own stylesheet gives text a
unitless font size, which browsers ignore (16 px labels), and door paths neither fill nor line, so doors and their swings
are invisible on plans; BLENDER_MCP_CSS fixes both, and leaves a stair that a plan cuts through white, not black. Space areas come out double-escaped
(`&amp;#178;`), fixed before parsing.
"""
import json
import math
import re
from datetime import date
from xml.dom import minidom

import numpy as np

import beamplan
import dimensions
import equipment
import equipnames
import highwindows
import isometric
import paper as papers
import pipeplan
import pipeviews
import pipework
import rampplan
import schedule

VIEW_FLAGS = {"plans": "auto_floorplan", "elevations": "auto_elevation", "sections": "auto_section"}
MARGIN = 12.0  # mm of paper around a view, inside the frame, on a sheet cut to its drawing ("paper": "fit")
FRAME = 5.0  # mm of paper outside the frame on such a sheet
TITLE_H = 24.0  # height of the title block along the frame's foot
SHEET_W = 180.0  # the narrowest sheet: a title block needs the room
BLOCK_W = 277.0  # a title block grows no wider than an A4 sheet's frame; on wider sheets it keeps to the right

BLENDER_MCP_CSS = """
text { font-size: 2.5px; font-family: Arial, Helvetica, sans-serif; fill: #000; }
.IfcSpace text { text-anchor: middle; }
.blender-mcp-stair path { stroke: #000; stroke-width: 0.18; fill: #fff; }
.IfcDoor path { stroke: #000; stroke-width: 0.25; fill: none; }
.blender-mcp-title text { text-anchor: start; }
.blender-mcp-title .t1 { font-size: 4px; font-weight: bold; }
.blender-mcp-title .label { font-size: 1.7px; fill: #555; }
.blender-mcp-title .t2 { font-size: 2px; fill: #333; }
.blender-mcp-title path { stroke: #000; stroke-width: 0.2; fill: none; }
.blender-mcp-title path.frame { stroke-width: 0.5; }
.blender-mcp-scalebar rect { stroke: #000; stroke-width: 0.2; fill: #fff; }
.blender-mcp-scalebar rect.f { fill: #000; }
.blender-mcp-scalebar text { font-size: 2.2px; text-anchor: middle; }
.blender-mcp-note { font-size: 2px; fill: #333; text-anchor: start; }
""" + equipment.CSS

# The engine stands an elevation's plane just outside the walls, so it cuts whatever reaches further (a roof's overhang)
# and fills it black. On an elevation nothing is cut: those parts are outlines like the rest.
ELEVATION_CSS = """
g[class^="Ifc"] path { fill: #fff; stroke: #000; stroke-width: 0.18; }
"""

# Said on every dimensioned plan: the two don't add up unless one knows that the walls lie between them.
PLAN_NOTE = "Dimensions in mm. Outside: to the outer faces of the walls. Inside rooms: clear, between the inner faces of the walls."
ANGLED_NOTE = "Beside slanting walls: along the wall's face."
CURVED_NOTE = "After an arc sign: round the curve of the face beside it, so an opening reads a little more than its straight width."
COLUMNS_NOTE = "Dimensions in mm, between the middles of the columns. Overall: to their outer faces."

NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "view"


def path_points(d):
    """(x, y) pairs of a path made of M/L/Z commands only; None if it has curves or arcs."""
    if re.search(r"[AaCcQqSsTtHhVv]", d):
        return None
    nums = [float(n) for n in NUM.findall(d)]
    return list(zip(nums[0::2], nums[1::2]))


def tangled(d):
    """Does one of a path's outlines cross itself, or come back to a corner? The engine draws the inner arc of a curved wall the wrong way round,
    which leaves an outline like an hourglass."""
    for part in d.split("M")[1:]:
        ring = path_points("M" + part)
        if not ring:
            continue
        ring = [p for p, q in zip(ring, ring[-1:] + ring[:-1]) if math.dist(p, q) > 1e-6]
        if len({(round(x, 4), round(y, 4)) for x, y in ring}) < len(ring):
            return True
        edges = list(zip(ring, ring[1:] + ring[:1]))
        for i, (a, b) in enumerate(edges):
            for c, e in edges[i + 2:len(edges) - (i == 0)]:
                if max(a[0], b[0]) < min(c[0], e[0]) or max(c[0], e[0]) < min(a[0], b[0]):
                    continue
                turn = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])  # noqa: E731
                if turn(a, b, c) * turn(a, b, e) < -1e-9 and turn(c, e, a) * turn(c, e, b) < -1e-9:
                    return True
    return False


def cut_path(verts, faces, plane, scale, offset):
    """The outline a view's plane cuts from a solid (world mm), as a path on that view's paper; None when it misses."""
    rings = dimensions.cut_rings(verts, faces, plane)
    return " ".join("M" + " L".join(f"{offset[0] + x / scale:.5f},{offset[1] - y / scale:.5f}" for x, y in r) for r in rings) or None


def redraw_tangled(model, group, scale):
    """Replace the cut outlines the engine drew wrong. Returns the names of the elements it redrew."""
    plane, page = json.loads(group.getAttribute("ifc:plane")), json.loads(group.getAttribute("ifc:matrix3"))
    done = []
    for g in group.getElementsByTagName("g"):
        paths, guid = g.getElementsByTagName("path"), g.getAttribute("ifc:guid")
        if not guid or g.getAttribute("class") == "IfcDoor" or not any(tangled(p.getAttribute("d")) for p in paths):
            continue
        el = model.ifc.by_guid(guid)
        d = cut_path(*model.mesh(el), plane, scale, (page[0][2], page[1][2]))
        if d:
            paths[0].setAttribute("d", d)
            for p in paths[1:]:
                p.parentNode.removeChild(p)
            done.append(el.Name or guid)
    return done


def paper_points(node):
    """Every paper point of the paths under node, and the corners of its texts."""
    out = []
    for p in node.getElementsByTagName("path"):
        pts = path_points(p.getAttribute("d"))
        if pts is None:  # an arc (door swing): take its numbers as points, close enough for cropping
            nums = [float(n) for n in NUM.findall(p.getAttribute("d"))]
            pts = list(zip(nums[0::2], nums[1::2]))
        out += pts
    for t in node.getElementsByTagName("text"):
        if t.parentNode.getAttribute("class") in ("blender-mcp-pipe-label", "blender-mcp-valve-label", "blender-mcp-height-label", "blender-mcp-equipment-label"):
            out += corners(t, pipeplan.TEXT, 0.58)
            continue
        try:
            x, y = float(t.getAttribute("x")), float(t.getAttribute("y"))
        except ValueError:
            continue
        lines = max(1, len(t.getElementsByTagName("tspan")))
        out += [(x - 8, y - 3 * lines), (x + 8, y + 3 * lines)]
    return out


def extent(node):
    """Paper bounding box (x0, y0, x1, y1) of the paths and texts under node, or None."""
    pts = paper_points(node)
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)) if pts else None


def nice_length_m(paper_mm, scale):
    """A round scale-bar length in metres that takes at most about paper_mm of paper."""
    best = 1.0
    for m in (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500):
        if m * 1000 / scale <= paper_mm:
            best = m
    return best


def fitted(text, size, width, smallest=1.6):
    """(text, font size) that fits in width mm of paper: smaller first, then cut short. Arial averages about 0.56 of its
    size per letter; bold a little more."""
    text = " ".join(str(text).split())
    size = max(smallest, min(size, width / (0.58 * max(1, len(text)))))
    room = int(width / (0.58 * size))
    return (text if len(text) <= room else text[:max(1, room - 1)] + "…"), size


def title_fields(ifc, spec, scale, sheet, sheets):
    """What a title block says, in order: [(key, label, value)], without the empty ones."""
    given = (spec.get("title_block") or {}) if isinstance(spec, dict) else {}
    project = next(iter(ifc.by_type("IfcProject")), None)
    values = {"project": getattr(project, "LongName", None) or getattr(project, "Name", None) or "", "date": date.today().isoformat(),
              **given, "scale": f"1:{scale}", "sheet": f"{sheet} of {sheets}"}
    labels = (("project", "Project"), ("client", "Client"), ("scale", "Scale"), ("sheet", "Sheet"), ("date", "Date"),
              ("revision", "Revision"), ("status", "Status"), ("drawn_by", "Drawn by"), ("checked_by", "Checked by"))
    return [(k, label, values[k]) for k, label in labels if values.get(k)]


def title_block(doc, x0, y0, x1, y1, title, fields, footer, scale):
    """The sheet's frame (x0, y0, x1, y1) with a title block in its foot, on the right when the sheet is wide: project and client, the drawing's title, the
    other fields in a grid, and a scale bar (none on a sheet without a scale)."""
    g = doc.createElement("g")
    g.setAttribute("class", "blender-mcp-title")

    def path(d, cls=None):
        p = doc.createElement("path")
        p.setAttribute("d", d)
        if cls:
            p.setAttribute("class", cls)
        g.appendChild(p)

    def text(x, y, words, cls, size, width, key=None):
        words, size = fitted(words, size, width)
        t = doc.createElement("text")
        t.setAttribute("class", cls)
        t.setAttribute("x", f"{x:.2f}")
        t.setAttribute("y", f"{y:.2f}")
        t.setAttribute("style", f"font-size: {size:.2f}px")
        if key:
            t.setAttribute("data-field", key)
        t.appendChild(doc.createTextNode(words))
        g.appendChild(t)

    path(f"M{x0:.2f},{y0:.2f} L{x1:.2f},{y0:.2f} L{x1:.2f},{y1:.2f} L{x0:.2f},{y1:.2f} Z", "frame")
    top, full = y1 - TITLE_H, x0
    x0 = max(x0, x1 - BLOCK_W)
    wide = x1 - x0
    path((f"M{x0:.2f},{y1:.2f} L" if x0 > full else "M") + f"{x0:.2f},{top:.2f} L{x1:.2f},{top:.2f}", "frame")
    bar_w = 52.0
    a, b = x0 + 0.38 * wide, x1 - bar_w  # names | grid | scale bar
    for x in (a, b):
        path(f"M{x:.2f},{top:.2f} L{x:.2f},{y1:.2f}")
    values = {k: v for k, _, v in fields}
    names = " / ".join(values[k] for k in ("project", "client") if k in values)
    if names:
        keys = [(k, values[k]) for k in ("project", "client") if k in values]
        each = (a - x0 - 4) / len(keys)
        for i, (k, v) in enumerate(keys):
            text(x0 + 2 + i * each, top + 3.6, k.capitalize(), "label", 1.7, each - 1)
            text(x0 + 2 + i * each, top + 7.4, v, "value", 2.8, each - 1, k)
    path(f"M{x0:.2f},{top + 9.5:.2f} L{a:.2f},{top + 9.5:.2f}")
    text(x0 + 2, top + 13, "Drawing", "label", 1.7, 40)
    text(x0 + 2, top + 18.2, title, "t1", 4, a - x0 - 4)
    text(x0 + 2, y1 - 1.8, footer, "t2", 2, a - x0 - 4)
    cells = [f for f in fields if f[0] not in ("project", "client")]
    across = max(2, math.ceil(len(cells) / 2))
    cw = (b - a) / across
    path(f"M{a:.2f},{top + TITLE_H / 2:.2f} L{b:.2f},{top + TITLE_H / 2:.2f}")
    for i in range(1, across):
        path(f"M{a + i * cw:.2f},{top:.2f} L{a + i * cw:.2f},{y1:.2f}")
    for i, (k, label, value) in enumerate(cells):
        x, y = a + (i % across) * cw + 1.5, top + (i // across) * TITLE_H / 2
        text(x, y + 3.6, label, "label", 1.7, cw - 2.5)
        text(x, y + 8.6, value, "value", 2.8, cw - 2.5, k)
    if scale is None:
        return g
    bar = doc.createElement("g")
    bar.setAttribute("class", "blender-mcp-scalebar")
    metres = nice_length_m(bar_w - 12, scale)
    seg = metres * 1000 / scale / 4
    bx = b + (bar_w - 4 * seg) / 2
    for i in range(4):
        r = doc.createElement("rect")
        r.setAttribute("x", f"{bx + i * seg:.3f}")
        r.setAttribute("y", f"{top + 9:.2f}")
        r.setAttribute("width", f"{seg:.3f}")
        r.setAttribute("height", "1.4")
        if i % 2 == 0:
            r.setAttribute("class", "f")
        bar.appendChild(r)
    for i, label in ((0, "0"), (4, f"{metres:g} m")):
        t = doc.createElement("text")
        t.setAttribute("x", f"{bx + i * seg:.3f}")
        t.setAttribute("y", f"{top + 14:.2f}")
        t.appendChild(doc.createTextNode(label))
        bar.appendChild(t)
    g.appendChild(bar)
    return g


# ifcopenshell.draw 0.9 swaps North and South: its "Elevation North" camera stands south of the building and shows the
# south face, while "Elevation East" does show the east face (checked against the plane matrices and the renders).
# Drawings name an elevation by the face shown; the verifier checks each camera's side. +Y is north unless the model
# has a TrueNorth (see face_name).
FACADE = {"Elevation North": "South", "Elevation South": "North", "Elevation East": "East", "Elevation West": "West"}
FACADE_SIDE = {"North": (0, 1, 0), "South": (0, -1, 0), "East": (1, 0, 0), "West": (-1, 0, 0)}  # where the camera stands


COMPASS = ("North", "North-east", "East", "South-east", "South", "South-west", "West", "North-west")
NORTH_ARROW_R = 6.0  # mm of paper: the arrow's circle; the arrow sits right of the plan's top corner


def true_north(ifc):
    """The model's TrueNorth in degrees, anticlockwise from +Y (IfcOpenShell's convention: 30 = north is up and to
    the left), or None when no context has one. The 3D Model context wins over plan contexts."""
    found = [c for c in ifc.by_type("IfcGeometricRepresentationContext", include_subtypes=False) if c.TrueNorth]
    found.sort(key=lambda c: c.ContextType != "Model")
    for c in found:
        x, y = (list(c.TrueNorth.DirectionRatios) + [0.0, 0.0])[:2]
        if math.hypot(x, y) > 1e-9:
            return math.degrees(math.atan2(-x, y))
    return None


def bearing(dx, dy, north_deg):
    """Compass bearing (degrees clockwise from true north, 0-360) of the model direction (dx, dy)."""
    return round(north_deg - math.degrees(math.atan2(-dx, dy)), 6) % 360.0  # rounded: 22.5 is a tie between names


def compass(bearing_deg):
    return COMPASS[int(math.floor(bearing_deg / 45.0 + 0.5)) % 8]


def face_name(face, north_deg):
    """An elevation's name part: the face as +Y-north names it ("South"), or by compass bearing under TrueNorth."""
    if north_deg is None:
        return face
    sx, sy, _ = FACADE_SIDE[face]
    return compass(bearing(sx, sy, north_deg))


def view_info(g, north_deg=None):
    """(kind, name, storey GlobalId) of one top-level view group, or None for anything else."""
    cls = g.getAttribute("class")
    name = g.getAttribute("ifc:name")
    if cls == "IfcBuildingStorey":
        return "plan", f"Plan {name}", g.getAttribute("ifc:guid")
    if cls == "section" and name in FACADE:
        return "elevation", f"{face_name(FACADE[name], north_deg)} elevation", None
    if cls == "section":
        return "section", name, None
    return None


def paper_north(g, north_deg):
    """Unit direction of true north on the paper of view group g (paper y runs down), from its ifc:plane axes."""
    m = json.loads(g.getAttribute("ifc:plane"))
    u, w = [m[i][0] for i in range(3)], [m[i][1] for i in range(3)]
    a = math.radians(north_deg)
    tn = (-math.sin(a), math.cos(a), 0.0)
    dx, dy = sum(p * q for p, q in zip(tn, u)), -sum(p * q for p, q in zip(tn, w))
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 1e-9 else None


def north_arrow(doc, cx, cy, d, north_deg):
    """A north arrow centred on (cx, cy) pointing along the paper direction d: circle, axis line (tail to tip), head
    and an N beyond the tip. Styled inline so drawings without TrueNorth keep their stylesheet unchanged."""
    r = NORTH_ARROW_R
    dx, dy = d
    nx, ny = -dy, dx
    g = doc.createElement("g")
    g.setAttribute("class", "blender-mcp-north")
    g.setAttribute("data-true-north-deg", f"{north_deg:.3f}")
    c = doc.createElement("circle")
    for k, v in (("cx", f"{cx:.3f}"), ("cy", f"{cy:.3f}"), ("r", f"{r:.3f}"), ("fill", "none"), ("stroke", "#000"),
                 ("stroke-width", "0.25")):
        c.setAttribute(k, v)
    g.appendChild(c)
    tip, tail = (cx + r * dx, cy + r * dy), (cx - r * dx, cy - r * dy)
    axis = doc.createElement("path")
    axis.setAttribute("class", "blender-mcp-north-axis")
    axis.setAttribute("d", f"M{tail[0]:.3f},{tail[1]:.3f} L{tip[0]:.3f},{tip[1]:.3f}")
    for k, v in (("fill", "none"), ("stroke", "#000"), ("stroke-width", "0.35")):
        axis.setAttribute(k, v)
    g.appendChild(axis)
    bx, by = cx + 0.3 * r * dx, cy + 0.3 * r * dy
    head = doc.createElement("path")
    head.setAttribute("class", "blender-mcp-north-head")
    head.setAttribute("d", f"M{tip[0]:.3f},{tip[1]:.3f} L{bx + 0.35 * r * nx:.3f},{by + 0.35 * r * ny:.3f} "
                           f"L{bx - 0.35 * r * nx:.3f},{by - 0.35 * r * ny:.3f} Z")
    for k, v in (("fill", "#000"), ("stroke", "none")):
        head.setAttribute(k, v)
    g.appendChild(head)
    t = doc.createElement("text")
    t.setAttribute("x", f"{cx + (r + 3.2) * dx:.3f}")
    t.setAttribute("y", f"{cy + (r + 3.2) * dy + 1.3:.3f}")  # +1.3: about half the cap height, so the N is centred
    t.setAttribute("style", "font-size: 3.5px; font-weight: bold; text-anchor: middle;")
    t.appendChild(doc.createTextNode("N"))
    g.appendChild(t)
    return g


def doors_by_storey(ifc):
    """{storey GlobalId: GlobalIds of the doors standing on it}, by height. The engine draws every door on every plan
    (a swing from the floor below showed up on the plan above), so a plan keeps only its own."""
    import ifcopenshell.geom
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.unit as uu
    unit = uu.calculate_unit_scale(ifc)
    levels = {st.GlobalId: float(up.get_local_placement(st.ObjectPlacement)[2][3]) * unit for st in ifc.by_type("IfcBuildingStorey")}
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    out = {guid: set() for guid in levels}
    for door in ifc.by_type("IfcDoor"):
        if not door.Representation or not levels:
            continue
        foot = min(ifcopenshell.geom.create_shape(settings, door).geometry.verts[2::3])
        own = max((z for z in levels.values() if z <= foot + 0.3), default=min(levels.values()))
        for guid, z in levels.items():
            if abs(z - own) < 1e-3:
                out[guid].add(door.GlobalId)
    return out


def past_the_walls(root, ifc, model):
    """Do the sections the engine drew miss the building? It cuts through the middle of all there is, so something long outside, like a
    ramp, pulls them out of it. Returns where a speck has to stand (mm) to bring that middle back into the walls, or None."""
    planes = [np.array(json.loads(g.getAttribute("ifc:plane"))) for g in root.childNodes if g.nodeType == 1 and g.getAttribute("class") == "section"
              and g.getAttribute("ifc:name") not in FACADE]
    walls = [v for v in (np.asarray(model.mesh(w)[0], float) for w in ifc.by_type("IfcWall") if w.Representation) if len(v)]
    if not walls or not planes:
        return None
    lo, hi = np.min([v.min(axis=0) for v in walls], axis=0), np.max([v.max(axis=0) for v in walls], axis=0)
    inset, fine = np.minimum(500, (hi - lo) / 4), True
    for m in planes:
        k = int(np.argmax(abs(m[:2, 2])))
        fine = fine and lo[k] + inset[k] < m[k, 3] * 1000 < hi[k] - inset[k]
    if fine:
        return None
    all_of_it = [np.asarray(v, float) for _, v, _ in everything(model)]
    low, high, middle = np.min([v.min(axis=0) for v in all_of_it], axis=0), np.max([v.max(axis=0) for v in all_of_it], axis=0), (lo + hi) / 2
    return [*(float(2 * c - (a if c - a > b - c else b)) for a, b, c in zip(low[:2], high[:2], middle[:2])), float(low[2])]


def with_speck(ifc, at):
    """A copy of the model with a 1 mm box standing at a point (mm)."""
    import ifcopenshell
    import ifcopenshell.util.unit as uu
    copy = ifcopenshell.file.from_string(ifc.to_string())
    k = 0.001 / uu.calculate_unit_scale(copy)
    corner = lambda x, y: copy.createIfcCartesianPoint((x * k, y * k))  # noqa: E731
    ring = copy.createIfcPolyline([corner(*p) for p in ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))])
    place = copy.createIfcAxis2Placement3D(copy.createIfcCartesianPoint([c * k for c in at]))
    solid = copy.createIfcExtrudedAreaSolid(copy.createIfcArbitraryClosedProfileDef("AREA", None, ring), None, copy.createIfcDirection((0.0, 0.0, 1.0)), 1.0 * k)
    solid.Position = copy.createIfcAxis2Placement3D(copy.createIfcCartesianPoint((0.0, 0.0, 0.0)))
    body = next(r.ContextOfItems for w in copy.by_type("IfcWall") if w.Representation for r in w.Representation.Representations if r.RepresentationIdentifier == "Body")
    speck = copy.create_entity("IfcBuildingElementProxy", GlobalId=ifcopenshell.guid.new(), ObjectPlacement=copy.createIfcLocalPlacement(None, place),
                               Representation=copy.createIfcProductDefinitionShape(None, None, [copy.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])]))
    copy.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(), RelatedElements=[speck],
                       RelatingStructure=copy.by_type("IfcBuildingStorey")[0])  # the engine counts only what is in a storey
    return copy


def without_speck(g, at, scale):
    """Take the speck off a section again. The engine names what it cuts, but not the lines of what stands beyond, so by its place."""
    plane, page = np.array(json.loads(g.getAttribute("ifc:plane"))), np.array(json.loads(g.getAttribute("ifc:matrix3")))
    q = np.array(at) - plane[:3, 3] * 1000
    x, y = page[0][2] + q @ plane[:3, 0] / scale, page[1][2] - q @ plane[:3, 1] / scale
    for path in g.getElementsByTagName("path"):
        nums = np.array([float(n) for n in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", path.getAttribute("d"))])
        if len(nums) % 2 == 0 and len(nums) and np.all(abs(nums.reshape(-1, 2) - (x, y)) < 0.02 + 2 / scale):
            path.parentNode.removeChild(path)


def from_engine(settings, ifc):
    """What the drawing engine makes of a model, as a parsed SVG."""
    import ifcopenshell.draw as draw
    svg = draw.main(settings, [ifc])
    if isinstance(svg, str):
        svg = svg.encode("utf-8")
    return minidom.parseString(re.sub(rb"&amp;#(\d+);", rb"&#\1;", svg)).documentElement


def engine_views(ifc, model, views, scale, own_doors, stairs, north, pipes, solids=((), ()), beams=None, openings=None, machines=(), slopes=()):
    """Every view as the engine draws it at a scale, cleaned up, in sheet order: (the SVG's attributes, its defs and
    styles, [(group, (kind, name, storey), names of redrawn elements)])."""
    import ifcopenshell.draw as draw
    flags = {VIEW_FLAGS[k]: k in views for k in VIEW_FLAGS}
    settings = draw.draw_settings(width=4000.0, height=4000.0, scale=1.0 / scale, cells=False, space_names=True,
                                  space_areas=True, door_arcs=True, **flags)
    root = from_engine(settings, ifc)
    aside = past_the_walls(root, ifc, model) if "sections" in views else None
    if aside:
        settings.auto_elevation = settings.auto_floorplan = False
        cut_there = lambda r: {g.getAttribute("ifc:name"): g for g in r.childNodes if g.nodeType == 1 and g.getAttribute("class") == "section"  # noqa: E731
                               and g.getAttribute("ifc:name") not in FACADE}
        new = cut_there(from_engine(settings, with_speck(ifc, aside)))
        for name, g in cut_there(root).items():
            without_speck(new[name], aside, scale)
            root.replaceChild(root.ownerDocument.importNode(new[name], True), g)
    keep = [n for n in root.childNodes if n.nodeType == 1 and n.tagName in ("defs", "style")]
    found = []
    for g in [n for n in root.childNodes if n.nodeType == 1 and n.tagName == "g"]:
        info = view_info(g, north)
        if not info or info[0] + "s" not in views:  # the engine draws plans whether asked to or not
            continue
        if info[0] == "plan" and (lambda low, _, level: low <= level + 1)(*above(model, g, info[2])):
            continue  # nothing on this storey: the engine cuts it at height 0, and what it shows is another floor
        for part in g.getElementsByTagName("g") if info[0] == "plan" else ():
            guid = part.getAttribute("ifc:guid")
            if part.getAttribute("class") == "IfcDoor" and guid not in own_doors.get(info[2], ()):
                part.parentNode.removeChild(part)
            elif guid in stairs:
                part.setAttribute("class", part.getAttribute("class") + " blender-mcp-stair")
        redrawn = redraw_tangled(model, g, scale) if info[0] != "elevation" else []
        if solids[0]:
            equipment.drop_strips(g, *solids, json.loads(g.getAttribute("ifc:plane")), json.loads(g.getAttribute("ifc:matrix3")), scale)
        equipment.outline(ifc, g)
        if openings and info[0] == "plan":
            low, high, _ = above(model, g, info[2])
            highs, kinds = highwindows.drawn(g, openings, low, high, on_plan(g, scale))
            if kinds:
                highs.setAttribute("data-kinds", " ".join(kinds))
                g.appendChild(highs)
        if slopes and info[0] == "plan":
            arrows = rampplan.drawn(g.ownerDocument, slopes, info[2], above(model, g, info[2])[0], on_plan(g, scale))
            if arrows.childNodes:
                g.appendChild(arrows)
        if beams and info[0] == "plan":
            low, high, _ = above(model, g, info[2])
            dashed = beamplan.drawn(g.ownerDocument, beams, low, high, on_plan(g, scale))
            if dashed.childNodes:
                g.appendChild(dashed)
        if pipes and info[0] == "plan":
            show_pipes(g, info[2], pipes, model, scale)
        if machines and info[0] == "plan" and scale <= schedule.FINEST_WITHOUT_TAGS:  # here, so that dimensions and tags keep clear of them
            named = equipnames.names(g.ownerDocument, g, "plan", above(model, g, info[2])[2], machines, everything(model), scale, words_on(g, 2.5, 0.6))
            if named:
                g.appendChild(named)
        if paper_points(g):
            found.append((g, info, redrawn))
    order = {"plan": 0, "elevation": 1, "section": 2}
    found.sort(key=lambda f: order[f[1][0]])
    return dict(root.attributes.items()), keep, found


def pieces_of(path):
    """A path's straight pieces: [((x, y), (x, y))]."""
    out = []
    for part in path.split("M")[1:]:
        pts = path_points("M" + part)
        if pts is None:  # the engine draws swings as straight pieces too, so this is rare
            continue
        out += list(zip(pts, pts[1:] + (pts[:1] if part.rstrip().endswith(("Z", "z")) else [])))
    return out


def corners(t, size, letter):
    """The outline that a text takes."""
    said = t.getElementsByTagName("tspan") or [t]
    x, y = float(t.getAttribute("x")), float(t.getAttribute("y"))
    half = max(len("".join(c.data for c in s.childNodes if c.nodeType == 3)) for s in said) * letter * size / 2 + 0.2
    up, down = (size, 0.3) if said == [t] else (1.4 * size * len(said) / 2 + 0.3,) * 2
    turn = re.search(r"rotate\(([-\d.]+)", t.getAttribute("transform"))
    a = math.radians(float(turn.group(1))) if turn else 0.0
    return [(x + u * math.cos(a) - v * math.sin(a), y + u * math.sin(a) + v * math.cos(a))
            for u, v in ((-half, -up), (half, -up), (half, down), (-half, down))]


def words_on(node, size, letter):
    """The outlines that the texts under node take: [corners]."""
    return [corners(t, size, letter) for t in node.getElementsByTagName("text")]


def on_plan(g, scale):
    """Where a world point (mm) stands on the paper of a plan's group."""
    plane, page = json.loads(g.getAttribute("ifc:plane")), json.loads(g.getAttribute("ifc:matrix3"))
    return lambda q: (page[0][2] + sum((v - plane[i][3] * 1000) * plane[i][0] for i, v in enumerate(q[:2])) / scale,
                      page[1][2] - sum((v - plane[i][3] * 1000) * plane[i][1] for i, v in enumerate(q[:2])) / scale)


def above(model, g, storey):
    """Between which heights a plan shows things dashed, from its cut to the next floor, and its own floor's height (world mm)."""
    import ifcopenshell.util.placement as up
    level = float(up.get_local_placement(model.ifc.by_guid(storey).ObjectPlacement)[2][3]) * model.unit
    return json.loads(g.getAttribute("ifc:plane"))[2][3] * 1000, min((z for z, _ in model.storeys if z > level + 1), default=math.inf), level


def show_pipes(g, storey, lines, model, scale):
    """Add to a plan what the engine leaves out of it: the pipes between its cut and the next floor, dashed, and beside every line of
    pipe and every valve on this storey its name. In the plan's own group, so that dimensions and tags keep clear of both."""
    (cut, top, level), spot, doc = above(model, g, storey), on_plan(g, scale), g.ownerDocument
    solids, others, taken = [], [], words_on(g, 2.5, 0.6)
    for part in g.getElementsByTagName("g"):
        what = part.getAttribute("class")
        edges = [e for p in part.childNodes if p.nodeName == "path" for e in pieces_of(p.getAttribute("d"))]
        if part.getAttribute("ifc:guid") and not what.startswith(("IfcSpace", "IfcDoor", "IfcWindow", "IfcStair")) and "blender-mcp-stair" not in what:
            solids.append(edges)
        elif not what.startswith("IfcSpace"):
            others += edges
    shapes = {ln["guid"]: pipeplan.union([pipeplan.piece(v, f, cut, top) for v, f, _ in ln["parts"]]) for ln in lines}
    dashed = pipeplan.drawn(doc, shapes, spot)
    others += [e for p in dashed.getElementsByTagName("path") for e in pieces_of(p.getAttribute("d"))]
    named = []
    for ln in lines if scale <= schedule.FINEST_WITHOUT_TAGS else ():
        at = pipeplan.places_for(ln, level, top, spot) if ln["text"] else None
        if at and (at["straights"] or at["spots"]):
            named.append({"text": ln["text"], "guid": ln["guid"], **at})
        for v in ln["valves"]:
            middles = v["mesh"][0][v["mesh"][1]].mean(1)
            paper = np.array([spot(q) for q in np.concatenate([v["mesh"][0], middles]) if level < q[2] < top])
            if v["text"] and len(paper):
                named.append({"text": v["text"], "guid": v["guid"], "line": ln["guid"], "straights": [], "spots": [], "boxes": [(*paper.min(0), *paper.max(0))],
                              "on": pipeplan.nearest_middle(paper)})
    placed = pipeplan.place(named, solids, others, taken)
    levels = [{"text": f"CL {round(s['z'] - level)}", "guid": ln["guid"], **pipeplan.places_for(s, level, top, spot)}
              for ln in lines for s in (ln["levels"] if scale <= schedule.FINEST_WITHOUT_TAGS else ())]
    heights = with_heights(g, levels, placed, solids, others, taken)
    if dashed.childNodes:
        g.appendChild(dashed)
    for group in name_groups(doc, placed, heights):
        g.appendChild(group)


def with_heights(g, levels, placed, solids, others, taken):
    """The heights of a view's level pipes, placed; those without room are written down in the view's group for make() to report."""
    heights, left_out = pipeplan.heights(levels, placed, solids, others, taken)
    if left_out:
        g.setAttribute("data-no-height", json.dumps(left_out))
    return heights


def name_groups(doc, placed, heights=()):
    """Placed names as drawn: a group for the lines of pipe, one for the valves and one for the heights, those that have any."""
    lines, valves = [t for t in placed if t and "line" not in t], [t for t in placed if t and "line" in t]
    return [pipeplan.labels(doc, t, kind) for t, kind in ((lines, "pipe"), (valves, "valve"), (heights, "height")) if t]


def strip(a, b):
    """A thin box along the line a-b, for what may not be covered."""
    long = math.dist(a, b)
    x, y = (-0.2 * (b[1] - a[1]) / long, 0.2 * (b[0] - a[0]) / long) if long > 1e-6 else (0.2, 0.2)
    return [(a[0] + x, a[1] + y), (b[0] + x, b[1] + y), (b[0] - x, b[1] - y), (a[0] - x, a[1] - y)]


def dims_taken(dims):
    """The outlines that dimensions take: their numbers and their lines."""
    return words_on(dims, dimensions.TEXT, 0.556) + [strip(a, b) for p in dims.getElementsByTagName("path") for a, b in pieces_of(p.getAttribute("d")) if math.dist(a, b) > 1e-6]


def name_view(doc, g, kind, dims, lines, parts, scale, storeys):
    """The names on an elevation or a section, clear of its dimensions: one for every line of pipe and every valve it shows (a list of
    groups), and the height of every level stretch. parts: [(id, verts, faces)] of everything in the model, world mm."""
    plane, page = json.loads(g.getAttribute("ifc:plane")), json.loads(g.getAttribute("ifc:matrix3"))
    hi = 0.0 if kind == "section" else math.inf
    spot = lambda q: (page[0][2] + q[0] / scale, page[1][2] - q[1] / scale)  # noqa: E731
    blockers = pipeviews.Blockers([(i, pipeviews.turned(v, plane), f) for i, v, f in parts])
    solids, others = [], []
    for part in g.getElementsByTagName("g"):
        edges = [e for p in part.childNodes if p.nodeName == "path" for e in pieces_of(p.getAttribute("d"))]
        if part.getAttribute("ifc:guid") and "blender-mcp-equipment" not in part.getAttribute("class"):
            solids.append(edges)
        else:
            others += edges
    taken = words_on(g, 2.5, 0.6) + dims_taken(dims)
    named, levels = [], []
    for ln in lines:
        if not ln["text"]:
            continue
        for s in ln["levels"]:
            floor = max((z for z, _ in storeys if z <= s["z"] + 1), default=min((z for z, _ in storeys), default=0.0))
            levels.append({"text": f"CL {round(s['z'] - floor)}", "guid": ln["guid"],
                           **pipeviews.places({"ids": ln["ids"], "parts": [(pipeviews.turned(v, plane), f, True) for v, f, _ in s["parts"]]}, blockers, spot, hi)})
        at = pipeviews.places({**ln, "parts": [(pipeviews.turned(v, plane), f, straight) for v, f, straight in ln["parts"]]}, blockers, spot, hi)
        if at["straights"] or at["spots"]:
            named.append({"text": ln["text"], "guid": ln["guid"], **at})
        for v in ln["valves"]:
            shows = v["text"] and pipeviews.box_of(v["id"], (pipeviews.turned(v["mesh"][0], plane), v["mesh"][1]), blockers, spot, hi)
            if shows:
                named.append({"text": v["text"], "guid": v["guid"], "line": ln["guid"], "straights": [], "spots": [], "boxes": [shows[0]], "on": shows[1]})
    placed = pipeplan.place(named, solids, others, taken)
    return name_groups(doc, placed, with_heights(g, levels, placed, solids, others, taken))


def tag_view(doc, g, storey, dims, listed, scale):
    """The tags of one plan (a group, or None): one beside every door and window it shows, and beside those in its storey's
    walls that are above its cut. listed: (rows, items) of the schedule."""
    marks = {guid: r["mark"] for r in listed[0] for guid in r["guids"]}
    spot = on_plan(g, scale)
    shown = {p.getAttribute("ifc:guid") for p in g.getElementsByTagName("g") if p.getElementsByTagName("path")}
    here = [it for it in listed[1] if it["guid"] in shown or it["storey_guid"] == storey and it["in_wall"]]
    solids, shapes = [], []
    for part in g.getElementsByTagName("g"):
        what = part.getAttribute("class")
        cut = [e for p in part.childNodes if p.nodeName == "path" for e in pieces_of(p.getAttribute("d"))]
        if what.startswith(("IfcWall", "IfcColumn")):
            solids.append(cut)
        elif not what.startswith(("IfcSpace", "IfcSlab", "IfcRoof", "IfcCovering")):
            shapes += cut
    lines = [e for p in dims.getElementsByTagName("path") for e in pieces_of(p.getAttribute("d"))]
    taken = words_on(g, 2.5, 0.6) + words_on(dims, dimensions.TEXT, 0.556)
    placed = schedule.place([{"mark": marks[it["guid"]], "quad": [spot(c) for c in it["foot"]]} for it in here], solids, lines, taken, shapes)
    drawn = [{**t, "mark": marks[it["guid"]], "kind": it["kind"], "high": it["guid"] not in shown} for t, it in zip(placed, here) if t]
    return schedule.tags(doc, drawn) if drawn else None


def everything(model, pipes=()):
    """[(id, verts, faces)] of every element with a shape, world mm. pipes: pipeplan.collect(), whose finer meshes are used."""
    in_line, parts = {i: p for ln in pipes for i, p in zip(ln["ids"], ln["parts"])}, []
    for el in model.ifc.by_type("IfcElement"):
        if el.Representation and not el.is_a("IfcFeatureElement"):
            verts, faces = in_line[el.id()][:2] if el.id() in in_line else model.mesh(el)
            if len(faces):
                parts.append((el.id(), verts, faces))
    return parts


def lay_out(found, model, scale, north, dimensioned, listed=None, pipes=(), machines=()):
    """What stands around each view: [{"doc", "dims" (group), "tags" (group or None), "names" (groups), "arrow", "box" (paper, all of it), "bare" (paper, the view)}]."""
    out, parts = [], []
    if (machines or any(ln["text"] for ln in pipes)) and scale <= schedule.FINEST_WITHOUT_TAGS and any(info[0] != "plan" for _, info, _ in found):
        parts = everything(model, pipes)
    for g, (kind, _, storey), _ in found:
        doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
        bare = box = extent(g)
        dims = dimensions.group(doc)
        if dimensioned:
            around = dimensions.add(doc, dims, kind, g, model, paper_points(g), scale)
            if around:
                box = (min(box[0], around[0]), min(box[1], around[1]), max(box[2], around[2]), max(box[3], around[3]))
        marked = tag_view(doc, g, storey, dims, listed, scale) if listed and kind == "plan" and scale <= schedule.FINEST_WITHOUT_TAGS else None
        if marked:
            for t in marked.childNodes:
                around = extent(t)
                for c in t.getElementsByTagName("circle"):
                    x, y, r = (float(c.getAttribute(k)) for k in ("cx", "cy", "r"))
                    around = (x - r, y - r, x + r, y + r)
                box = (min(box[0], around[0]), min(box[1], around[1]), max(box[2], around[2]), max(box[3], around[3]))
        names = name_view(doc, g, kind, dims, pipes, parts, scale, model.storeys) if parts and kind != "plan" else []
        if machines and parts and kind != "plan":
            taken = words_on(g, 2.5, 0.6) + [w for n in names for w in words_on(n, pipeplan.TEXT, 0.58)] + dims_taken(dims)
            taken += [strip(a, b) for n in names for p in n.getElementsByTagName("path") for a, b in pieces_of(p.getAttribute("d"))]
            named = equipnames.names(doc, g, kind, None, machines, parts, scale, taken)
            names += [named] if named else []
        for n in names:
            around = extent(n)
            box = (min(box[0], around[0]), min(box[1], around[1]), max(box[2], around[2]), max(box[3], around[3]))
        arrow = None
        d = paper_north(g, north) if kind == "plan" and north is not None else None
        if d is not None:  # room for the arrow right of the plan's top corner
            arrow = (box[2] + MARGIN / 2 + NORTH_ARROW_R + 4, box[1] + NORTH_ARROW_R + 4, d)
            box = (box[0], box[1], arrow[0] + NORTH_ARROW_R + 4, max(box[3], arrow[1] + NORTH_ARROW_R + 4))
        out.append({"doc": doc, "dims": dims, "tags": marked, "names": names, "arrow": arrow, "box": box, "bare": bare})
    return out


def on_paper(draw_at, spec):
    """Draw the set and put it on paper: (scale, engine views, layouts, (size, width, height) or None for sheets cut to
    their drawings). draw_at(scale) -> (engine views, layouts)."""
    wanted, scale = spec.get("paper", "auto"), spec.get("scale")
    size = lambda b: (b[2] - b[0], b[3] - b[1])  # noqa: E731
    first = scale or 100
    drawn, laid = draw_at(first)
    needs = [size(v["box"]) for v in laid]
    if wanted == "fit" or not laid:
        return first, drawn, laid, None
    real = [((w * first, h * first), (n[0] - w, n[1] - h)) for v, n in zip(laid, needs) for w, h in [size(v["bare"])]]
    sheet = papers.choose(needs, wanted, TITLE_H)
    if sheet and (scale or wanted == "auto"):
        return first, drawn, laid, sheet
    if scale and wanted != "auto":
        raise ValueError(papers.too_big(real, needs, wanted, scale, TITLE_H))
    if scale:  # larger than A0 at the scale the job asked for
        return first, drawn, laid, None
    for s in papers.scales(real, wanted, TITLE_H):  # an estimate: numbers may need more room at another scale
        if s == first:
            if sheet:
                return first, drawn, laid, sheet
            continue
        if wanted == "auto" and s < first:
            continue
        drawn_, laid_ = draw_at(s)
        sheet_ = papers.choose([size(v["box"]) for v in laid_], wanted, TITLE_H)
        if sheet_:
            return s, drawn_, laid_, sheet_
    if wanted != "auto":
        raise ValueError(papers.too_big(real, needs, wanted, first, TITLE_H))
    return first, drawn, laid, None


def empty_sheet(doc, attributes, keep, css, x0, y0, w, h):
    """The document's svg element as a white sheet w x h mm, its top left corner at (x0, y0), with its styles."""
    new = doc.documentElement
    for k, v in attributes.items():
        new.setAttribute(k, v)
    new.setAttribute("viewBox", f"{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}")
    new.setAttribute("width", f"{w:.3f}mm")
    new.setAttribute("height", f"{h:.3f}mm")
    for n in keep:
        new.appendChild(doc.importNode(n, True))
    style = doc.createElement("style")
    style.appendChild(doc.createCDATASection(BLENDER_MCP_CSS + css))
    new.appendChild(style)
    bg = doc.createElement("rect")
    for k, v in (("x", f"{x0:.3f}"), ("y", f"{y0:.3f}"), ("width", f"{w:.3f}"), ("height", f"{h:.3f}"), ("fill", "#fff")):
        bg.setAttribute(k, v)
    new.appendChild(bg)
    return new


def isometrics(ifc, spec, sheet_size, north):
    """One sheet per line of pipe: [(line, its document, what isometric.sheet() gave)], and why others have none: {name: why}. The lines this
    job made, or every one in the model when the job asks for isometrics itself. A3 or larger, unless the job names a paper size."""
    lines, left = isometric.collect(ifc, None if spec.get("isometrics") else set(pipework.RUNS))
    first = spec["paper"] if spec.get("paper") in papers.SIZES else "A3"
    out = []
    for line in lines:
        doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
        try:
            out.append((line, doc, isometric.sheet(doc, line, first, north, TITLE_H, BLOCK_W)))
        except isometric.TooLong as exc:
            left[line["name"]] = str(exc)
    return out, left


def make(ifc, folder, spec, job_id, model_name):
    """Write drawing-<view>.svg files into folder; returns what native.json records about them."""
    spec = spec if isinstance(spec, dict) else {}
    views = spec.get("views", list(VIEW_FLAGS))
    north = true_north(ifc)
    own_doors = doors_by_storey(ifc) if "plans" in views else {}
    stairs = {p.GlobalId for st in [*ifc.by_type("IfcStair"), *ifc.by_type("IfcRamp")] for p in [st, *(q for r in st.IsDecomposedBy for q in r.RelatedObjects)]}
    model = dimensions.Model(ifc)
    items = schedule.collect(ifc, model) if spec.get("schedule", "plans" in views) else []
    listed = (schedule.rows(items), items) if items else None
    pipes = pipeplan.collect(ifc) if views else []
    solids = equipment.solids(ifc, model)
    beams = beamplan.collect(ifc, model) if "plans" in views else {}
    openings = highwindows.collect(ifc, model) if "plans" in views else {}
    slopes = rampplan.collect(ifc, model) if "plans" in views else []
    machines = equipnames.collect(ifc, model, every=bool(spec.get("equipment"))) if views and spec.get("equipment", bool(equipnames.PLACED)) else []

    def draw_at(scale):
        drawn = engine_views(ifc, model, views, scale, own_doors, stairs, north, pipes, solids, beams, openings, machines, slopes)
        return drawn, lay_out(drawn[2], model, scale, north, spec.get("dimensions", True), listed, pipes, machines)
    scale, (attributes, keep, found), laid, sheet_size = on_paper(draw_at, spec)
    border = papers.BORDER if sheet_size else FRAME
    tables = []
    if listed:
        schedule.write_csv(folder / "schedule.csv", listed[0])
        tables = schedule.pages(listed[0], sheet_size[2] - 2 * (border + papers.PAD) - TITLE_H if sheet_size else math.inf)
    runs, too_long = isometrics(ifc, spec, sheet_size, north) if spec.get("isometrics", bool(pipework.RUNS)) else ([], {})
    machine_rows = equipnames.rows(machines)
    if machine_rows:
        equipnames.write_csv(folder / "equipment.csv", machine_rows)
    lists = equipnames.pages(machine_rows, sheet_size[2] - 2 * (border + papers.PAD) - TITLE_H if sheet_size else math.inf) if machine_rows else []
    total, out, used = len(found) + len(tables) + len(lists) + len(runs), [], set()
    for sheet, ((g, (kind, name, storey), redrawn), lay) in enumerate(zip(found, laid), 1):
        file = f"drawing-{slug(name)}.svg"
        n = 2
        while file in used:
            file = f"drawing-{slug(name)}-{n}.svg"
            n += 1
        used.add(file)
        doc, box, arrow = lay["doc"], lay["box"], lay["arrow"]
        if sheet_size:
            w, h = sheet_size[1:]
            y0 = (box[1] + box[3]) / 2 - (h - TITLE_H) / 2  # in the middle of the frame above the title block
        else:
            w = max(box[2] - box[0] + 2 * (MARGIN + FRAME), SHEET_W)
            h = box[3] - box[1] + 2 * (MARGIN + FRAME) + TITLE_H
            y0 = box[1] - MARGIN - FRAME
        x0 = (box[0] + box[2] - w) / 2
        new = empty_sheet(doc, attributes, keep, dimensions.CSS + schedule.CSS + (pipeplan.CSS if pipes or machines else "") + (beamplan.CSS if kind == "plan" and beams else "") + (rampplan.CSS if kind == "plan" and slopes else "") + (highwindows.CSS if kind == "plan" and openings else "") + (ELEVATION_CSS if kind == "elevation" else ""), x0, y0, w, h)
        new.appendChild(doc.importNode(g, True))
        if lay["dims"].childNodes:
            new.appendChild(lay["dims"])
        if lay["tags"]:
            new.appendChild(lay["tags"])
        for names in lay["names"]:
            new.appendChild(names)
        says = []
        if kind == "plan" and lay["dims"].childNodes:
            walls = any(n_.getAttribute("class").startswith("IfcWall") for n_ in new.getElementsByTagName("g"))
            says.append(PLAN_NOTE if walls else COLUMNS_NOTE)
            if any("angled" in n_.getAttribute("class").split() for n_ in lay["dims"].getElementsByTagName("g")):
                kinds = [n_.getAttribute("class").split() for n_ in lay["dims"].getElementsByTagName("g")]
                says += [ANGLED_NOTE] if any("angled" in k and "curved" not in k for k in kinds) else []
                says += [CURVED_NOTE] if any("curved" in k for k in kinds) else []
        dashed = [k for n_ in g.getElementsByTagName("g") for k in n_.getAttribute("data-kinds").split()]
        dashed += [what for what, name in (("beams", "blender-mcp-overbeam"), ("pipes", "blender-mcp-overhead")) if any(n_.getAttribute("class") == name for n_ in g.getElementsByTagName("g"))]
        if dashed:
            says.append(pipeplan.NOTE.format(" and ".join([", ".join(dashed[:-1]), dashed[-1]] if dashed[1:] else dashed)))
        if any(n_.getAttribute("class") == "blender-mcp-height-label" for n_ in new.getElementsByTagName("g")):
            says.append(pipeplan.HEIGHTS_NOTE)
        if says:
            note = doc.createElement("text")
            for k, v in (("class", "blender-mcp-note"), ("x", f"{x0 + border + 2:.3f}"), ("y", f"{y0 + h - border - TITLE_H - 1.5:.3f}")):
                note.setAttribute(k, v)
            note.appendChild(doc.createTextNode(" ".join(says)))
            new.appendChild(note)
        if arrow:
            new.appendChild(north_arrow(doc, arrow[0], arrow[1], arrow[2], north))
        new.appendChild(title_block(doc, x0 + border, y0 + border, x0 + w - border, y0 + h - border, name,
                                    title_fields(ifc, spec, scale, sheet, total), f"{model_name}   job {job_id}", scale))
        (folder / file).write_text(doc.toxml(), encoding="utf-8")
        tagged = {e.getAttribute("ifc:guid") for e in g.getElementsByTagName("g") if e.getAttribute("ifc:guid")}
        view = {"file": file, "kind": kind, "name": name, "storey": storey, "elements": len(tagged),
                "paper_mm": [round(w, 1), round(h, 1)]}
        if north is not None and kind == "elevation":
            sx, sy, _ = FACADE_SIDE[FACADE[g.getAttribute("ifc:name")]]
            view["facing_deg"] = round(bearing(sx, sy, north), 2)
        if redrawn:
            view["redrawn"] = redrawn
        if g.getAttribute("data-no-height"):
            view["no_height"] = json.loads(g.getAttribute("data-no-height"))
        if g.getAttribute("data-no-name"):
            view["no_name"] = json.loads(g.getAttribute("data-no-name"))
        if arrow:
            view["north_arrow"] = True
        out.append(view)
    kinds = [k for k in ("door", "window") if listed and any(r["kind"] == k for r in listed[0])]
    for n, page in enumerate(tables, 1):
        name = " and ".join(kinds).capitalize() + " schedule" + (f" {n}" if len(tables) > 1 else "")
        w, h = sheet_size[1:] if sheet_size else (schedule.WIDE + 2 * (MARGIN + FRAME), schedule.tall(page) + 2 * (MARGIN + FRAME) + TITLE_H)
        pad = papers.PAD if sheet_size else MARGIN
        doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
        new = empty_sheet(doc, attributes, [], schedule.CSS, 0.0, 0.0, w, h)
        new.appendChild(schedule.table(doc, page, border + pad, border + pad))
        fields = [f for f in title_fields(ifc, spec, scale, len(found) + n, total) if f[0] != "scale"]
        new.appendChild(title_block(doc, border, border, w - border, h - border, name, fields, f"{model_name}   job {job_id}", None))
        file = f"drawing-{slug(name)}.svg"
        (folder / file).write_text(doc.toxml(), encoding="utf-8")
        out.append({"file": file, "kind": "schedule", "name": name, "storey": None, "elements": 0, "paper_mm": [round(w, 1), round(h, 1)]})
    for n, page in enumerate(lists, 1):
        name = "Equipment list" + (f" {n}" if len(lists) > 1 else "")
        w, h = sheet_size[1:] if sheet_size else (schedule.WIDE + 2 * (MARGIN + FRAME), equipnames.tall(page) + 2 * (MARGIN + FRAME) + TITLE_H)
        pad = papers.PAD if sheet_size else MARGIN
        doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
        new = empty_sheet(doc, attributes, [], schedule.CSS, 0.0, 0.0, w, h)
        new.appendChild(equipnames.table(doc, page, border + pad, border + pad))
        note = doc.createElement("text")
        for k, v in (("class", "blender-mcp-note"), ("x", f"{border + 2:.3f}"), ("y", f"{h - border - TITLE_H - 1.5:.3f}")):
            note.setAttribute(k, v)
        note.appendChild(doc.createTextNode(equipnames.NOTE))
        new.appendChild(note)
        fields = [f for f in title_fields(ifc, spec, scale, len(found) + len(tables) + n, total) if f[0] != "scale"]
        new.appendChild(title_block(doc, border, border, w - border, h - border, name, fields, f"{model_name}   job {job_id}", None))
        file = f"drawing-{slug(name)}.svg"
        used.add(file)
        (folder / file).write_text(doc.toxml(), encoding="utf-8")
        out.append({"file": file, "kind": "equipment", "name": name, "storey": None, "elements": len(page), "paper_mm": [round(w, 1), round(h, 1)]})
    for n, (line, doc, drawn) in enumerate(runs, 1):
        name, (w, h) = f"{line['name']} isometric", drawn["size"]
        new = empty_sheet(doc, attributes, [], isometric.CSS, 0.0, 0.0, w, h)
        for g in drawn["groups"]:
            new.appendChild(g)
        note = doc.createElement("text")
        for k, v in (("class", "blender-mcp-note"), ("x", f"{papers.BORDER + 2:.3f}"), ("y", f"{h - papers.BORDER - TITLE_H - 1.5:.3f}")):
            note.setAttribute(k, v)
        note.appendChild(doc.createTextNode(drawn["note"]))
        new.appendChild(note)
        fields = [(k, label, "Not to scale" if k == "scale" else v) for k, label, v in title_fields(ifc, spec, scale, len(found) + len(tables) + len(lists) + n, total)]
        new.appendChild(title_block(doc, papers.BORDER, papers.BORDER, w - papers.BORDER, h - papers.BORDER, name, fields, f"{model_name}   job {job_id}", None))
        file, k = f"drawing-{slug(name)}.svg", 2
        while file in used:
            file, k = f"drawing-{slug(name)}-{k}.svg", k + 1
        used.add(file)
        (folder / file).write_text(doc.toxml(), encoding="utf-8")
        out.append({"file": file, "kind": "isometric", "name": name, "storey": None, "line": line["guid"], "elements": len(line["pieces"]),
                    "paper": drawn["paper"], "paper_mm": [round(w, 1), round(h, 1)]})
    result = {"scale": scale, "paper": sheet_size[0] if sheet_size else "fit", "views": out}
    if too_long:
        result["isometrics_left_out"] = too_long
    if north is not None:
        result["true_north_deg"] = round(north, 4)
    return result
