"""Shared by the Blender worker and verifier (runs inside Blender's Python with Bonsai's IfcOpenShell 0.9)."""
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
    # Bonsai reads its own preferences entry, so it must be registered (default_set); persistent=False keeps it to this process.
    mod = addon_utils.enable("bl_ext.blender_org.bonsai", default_set=True, persistent=False)
    if not mod:
        raise RuntimeError("Bonsai add-on could not be enabled")
    return mod


def render_preview(path, objects, resolution=(900, 560), isolate=False):
    """Orthographic iso render framed on `objects` (isolate: hide every other object). Returns (ok, detail)."""
    import bpy
    hidden = []
    if isolate:
        keep = set(objects)
        for o in bpy.data.objects:
            if o.type == "MESH" and o not in keep and not o.hide_render:
                o.hide_render = True
                hidden.append(o)
    try:
        return _render(path, objects, resolution)
    finally:
        for o in hidden:
            o.hide_render = False


def _render(path, objects, resolution):
    import bpy
    from mathutils import Vector
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        return False, "nothing to frame"
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    lo = Vector([min(p[i] for p in pts) for i in range(3)])
    hi = Vector([max(p[i] for p in pts) for i in range(3)])
    center, size = (lo + hi) / 2, max((hi - lo).length, 1e-3)
    sc = bpy.context.scene
    cam = sc.camera
    if cam is None:
        cam = bpy.data.objects.new("blender_mcp_cam", bpy.data.cameras.new("blender_mcp_cam"))
        sc.collection.objects.link(cam)
        sc.camera = cam
    d = Vector((1, -1.3, 1.0)).normalized()
    cam.location = center + d * size * 3
    cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = size * 1.2
    cam.data.clip_end = size * 10
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.show_cavity = True
    sc.display.shading.color_type = "OBJECT"
    sc.render.resolution_x, sc.render.resolution_y = resolution
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    if not Path(path).is_file():
        return False, "render wrote no file"
    img = bpy.data.images.load(str(path))
    px = img.pixels[:]
    lum = [px[i] + px[i + 1] + px[i + 2] for i in range(0, len(px), 4 * 97)]
    spread = max(lum) - min(lum)
    bpy.data.images.remove(img)
    return spread > 0.05, f"luminance spread {spread:.2f}"


QTY_KINDS = {"IfcQuantityLength": ("LENGTHUNIT", "m"), "IfcQuantityArea": ("AREAUNIT", "m2"),
             "IfcQuantityVolume": ("VOLUMEUNIT", "m3"), "IfcQuantityWeight": ("MASSUNIT", "kg"),
             "IfcQuantityCount": (None, "count")}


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
