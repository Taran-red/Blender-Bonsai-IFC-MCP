"""Write the signatures of every ifcopenshell.api function in this Blender's IfcOpenShell to a JSON file.

check_job checks `api` features against it (the sidecar's IfcOpenShell is a different version), and get_skill
marks the names in the reference skills that this version doesn't have. Regenerate after a Bonsai update:
  blender -b --python-exit-code 1 --python blender/api_manifest.py -- blender_mcp/data/ifcopenshell-api.json
"""
import importlib
import inspect
import json
import pkgutil
import sys

import ifcopenshell
import ifcopenshell.api

out = sys.argv[sys.argv.index("--") + 1]
modules = {}
for info in sorted(pkgutil.iter_modules(ifcopenshell.api.__path__), key=lambda m: m.name):
    if not info.ispkg or info.name.startswith("_"):
        continue
    try:
        mod = importlib.import_module(f"ifcopenshell.api.{info.name}")
    except Exception as e:  # a module needing something this Blender lacks
        print("skip", info.name, e)
        continue
    names = getattr(mod, "__all__", None) or [n for n in dir(mod) if not n.startswith("_")]
    funcs = {}
    for name in names:
        fn = getattr(mod, name, None)
        if not inspect.isfunction(fn):
            continue
        try:
            params = list(inspect.signature(fn).parameters.values())
        except (TypeError, ValueError):
            continue
        takes_file = bool(params) and params[0].name == "file"  # project.create_file makes one instead
        funcs[name] = {"takes_file": takes_file,
                       "params": [{"name": p.name, "required": p.default is inspect.Parameter.empty}
                                  for p in params[1 if takes_file else 0:]
                                  if p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL)]}
    if funcs:
        modules[info.name] = funcs
with open(out, "w", encoding="utf-8") as f:
    json.dump({"ifcopenshell": ifcopenshell.version, "modules": modules}, f, indent=0, sort_keys=True)
print("MANIFEST", ifcopenshell.version, len(modules), sum(len(v) for v in modules.values()))
