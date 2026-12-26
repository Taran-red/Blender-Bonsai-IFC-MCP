"""Write parts that came from STEP files into an exported STEP file as their own exact solids, moved to their place in the model.

IfcOpenShell can only write the shape the model holds, and that is thousands of triangles where the exact form couldn't be stored
(IFC2X3, rounded edges). The job still has the source file, so its solid goes out instead: true curves, and a fraction of the size.
Usage: python -I place_step.py <request.json>
  {"file": ..., "unit_m": metres per unit of the file, "keep": the file already holds the other elements,
   "parts": [{"label", "step", "solid", "matrix_mm": 4x4}]}
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script folder off sys.path

from build123d import Compound, Solid, export_step, import_step  # noqa: E402
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform  # noqa: E402
from OCP.gp import gp_Trsf  # noqa: E402
from OCP.Interface import Interface_Static  # noqa: E402
from OCP.STEPCAFControl import STEPCAFControl_Controller  # noqa: E402

from step_to_ifc import in_place, read_solids  # noqa: E402

UNITS = {0.001: "MM", 0.01: "CM", 1.0: "M", 0.0254: "INCH", 0.3048: "FT"}  # OpenCASCADE's names; any other unit goes out as mm


def moved(solid, matrix_mm):
    """A copy of the solid with the move worked into its surfaces. A copy, because solids that share one shape share one name in STEP."""
    t = gp_Trsf()
    t.SetValues(*(float(x) for row in matrix_mm[:3] for x in row))
    return Solid(BRepBuilderAPI_Transform(in_place(solid.wrapped), t, True).Shape())


def place(out: Path, unit_m, parts, keep=False):
    out, made, files = Path(out), [], {}
    if keep:
        for solid, label in read_solids(import_step(str(out))):
            solid = Solid(in_place(solid.wrapped))
            solid.label = label or "part"
            made.append(solid)
    for p in parts:
        solids = files.setdefault(p["step"], None) or read_solids(import_step(p["step"]))
        files[p["step"]] = solids
        if not 0 <= p["solid"] < len(solids):
            raise ValueError(f"{Path(p['step']).name} has {len(solids)} solid(s); solid {p['solid']} does not exist")
        solid = moved(solids[p["solid"]][0], p["matrix_mm"])
        solid.label = p["label"]
        made.append(solid)
    STEPCAFControl_Controller.Init_s()  # before the unit: it resets the writer's settings
    Interface_Static.SetCVal_s("write.step.unit", next((u for m, u in UNITS.items() if abs(unit_m - m) <= 1e-9 * m), "MM"))
    fresh = out.with_name(out.name + ".part.step")
    export_step(made[0] if len(made) == 1 else Compound(label="Export", children=made), str(fresh))  # shapes are in mm here; the writer converts
    os.replace(fresh, out)
    return len(made)


def main(request: Path) -> int:
    r = json.loads(request.read_text(encoding="utf-8"))
    print(json.dumps({"parts": place(Path(r["file"]), r["unit_m"], r["parts"], r.get("keep", False))}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
