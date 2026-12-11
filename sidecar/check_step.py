"""Read a STEP file back with OpenCASCADE (OCP) and list its parts: an independent reader for the STEP files the
Blender worker writes with IfcOpenShell's serializer.

Usage: python -I check_step.py <file.step> <report.json>  ->  {"parts": [{label, volume_mm3, bbox_mm, min_mm, faces}]}
OpenCASCADE converts the file's declared length unit to mm, so a wrong unit shows up as a 1000x size error.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script folder off sys.path

from build123d import import_step  # noqa: E402

from step_to_ifc import labelled_solids  # noqa: E402


def main(step: Path, report: Path) -> int:
    parts = []
    for solid, label in labelled_solids(import_step(str(step))):
        bb = solid.bounding_box()
        parts.append({"label": label, "volume_mm3": solid.volume, "bbox_mm": [bb.size.X, bb.size.Y, bb.size.Z],
                      "min_mm": [bb.min.X, bb.min.Y, bb.min.Z], "faces": len(solid.faces())})
    report.write_text(json.dumps({"file": step.name, "bytes": step.stat().st_size, "parts": parts}, indent=1), encoding="utf-8")
    print(json.dumps({"parts": len(parts)}))
    return 0 if parts else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
