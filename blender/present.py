"""One presentation picture of a finished model: sun, sky, shadows and plain materials by class.
Run by blender_mcp/renders.py in its own background Blender: blender -b --python present.py -- <folder>
(settings.json in, picture.png and result.json out). It only reads the model. Meant for computers without a graphics
card: the processor renders, on few threads, with few samples, a denoiser and a time limit."""
import json
import math
import sys
import time
import traceback
from pathlib import Path

import numpy as np

VIEWS = {"front_right": (1.0, -1.5, 0.22), "front_left": (-1.0, -1.5, 0.22),
         "back_right": (1.0, 1.5, 0.22), "back_left": (-1.0, 1.5, 0.22)}  # from the building towards the viewer
FIELD = math.radians(40)  # the camera's angle across the picture
MARGIN = 1.12
# class prefix: colour (linear r, g, b), roughness, metallic; the first match wins
MATERIALS = (("IfcSlab ROOF", (0.23, 0.065, 0.04), 0.8, 0), ("IfcRoof", (0.23, 0.065, 0.04), 0.8, 0),
             ("IfcWindow", (0.05, 0.10, 0.14), 0.08, 0.3), ("IfcCurtainWall", (0.05, 0.10, 0.14), 0.08, 0.3),
             ("IfcDoor", (0.16, 0.07, 0.03), 0.5, 0), ("IfcWall", (0.72, 0.68, 0.60), 0.9, 0),
             ("IfcSlab", (0.38, 0.37, 0.35), 0.9, 0), ("IfcStair", (0.42, 0.30, 0.17), 0.7, 0), ("IfcRamp", (0.38, 0.37, 0.35), 0.9, 0),
             ("IfcRailing", (0.10, 0.10, 0.11), 0.4, 0.8), ("IfcColumn", (0.24, 0.27, 0.31), 0.5, 0.5),
             ("IfcBeam", (0.24, 0.27, 0.31), 0.5, 0.5), ("IfcMember", (0.24, 0.27, 0.31), 0.5, 0.5),
             ("IfcPipe", (0.12, 0.30, 0.24), 0.4, 0.4), ("IfcValve", (0.45, 0.07, 0.04), 0.4, 0.2),
             ("IfcFurni", (0.35, 0.22, 0.12), 0.7, 0))
OTHER = ("other", (0.42, 0.44, 0.46), 0.5, 0.2)
HIDDEN = ("IfcOpeningElement", "IfcVirtualElement", "IfcAnnotation", "IfcSpace", "IfcGrid", "IfcSite")


def camera(pts, view, aspect, field):
    """Where to stand so that all points (m) just fit: (eye, 3x3 with the picture's right, up and towards-viewer axes)."""
    back = np.array(view, float) / np.linalg.norm(view)
    right = np.cross((0, 0, 1), back)
    right /= np.linalg.norm(right)
    turn = np.stack([right, np.cross(back, right), back], axis=1)
    middle = (pts.min(axis=0) + pts.max(axis=0)) / 2
    seen = (pts - middle) @ turn
    across = math.tan(field / 2)
    away = max((abs(seen[:, 0]) * MARGIN / across + seen[:, 2]).max(),
               (abs(seen[:, 1]) * MARGIN * aspect / across + seen[:, 2]).max())
    return middle + back * away, turn


def material(entry):
    import bpy
    name, colour, rough, metal = entry
    m = bpy.data.materials.get(f"present {name}") or bpy.data.materials.new(f"present {name}")
    m.use_nodes = True
    node = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    node.inputs["Base Color"].default_value = (*colour, 1)
    node.inputs["Roughness"].default_value = rough
    node.inputs["Metallic"].default_value = metal
    return m


def load(model):
    """The model's visible objects through Bonsai, painted by class."""
    import bpy
    import ifcopenshell
    from common import enable_bonsai
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    enable_bonsai()
    bpy.ops.bim.load_project(filepath=str(model))
    ifc, shown = ifcopenshell.open(str(model)), []
    for o in bpy.data.objects:
        props = getattr(o, "BIMObjectProperties", None)
        e = ifc.by_id(props.ifc_definition_id) if props and props.ifc_definition_id else None
        if o.type != "MESH" or e is None or not e.is_a("IfcProduct") or e.is_a() in HIDDEN:
            o.hide_render = True
            continue
        kind = f"{e.is_a()} {getattr(e, 'PredefinedType', None) or ''}"
        paint = material(next((m for m in MATERIALS if kind.startswith(m[0])), OTHER))
        o.data.materials.clear()
        o.data.materials.append(paint)
        o.data.polygons.foreach_set("material_index", [0] * len(o.data.polygons))
        o.hide_render = False
        shown.append(o)
    return shown


