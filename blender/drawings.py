"""Drawings: floor plans, elevations and sections from the model with ifcopenshell.draw (the engine behind Bonsai's
drawings), one true-scale SVG per view (1 SVG unit = 1 mm of paper) with a title and a scale bar.

Elevations are named for the face they show (see FACADE: 0.9 swaps North and South). +Y is north unless the model
has a TrueNorth: then each face is named by its compass bearing (8 points) and every plan gets a north arrow.
ifcopenshell.draw writes every view into one SVG at the same page position, so the views are split here. Its cell
shading pass is off (`cells=False`): in this build it fails on raw SWIG ray hits. The SVG's own stylesheet gives text a
unitless font size, which browsers ignore (16 px labels), and door paths neither fill nor line, so doors and their swings
are invisible on plans; BLENDER_MCP_CSS fixes both. Space areas come out double-escaped
(`&amp;#178;`), fixed before parsing.
"""
import json
import math
import re
from xml.dom import minidom

VIEW_FLAGS = {"plans": "auto_floorplan", "elevations": "auto_elevation", "sections": "auto_section"}
MARGIN = 12.0  # mm of paper around a view
TITLE_H = 16.0  # mm of paper under a view for its title and scale bar

BLENDER_MCP_CSS = """
text { font-size: 2.5px; font-family: Arial, Helvetica, sans-serif; fill: #000; }
.IfcSpace text { text-anchor: middle; }
.IfcDoor path { stroke: #000; stroke-width: 0.25; fill: none; }
.blender-mcp-title text { text-anchor: start; }
.blender-mcp-title .t1 { font-size: 4px; font-weight: bold; }
.blender-mcp-title .t2 { font-size: 2.5px; fill: #333; }
.blender-mcp-title path { stroke: #000; stroke-width: 0.35; fill: none; }
.blender-mcp-scalebar rect { stroke: #000; stroke-width: 0.2; fill: #fff; }
.blender-mcp-scalebar rect.f { fill: #000; }
.blender-mcp-scalebar text { font-size: 2.2px; text-anchor: middle; }
"""

# The engine stands an elevation's plane just outside the walls, so it cuts whatever reaches further (a roof's overhang)
# and fills it black. On an elevation nothing is cut: those parts are outlines like the rest.
ELEVATION_CSS = """
g[class^="Ifc"] path { fill: #fff; stroke: #000; stroke-width: 0.18; }
"""

NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "view"


def path_points(d):
    """(x, y) pairs of a path made of M/L/Z commands only; None if it has curves or arcs."""
    if re.search(r"[AaCcQqSsTtHhVv]", d):
        return None
    nums = [float(n) for n in NUM.findall(d)]
    return list(zip(nums[0::2], nums[1::2]))


def extent(node):
    """Paper bounding box (x0, y0, x1, y1) of the paths and texts under node, or None."""
    xs, ys = [], []
    for p in node.getElementsByTagName("path"):
        pts = path_points(p.getAttribute("d"))
        if pts is None:  # an arc (door swing): take its numbers as points, close enough for cropping
            nums = [float(n) for n in NUM.findall(p.getAttribute("d"))]
            pts = list(zip(nums[0::2], nums[1::2]))
        xs += [x for x, _ in pts]
        ys += [y for _, y in pts]
    for t in node.getElementsByTagName("text"):
        try:
            x, y = float(t.getAttribute("x")), float(t.getAttribute("y"))
        except ValueError:
            continue
        lines = max(1, len(t.getElementsByTagName("tspan")))
        xs += [x - 8, x + 8]
        ys += [y - 3 * lines, y + 3 * lines]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def nice_length_m(paper_mm, scale):
    """A round scale-bar length in metres that takes at most about paper_mm of paper."""
    best = 1.0
    for m in (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500):
        if m * 1000 / scale <= paper_mm:
            best = m
    return best


def title_block(doc, x0, y, width, title, subtitle, scale):
    g = doc.createElement("g")
    g.setAttribute("class", "blender-mcp-title")
    line = doc.createElement("path")
    line.setAttribute("d", f"M{x0:.2f},{y:.2f} L{x0 + width:.2f},{y:.2f}")
    g.appendChild(line)
    for cls, dy, text in (("t1", 6.0, title), ("t2", 11.0, subtitle)):
        t = doc.createElement("text")
        t.setAttribute("class", cls)
        t.setAttribute("x", f"{x0:.2f}")
        t.setAttribute("y", f"{y + dy:.2f}")
        t.appendChild(doc.createTextNode(text))
        g.appendChild(t)
    bar = doc.createElement("g")
    bar.setAttribute("class", "blender-mcp-scalebar")
    metres = nice_length_m(min(50.0, width * 0.4), scale)
    seg = metres * 1000 / scale / 4
    bx = x0 + width - 4 * seg
    for i in range(4):
        r = doc.createElement("rect")
        r.setAttribute("x", f"{bx + i * seg:.3f}")
        r.setAttribute("y", f"{y + 4:.2f}")
        r.setAttribute("width", f"{seg:.3f}")
        r.setAttribute("height", "1.2")
        if i % 2 == 0:
            r.setAttribute("class", "f")
        bar.appendChild(r)
    for i, label in ((0, "0"), (4, f"{metres:g} m")):
        t = doc.createElement("text")
        t.setAttribute("x", f"{bx + i * seg:.3f}")
        t.setAttribute("y", f"{y + 8.5:.2f}")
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


