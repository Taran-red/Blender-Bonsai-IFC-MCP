"""Shared by the Blender worker and verifier (runs inside Blender's Python with Bonsai's IfcOpenShell 0.9)."""
import importlib.util
import json
import math
import sys
import time
from pathlib import Path


def progress(stage, call=""):
    """Heartbeat line read by the supervisor."""
    print(f"BLENDER_MCP_PROGRESS\t{time.time():.1f}\t{stage}\t{str(call)[:120]}", flush=True)


def cli():
    """Blender passes script args after `--`: <attempt folder>."""
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 1:
        raise SystemExit("usage: blender -b --python <script> -- <attempt folder>")
    folder = Path(args[0])
    return folder, json.loads((folder / "job.json").read_text(encoding="utf-8"))


def write_json(path, data):
    def default(o):
        if hasattr(o, "item"):
            return o.item()
        if hasattr(o, "tolist"):
            return o.tolist()
        return str(o)
    Path(path).write_text(json.dumps(data, indent=1, default=default), encoding="utf-8")


def rotation(rotation_deg=0.0):
    """3x3 rotation. A number turns about Z; [x, y, z] turns about the fixed X, then Y, then Z axes (R = Rz Ry Rx)."""
    import numpy as np
    rx, ry, rz = (0.0, 0.0, rotation_deg or 0.0) if not isinstance(rotation_deg, (list, tuple)) else rotation_deg
    a, b, c = (math.radians(float(x)) for x in (rx, ry, rz))
    Rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    Ry = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
    Rz = np.array([[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]])
    R = Rz @ Ry @ Rx
    R[np.abs(R) < 1e-12] = 0.0  # exact 0/±1 for right angles keeps IFC placements clean
    return R


def matrix_mm(location_mm, rotation_deg=0.0):
    """4x4 placement matrix in SI metres (what ifcopenshell.api expects with is_si=True).
    rotation_deg: a number (about Z, as rotation_z_deg) or [x, y, z] degrees (see rotation())."""
    import numpy as np
    m = np.eye(4)
    m[:3, :3] = rotation(rotation_deg)
    m[:3, 3] = [float(v) / 1000.0 for v in location_mm]
    return m


def placement(resolver, feature):
    """location_mm / rotation_z_deg / rotation_deg of a place or insert_step feature -> SI matrix."""
    loc = resolver.value(feature.get("location_mm", [0, 0, 0]))
    rot = resolver.value(feature["rotation_deg"]) if "rotation_deg" in feature else resolver.value(feature.get("rotation_z_deg", 0))
    return matrix_mm(loc, rot)


def quantify(ifc, elements, rules):
    """ifc5d's quantities. A layer or section without a material has no weight: IfcOpenShell 0.9 falls over it, so say so in its place."""
    import ifc5d.qto as qto
    import ifcopenshell.util.element as ue
    density = ue.get_element_mass_density

    def known(element):
        try:
            return density(element)
        except AttributeError:
            return None

    ue.get_element_mass_density = known
    try:
        return qto.quantify(ifc, elements, rules)
    finally:
        ue.get_element_mass_density = density


def _scale_mm(v):
    """mm -> metres, through nested lists (e.g. a polyline)."""
    if isinstance(v, list):
        return [_scale_mm(x) for x in v]
    return float(v) / 1000.0


class Resolver:
    """Turns job references and values into IFC entities and numbers."""

    def __init__(self, ifc, parameters, aliases):
        self.ifc, self.parameters, self.aliases = ifc, parameters, aliases

    def element(self, ref):
        if isinstance(ref, str) and ref.startswith("$"):
            found = self.aliases.get(ref[1:])
            if found is None:
                raise ValueError(f"{ref} is not defined")
            return found
        if isinstance(ref, dict) and "guid" in ref:
            try:
                return self.ifc.by_guid(ref["guid"])
            except RuntimeError:
                raise ValueError(f"no element with GlobalId {ref['guid']}") from None
        if isinstance(ref, dict) and "query" in ref:
            import ifcopenshell.util.selector as sel
            hits = sorted(sel.filter_elements(self.ifc, ref["query"]), key=lambda e: e.id())
            if len(hits) != 1:
                raise ValueError(f"query {ref['query']!r} matched {len(hits)} elements, expected exactly 1")
            return hits[0]
        raise ValueError(f"not an element reference: {ref!r}")

    def value(self, v):
        if isinstance(v, str) and v.startswith("$"):
            return self.element(v)
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, dict):
            if set(v) == {"param"}:
                return self.parameters[v["param"]]
            if set(v) == {"neg"}:
                return -float(self.value(v["neg"]))
            if set(v) == {"sum"}:
                return sum(float(self.value(x)) for x in v["sum"])
            if set(v) == {"mm"}:
                return _scale_mm(self.value(v["mm"]))
            if set(v) == {"model_mm"}:  # raw IFC attribute: the model's own length unit, not SI
                import ifcopenshell.util.unit
                return float(self.value(v["model_mm"])) / 1000 / ifcopenshell.util.unit.calculate_unit_scale(self.ifc)
            if set(v) == {"guid"} or set(v) == {"query"}:
                return self.element(v)
            if set(v) == {"matrix"}:
                m = v["matrix"]
                return placement(self, m)
            return {k: self.value(x) for k, x in v.items()}
        return v


