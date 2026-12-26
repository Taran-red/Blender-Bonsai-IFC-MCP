"""STEP sidecar: read a STEP file with OpenCASCADE and write each solid as exact IFC4 geometry plus measured facts.

Runs in the server's .venv (IfcOpenShell 0.8.x keeps `ifcopenshell.geom.serialise`, which 0.9 removed; build123d/OCP reads STEP).
Every solid gets an exact IfcAdvancedBrep when 0.8 can write one, and always a faceted IfcFacetedBrep (IFC2X3 has no
advanced B-rep; 0.8 fails on some surfaces, e.g. torus faces from fillets). Coordinates are mm; the worker converts.
Usage: python -I step_to_ifc.py <in.step> <out_prefix> [source name]  ->  <out_prefix>.geom.ifc, <out_prefix>.facts.json
"""
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom as g
from build123d import import_step
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepTools import BRepTools
from OCP.TopLoc import TopLoc_Location

MAX_SOLIDS = 500
MESH_TOL_MM, MESH_ANGLE_RAD = 0.1, 0.1  # chord error 0.1 mm, 0.1 rad: volume within ~0.2% of the exact solid


def faceted(out, solid):
    """Triangulate with OpenCASCADE and write an IfcFacetedBrep (same entities in IFC2X3 and IFC4), in mm."""
    verts, tris = solid.tessellate(MESH_TOL_MM, MESH_ANGLE_RAD)
    pts = [out.createIfcCartesianPoint((float(v.X), float(v.Y), float(v.Z))) for v in verts]
    faces = [out.createIfcFace([out.createIfcFaceOuterBound(out.createIfcPolyLoop([pts[a], pts[b], pts[c]]), True)])
             for a, b, c in tris if len({a, b, c}) == 3]
    return out.createIfcFacetedBrep(out.createIfcClosedShell(faces)), len(faces)


def in_place(shape):
    """The shape with its place in the assembly worked into its surfaces: the exact writer ignores a shape's own location."""
    where = shape.Location()
    if where.IsIdentity():
        return shape
    return BRepBuilderAPI_Transform(shape.Located(TopLoc_Location()), where.Transformation(), True).Shape()


def labelled_solids(node, inherited=None):
    """Solids in assembly order with the nearest part name from the STEP product tree (None when unnamed)."""
    label = node.label or inherited
    kids = list(getattr(node, "children", ()) or ())
    if not kids:
        return [(s, label) for s in node.solids()]
    return [pair for kid in kids for pair in labelled_solids(kid, label)]


def read_solids(shape):
    """[(solid, part name)] of a STEP file, in the order that a job's `solid` numbers count."""
    pairs = labelled_solids(shape)
    if len(pairs) != len(shape.solids()):  # tree and flat list disagree: keep the flat list, unnamed
        pairs = [(s, None) for s in shape.solids()]
    return pairs


def main(step: Path, prefix: Path, source_name: str | None = None) -> int:
    shape = import_step(str(step))
    pairs = read_solids(shape)
    solids = [s for s, _ in pairs]
    if not solids:
        print(json.dumps({"error": "no solids in STEP file"}))
        return 2
    if len(solids) > MAX_SOLIDS:
        print(json.dumps({"error": f"{len(solids)} solids; the limit is {MAX_SOLIDS}"}))
        return 2
    out = ifcopenshell.file(schema="IFC4")
    facts = []
    for i, s in enumerate(solids):
        tmp = Path(tempfile.gettempdir()) / f"blender_mcp_{os.getpid()}_{i}.brep"
        try:
            BRepTools.Write_s(in_place(s.wrapped), str(tmp))
            brep = tmp.read_text()
        finally:
            tmp.unlink(missing_ok=True)
        exact = g.serialise("IFC4", brep, True)  # IfcAdvancedBrep with exact surfaces; None when 0.8 can't (e.g. torus faces)
        exact = out.add(exact) if exact is not None else None
        mesh, triangles = faceted(out, s)
        bb = s.bounding_box()
        faces = {}
        for fc in s.faces():
            faces[fc.geom_type.name] = faces.get(fc.geom_type.name, 0) + 1
        facts.append({"index": i, "label": pairs[i][1],
                      "exact_item_id": exact.id() if exact else None,  # IfcProductDefinitionShape (IFC4 only)
                      "faceted_item_id": mesh.id(), "triangles": triangles,  # IfcFacetedBrep (IFC2X3 and IFC4)
                      "volume_mm3": s.volume, "bbox_mm": [bb.size.X, bb.size.Y, bb.size.Z],
                      "min_mm": [bb.min.X, bb.min.Y, bb.min.Z],
                      "face_types": faces, "faces": sum(faces.values())})
    out.write(str(prefix.with_name(prefix.name + ".geom.ifc")))
    prefix.with_name(prefix.name + ".facts.json").write_text(json.dumps({
        "source": source_name or step.name, "source_sha256": hashlib.sha256(step.read_bytes()).hexdigest(),
        "ifcopenshell": ifcopenshell.version, "solids": facts}, indent=1), encoding="utf-8")
    print(json.dumps({"solids": len(facts), "faces": sum(f["faces"] for f in facts),
                      "exact": sum(1 for f in facts if f["exact_item_id"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None))
