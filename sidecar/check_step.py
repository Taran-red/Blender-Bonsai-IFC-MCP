"""Read a STEP file back with OpenCASCADE (OCP) and list its parts: an independent reader for the STEP files the
Blender worker writes with IfcOpenShell's serializer.

Usage: python -I check_step.py <file.step> <report.json>  ->  {"parts": [{label, volume_mm3, bbox_mm, min_mm, centre_mm, face_types, faces}]}
OpenCASCADE converts the file's declared length unit to mm, so a wrong unit shows up as a 1000x size error.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script folder off sys.path

from build123d import CenterOf, import_step  # noqa: E402

from step_to_ifc import labelled_solids  # noqa: E402


def main(step: Path, report: Path) -> int:
    parts = []
    for solid, label in labelled_solids(import_step(str(step))):
        bb, centre, kinds = solid.bounding_box(), solid.center(CenterOf.MASS), {}
        for f in solid.faces():
            kinds[f.geom_type.name] = kinds.get(f.geom_type.name, 0) + 1
        parts.append({"label": label, "volume_mm3": solid.volume, "bbox_mm": [bb.size.X, bb.size.Y, bb.size.Z],
                      "min_mm": [bb.min.X, bb.min.Y, bb.min.Z], "centre_mm": [centre.X, centre.Y, centre.Z],
                      "face_types": kinds, "faces": sum(kinds.values())})
    report.write_text(json.dumps({"file": step.name, "bytes": step.stat().st_size, "parts": parts}, indent=1), encoding="utf-8")
    print(json.dumps({"parts": len(parts)}))
    return 0 if parts else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