def enable_bonsai():
    import addon_utils
    # All Blenders share the packages of their extensions. With refresh_handled=False a failure here (no memory left, say) removes them for
    # every Blender that is running, so Blender may only look after them when they aren't there yet.
    there = all(importlib.util.find_spec(name) for name in ("ifcopenshell", "lxml", "shapely"))
    # Bonsai reads its own preferences entry, so it must be registered (default_set); persistent=False keeps it to this process.
    mod = addon_utils.enable("bl_ext.blender_org.bonsai", default_set=True, persistent=False, refresh_handled=there)
    if not mod:
        raise RuntimeError("Bonsai add-on could not be enabled; the lines above say why. When the computer is out of memory, close something "
                           "or run fewer jobs at once")
    return mod


TINTS = (  # preview colours by class, first match wins (r, g, b)
    ("IfcSlab ROOF", (0.62, 0.30, 0.24)), ("IfcDoor", (0.55, 0.33, 0.16)), ("IfcWindow", (0.35, 0.62, 0.85)), ("IfcRoof", (0.62, 0.30, 0.24)),
    ("IfcSlab", (0.62, 0.62, 0.60)), ("IfcWall", (0.86, 0.83, 0.76)), ("IfcStair", (0.80, 0.62, 0.30)), ("IfcRamp", (0.62, 0.62, 0.60)),
    ("IfcRamp", (0.80, 0.62, 0.30)), ("IfcColumn", (0.42, 0.50, 0.60)), ("IfcBeam", (0.42, 0.50, 0.60)),
    ("IfcMember", (0.42, 0.50, 0.60)), ("IfcPlate", (0.42, 0.50, 0.60)), ("IfcPipe", (0.30, 0.55, 0.45)), ("IfcValve", (0.75, 0.30, 0.20)),
    ("IfcFlow", (0.30, 0.55, 0.45)), ("IfcTank", (0.30, 0.55, 0.45)), ("IfcFurniture", (0.70, 0.55, 0.42)))
FLAGGED = (0.95, 0.10, 0.10)
ISO = (1.0, -1.3, 1.0)
CUT_MM = 1200  # the plan view on the sheet looks down from this far above the lowest storey


def tint(objects, flagged=()):
    """Colour objects by IFC class for the previews ({object: class}); flagged ones (layout findings) go red."""
    for o, cls in objects.items():
        rgb = FLAGGED if o in flagged else next((c for k, c in TINTS if cls.startswith(k)), (0.72, 0.72, 0.72))
        o.color = (*rgb, 1.0)
        o["blender_mcp_class"] = cls


def corners(objects):
    """World corner points of the objects' bounding boxes, in metres."""
    import numpy as np
    from mathutils import Vector
    return np.array([(o.matrix_world @ Vector(c))[:] for o in objects if o.type == "MESH" for c in o.bound_box])


def render_preview(path, objects, resolution=(900, 560), isolate=False, view=ISO, label=None):
    """Orthographic render framed on `objects` (isolate: hide every other object), seen from the direction `view`.
    label: text in the corner. Returns (ok, detail)."""
    import bpy
    hidden = []
    if isolate:
        keep = set(objects)
        for o in bpy.data.objects:
            if o.type == "MESH" and o not in keep and not o.hide_render:
                o.hide_render = True
                hidden.append(o)
    try:
        return _render(path, objects, resolution, view, label)
    finally:
        for o in hidden:
            o.hide_render = False