def stage(pts, view, aspect):
    """Ground, sun, sky and camera."""
    import bpy
    from mathutils import Matrix, Vector
    sc = bpy.context.scene

    def add(name, data):
        o = bpy.data.objects.new(name, data)
        sc.collection.objects.link(o)
        return o

    eye, turn = camera(pts, view, aspect, FIELD)
    size = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
    cam = add("present camera", bpy.data.cameras.new("present camera"))
    cam.data.angle = FIELD
    cam.data.clip_end = size * 200
    cam.matrix_world = Matrix.Translation(Vector(eye)) @ Matrix(turn.tolist()).to_4x4()
    sc.camera = cam
    x, y, z = (pts.min(axis=0) + pts.max(axis=0)) / 2
    z, r = float(pts[:, 2].min()) - 0.005, size * 60
    ground = bpy.data.meshes.new("present ground")
    ground.from_pydata([(x - r, y - r, z), (x + r, y - r, z), (x + r, y + r, z), (x - r, y + r, z)], [], [(0, 1, 2, 3)])
    ground.materials.append(material(("ground", (0.20, 0.23, 0.14), 1.0, 0)))
    add("present ground", ground)
    sun = add("present sun", bpy.data.lights.new("present sun", "SUN"))
    sun.data.energy, sun.data.angle, sun.data.color = 3.5, math.radians(1.5), (1.0, 0.93, 0.82)
    # From beside the viewer, so that one side of the building is lit and the other shaded.
    to_sun = Vector(turn[:, 2] * 0.8 - turn[:, 0] * 0.9)
    to_sun.z = 1.0
    sun.rotation_mode = "QUATERNION"
    sun.rotation_quaternion = to_sun.to_track_quat("Z", "Y")
    world = bpy.data.worlds.new("present sky")
    world.use_nodes = True
    sky = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    sky.inputs["Color"].default_value = (0.50, 0.68, 0.95, 1)
    sky.inputs["Strength"].default_value = 0.8
    sc.world = world


def shoot(path, s):
    """Render, and say whether there is anything on the picture."""
    import bpy
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    c = sc.cycles
    c.device, c.samples, c.time_limit = "CPU", s["samples"], s["time_limit_s"]
    c.use_adaptive_sampling, c.adaptive_threshold = True, 0.05
    c.use_denoising, c.denoiser = True, "OPENIMAGEDENOISE"
    c.max_bounces, c.caustics_reflective, c.caustics_refractive = 4, False, False
    sc.render.threads_mode, sc.render.threads = "FIXED", s["threads"]
    sc.render.resolution_x, sc.render.resolution_y = s["size"]
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(path))
    px = np.empty(len(img.pixels), dtype=np.float32)
    img.pixels.foreach_get(px)
    w, h = s["size"]
    inner = px.reshape(h, w, 4)[h // 4:3 * h // 4, w // 4:3 * w // 4, :3].mean(axis=2)
    spread = float(np.percentile(inner, 98) - np.percentile(inner, 2))
    return spread > 0.1, f"light and dark in the middle of the picture differ by {spread:.2f}"


def main(folder):
    start, out = time.time(), {"ok": False}
    try:
        s = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
        shown = load(s["model"])
        if not shown:
            raise ValueError("the model has nothing to show")
        from common import corners
        stage(corners(shown), VIEWS[s["view"]], s["size"][0] / s["size"][1])
        loaded = time.time() - start
        ok, detail = shoot(folder / "picture.png", s)
        out = {"ok": ok, "detail": detail, "parts": len(shown), "load_seconds": round(loaded, 1)}
    except Exception:
        out = {"ok": False, "detail": traceback.format_exc()[-1200:]}
    out["seconds"] = round(time.time() - start, 1)
    pending = folder / "result.writing"
    pending.write_text(json.dumps(out), encoding="utf-8")
    pending.replace(folder / "result.json")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main(Path(sys.argv[sys.argv.index("--") + 1]))