def make(ifc, folder, spec, job_id, model_name):
    """Write drawing-<view>.svg files into folder; returns what native.json records about them."""
    import ifcopenshell.draw as draw
    views = spec.get("views", list(VIEW_FLAGS)) if isinstance(spec, dict) else list(VIEW_FLAGS)
    scale = spec.get("scale", 100) if isinstance(spec, dict) else 100
    flags = {VIEW_FLAGS[k]: k in views for k in VIEW_FLAGS}
    settings = draw.draw_settings(width=4000.0, height=4000.0, scale=1.0 / scale, cells=False, space_names=True,
                                  space_areas=True, door_arcs=True, **flags)
    svg = draw.main(settings, [ifc])
    if isinstance(svg, str):
        svg = svg.encode("utf-8")
    svg = re.sub(rb"&amp;#(\d+);", rb"&#\1;", svg)
    north = true_north(ifc)
    source = minidom.parseString(svg)
    root = source.documentElement
    groups = [n for n in root.childNodes if n.nodeType == 1 and n.tagName == "g"]
    keep = [n for n in root.childNodes if n.nodeType == 1 and n.tagName in ("defs", "style")]
    out, used = [], set()
    own_doors = doors_by_storey(ifc) if "plans" in views else {}
    for g in groups:
        info = view_info(g, north)
        if info and info[0] == "plan":
            for d in [d for d in g.getElementsByTagName("g") if d.getAttribute("class") == "IfcDoor"]:
                if d.getAttribute("ifc:guid") not in own_doors.get(info[2], ()):
                    d.parentNode.removeChild(d)
        box = extent(g)
        if not info or not box:
            continue
        kind, name, storey = info
        arrow = None
        if kind == "plan" and north is not None:
            d = paper_north(g, north)
            if d is not None:  # room for the arrow right of the plan's top corner
                arrow = (box[2] + MARGIN / 2 + NORTH_ARROW_R + 4, box[1] + NORTH_ARROW_R + 4, d)
                box = (box[0], box[1], arrow[0] + NORTH_ARROW_R + 4, max(box[3], arrow[1] + NORTH_ARROW_R + 4))
        file = f"drawing-{slug(name)}.svg"
        n = 2
        while file in used:
            file = f"drawing-{slug(name)}-{n}.svg"
            n += 1
        used.add(file)
        x0, y0 = box[0] - MARGIN, box[1] - MARGIN
        w = box[2] - box[0] + 2 * MARGIN
        h = box[3] - box[1] + 2 * MARGIN + TITLE_H
        doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
        new = doc.documentElement
        for k, v in root.attributes.items():
            new.setAttribute(k, v)
        new.setAttribute("viewBox", f"{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}")
        new.setAttribute("width", f"{w:.3f}mm")
        new.setAttribute("height", f"{h:.3f}mm")
        for n_ in keep:
            new.appendChild(doc.importNode(n_, True))
        style = doc.createElement("style")
        style.appendChild(doc.createCDATASection(BLENDER_MCP_CSS + (ELEVATION_CSS if kind == "elevation" else "")))
        new.appendChild(style)
        bg = doc.createElement("rect")
        for k, v in (("x", f"{x0:.3f}"), ("y", f"{y0:.3f}"), ("width", f"{w:.3f}"), ("height", f"{h:.3f}"), ("fill", "#fff")):
            bg.setAttribute(k, v)
        new.appendChild(bg)
        new.appendChild(doc.importNode(g, True))
        if arrow:
            new.appendChild(north_arrow(doc, arrow[0], arrow[1], arrow[2], north))
        new.appendChild(title_block(doc, box[0], box[3] + MARGIN - 4, box[2] - box[0], name,
                                    f"Scale 1:{scale}   {model_name}   job {job_id}", scale))
        (folder / file).write_text(doc.toxml(), encoding="utf-8")
        tagged = {e.getAttribute("ifc:guid") for e in g.getElementsByTagName("g") if e.getAttribute("ifc:guid")}
        view = {"file": file, "kind": kind, "name": name, "storey": storey, "elements": len(tagged),
                "paper_mm": [round(w, 1), round(h, 1)]}
        if north is not None and kind == "elevation":
            sx, sy, _ = FACADE_SIDE[FACADE[g.getAttribute("ifc:name")]]
            view["facing_deg"] = round(bearing(sx, sy, north), 2)
        if arrow:
            view["north_arrow"] = True
        out.append(view)
    order = {"plan": 0, "elevation": 1, "section": 2}
    out.sort(key=lambda v: order[v["kind"]])
    result = {"scale": scale, "views": out}
    if north is not None:
        result["true_north_deg"] = round(north, 4)
    return result