def _render(path, objects, resolution, view, label):
    import bpy
    import numpy as np
    from mathutils import Quaternion, Vector
    pts = corners(objects)
    if not len(pts):
        return False, "nothing to frame"
    sc = bpy.context.scene
    cam = sc.camera
    if cam is None:
        cam = bpy.data.objects.new("blender_mcp_cam", bpy.data.cameras.new("blender_mcp_cam"))
        sc.collection.objects.link(cam)
        sc.camera = cam
    d = Vector(view).normalized()
    # Looking straight down, +Y is up on the picture, as on a plan (to_track_quat alone turns it half round).
    turn = Quaternion() if d.z > 0.9999 else (-d).to_track_quat("-Z", "Y")
    right, up = (np.array((turn @ Vector(v))[:]) for v in ((1, 0, 0), (0, 1, 0)))
    away = np.array(d[:])
    # Frame what is seen, not the diagonal: the extent along the picture's own axes, plus a margin.
    span = [(float((pts @ ax).min()), float((pts @ ax).max())) for ax in (right, up, away)]
    (r0, r1), (u0, u1), (a0, a1) = span
    size = max(r1 - r0, (u1 - u0) * resolution[0] / resolution[1], 1e-3)
    depth = max(a1 - a0, size, 1e-3)
    front = a1 + depth
    cam.location = Vector(right * (r0 + r1) / 2 + up * (u0 + u1) / 2 + away * front)
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = turn
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = size * 1.12
    cam.data.clip_start = 1e-4
    cam.data.clip_end = (front - a0) + depth
    sc.render.engine = "BLENDER_WORKBENCH"
    shading = sc.display.shading
    shading.show_cavity = True
    shading.show_object_outline = True
    shading.color_type = "OBJECT"
    sc.render.resolution_x, sc.render.resolution_y = resolution
    sc.render.resolution_percentage = 100
    sc.render.use_stamp = bool(label)
    if label:
        for name in ("date", "time", "render_time", "frame", "frame_range", "memory", "hostname", "camera", "lens",
                     "scene", "marker", "filename", "sequencer_strip"):
            if hasattr(sc.render, f"use_stamp_{name}"):
                setattr(sc.render, f"use_stamp_{name}", False)
        sc.render.use_stamp_note = True
        sc.render.use_stamp_labels = False
        sc.render.stamp_note_text = label
        sc.render.stamp_font_size = 18
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    sc.render.use_stamp = False
    if not Path(path).is_file():
        return False, "render wrote no file"
    img = bpy.data.images.load(str(path))
    px = np.empty(len(img.pixels), dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    lum = px.reshape(-1, 4)[:, :3].sum(axis=1)
    if label:  # the label alone must not make a blank picture look like something was drawn
        lum = lum.reshape(resolution[1], resolution[0])[40:-40]
    spread = float(lum.max() - lum.min())
    return spread > 0.05, f"luminance spread {spread:.2f}"


def cut_model(objects, height):
    """The objects below a horizontal cut at `height` (m), as temporary objects, with everything the cut goes through
    filled in dark like the walls on a plan. Returns the temporary objects; remove them with drop()."""
    import bmesh
    import bpy
    made = []

    def add(name, bm, colour):
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
        o = bpy.data.objects.new(name, mesh)
        o.color = colour
        bpy.context.scene.collection.objects.link(o)
        made.append(o)

    for o in objects:
        z = corners([o])[:, 2] if o.type == "MESH" else []
        if not len(z) or z.min() >= height:
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(o.matrix_world)
        caps = bmesh.new()
        if z.max() > height:
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5)  # loaded faces don't share corners: no closed loops
            geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
            cut = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, height), plane_no=(0, 0, 1), clear_outer=True)
            ends = {}
            for e in (g for g in cut["geom_cut"] if isinstance(g, bmesh.types.BMEdge)):
                pair = [ends.get(w) or ends.setdefault(w, caps.verts.new(w.co)) for w in e.verts]
                if caps.edges.get(pair) is None:
                    caps.edges.new(pair)
        add("blender_mcp_cut", bm, o.color[:])
        bm.free()
        if caps.edges and not o.get("blender_mcp_class", "").startswith("IfcDoor"):  # a door's leaf is no solid cut
            bmesh.ops.triangle_fill(caps, use_beauty=True, edges=caps.edges[:], normal=(0, 0, 1))
            if caps.faces:
                add("blender_mcp_caps", caps, (0.12, 0.12, 0.14, 1.0))
        caps.free()
    bpy.context.view_layer.update()
    return made


def drop(objects):
    import bpy
    for mesh in [o.data for o in objects]:
        bpy.data.meshes.remove(mesh)  # takes its object with it


def sheet_views(pts, floor=None):
    """The preview sheet's four views as (label, direction, cut height or None), for corner points in metres.
    floor: the lowest storey's height. The view from above is cut at 1.2 m when that shows the inside."""
    lo, hi = float(pts[:, 2].min()), float(pts[:, 2].max())
    cut = None if floor is None else floor + CUT_MM / 1000
    top = ("From above", (0, 0, 1), None)
    if cut is not None and lo < cut < hi - 0.3:
        top = (f"From above, cut {CUT_MM / 1000:g} m over the lowest floor", (0, 0, 1), cut)
    return [("From the front right", ISO, None), ("From the back left", (-ISO[0], -ISO[1], ISO[2]), None),
            ("Front (looking along +Y)", (0, -1, 0), None), top]


