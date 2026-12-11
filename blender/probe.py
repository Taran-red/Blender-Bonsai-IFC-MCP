"""Host probe: prints one line `BLENDER_MCP_HOST {json}` describing headless Blender + Bonsai."""
import json
import sys

out = {"python": sys.version.split()[0], "status": "BLOCKED"}
try:
    import bpy
    out["blender"] = bpy.app.version_string
    import addon_utils
    meta = [m for m in addon_utils.modules() if m.__name__ == "bl_ext.blender_org.bonsai"]
    out["bonsai_installed"] = bool(meta)
    if meta:
        info = addon_utils.module_bl_info(meta[0])
        out["bonsai_version"] = ".".join(str(x) for x in info.get("version", ())) or None
    import ifcopenshell, ifcopenshell.api, ifcopenshell.geom, ifcopenshell.validate  # noqa: E401
    out["ifcopenshell"] = ifcopenshell.version
    import ifctester  # noqa: F401
    out["ifctester"] = True
    out["status"] = "PASS" if out["bonsai_installed"] else "BLOCKED"
except Exception as exc:
    out["error"] = f"{type(exc).__name__}: {exc}"
print("BLENDER_MCP_HOST " + json.dumps(out), flush=True)