def render_sheet(path, objects, floor=None, cell=(800, 520)):
    """The four sheet_views in one labelled 2 x 2 picture. Returns (ok, detail)."""
    import bpy
    import numpy as np
    pts = corners(objects)
    if not len(pts):
        return False, "nothing to frame"
    w, h = cell
    sheet = np.ones((2 * h, 2 * w, 4), dtype=np.float32)
    ok, notes = True, []
    for i, (label, view, cut) in enumerate(sheet_views(pts, floor)):
        part = Path(path).with_name(f"_sheet_{i}.png")
        below = [] if cut is None else cut_model(objects, cut)
        try:
            good, why = render_preview(part, below or objects, cell, isolate=bool(below), view=view, label=label)
        finally:
            drop(below)
        ok &= good
        notes.append(f"{label}: {why}")
        if part.is_file():
            img = bpy.data.images.load(str(part))
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            bpy.data.images.remove(img)
            part.unlink()
            row, col = 1 - i // 2, i % 2  # Blender's images start at the bottom
            sheet[row * h:(row + 1) * h, col * w:(col + 1) * w] = px.reshape(h, w, 4)
    sheet[h - 1:h + 1, :, :3] = sheet[:, w - 1:w + 1, :3] = 0.25
    out = bpy.data.images.new("blender_mcp_sheet", 2 * w, 2 * h)
    out.pixels.foreach_set(sheet.ravel())
    out.filepath_raw, out.file_format = str(path), "PNG"
    out.save()
    bpy.data.images.remove(out)
    return ok and Path(path).is_file(), "; ".join(notes)


def brightness(path):
    """A picture file as rows from the top, 0 black to 1 white."""
    import bpy
    import numpy as np
    img = bpy.data.images.load(str(path))
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)  # filled in place: a large picture as Python numbers takes gigabytes
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)[::-1, :, :3].mean(2)


QTY_KINDS = {"IfcQuantityLength": ("LENGTHUNIT", "m"), "IfcQuantityArea": ("AREAUNIT", "m2"),
             "IfcQuantityVolume": ("VOLUMEUNIT", "m3"), "IfcQuantityWeight": ("MASSUNIT", "kg"),
             "IfcQuantityCount": (None, "count")}


class Measured:
    """Meshes for measuring, in mm. Each part is worked out once: a part from a STEP file can take most of a second, and
    several checks ask for it. The meshes are shared, so they can't be written to."""

    def __init__(self, angular, linear_m):
        self.how, self.known = (angular, linear_m), {}

    def __call__(self, el, world=True, openings=True):
        """(vertices, triangles) in the world's or the part's own frame, with or without its openings cut."""
        import numpy as np
        key = el.id(), bool(openings and getattr(el, "HasOpenings", ()))
        if key not in self.known:
            import ifcopenshell.geom
            s = ifcopenshell.geom.settings()
            s.set("disable-opening-subtractions", not key[1])
            s.set("mesher-angular-deflection", self.how[0])
            s.set("mesher-linear-deflection", self.how[1])
            made = ifcopenshell.geom.create_shape(s, el)
            verts, m = np.array(made.geometry.verts).reshape(-1, 3), np.array(made.transformation.matrix).reshape(4, 4, order="F")
            found = verts * 1000.0, (verts @ m[:3, :3].T + m[:3, 3]) * 1000.0, np.array(made.geometry.faces).reshape(-1, 3)
            for a in found:
                a.flags.writeable = False
            self.known[key] = found
        own, placed, faces = self.known[key]
        return placed if world else own, faces


def quantities_si(ifc, element):
    """{qto name: {quantity name: (value in SI, unit)}} for an element's IfcElementQuantity sets.
    Stored values are in the model's units (mm, m2, ...); this converts with each kind's project unit."""
    import ifcopenshell.util.unit as uu
    out = {}
    for rel in getattr(element, "IsDefinedBy", None) or ():
        qto = rel.RelatingPropertyDefinition if rel.is_a("IfcRelDefinesByProperties") else None
        if qto is None or not qto.is_a("IfcElementQuantity"):
            continue
        for q in qto.Quantities or ():
            unit_type, unit = QTY_KINDS.get(q.is_a(), (None, ""))
            value = q[3]  # LengthValue / AreaValue / VolumeValue / WeightValue / CountValue
            if value is None:
                continue
            scale = uu.calculate_unit_scale(ifc, unit_type) if unit_type and q.Unit is None else 1.0
            if unit_type == "MASSUNIT":
                scale = scale if uu.get_project_unit(ifc, "MASSUNIT") else 1.0
            out.setdefault(qto.Name, {})[q.Name] = (float(value) * scale, unit)
    return out
