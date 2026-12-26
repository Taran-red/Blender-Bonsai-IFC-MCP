"""Which elements can leave in a STEP export as the exact solid they came from, instead of the shape the model holds."""
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu
import numpy as np


def like_its_solid(verts, faces, solid):
    """Is the element's shape, in its own axes (mm), still the solid's: size, place and volume? (Triangles lose a little volume on curves.)"""
    if not len(faces):
        return False
    lo, hi = verts.min(axis=0), verts.max(axis=0)
    volume = abs(np.einsum("ij,ij->i", verts[faces[:, 0]], np.cross(verts[faces[:, 1]], verts[faces[:, 2]])).sum() / 6)
    return bool(np.abs(lo - solid["min_mm"]).max() <= 0.5 and np.abs(hi - lo - solid["bbox_mm"]).max() <= 0.5
                and abs(volume - solid["volume_mm3"]) <= 0.01 * solid["volume_mm3"])


def exact(ifc, elements, facts, shape):
    """[{guid, dependency, solid, matrix_mm}] of the elements to write from their source. facts: {dependency: what the STEP reader found};
    shape(element): its (verts, faces) in its own axes, mm. A part with a hole cut in it, another shape, a mirrored or stretched placement
    or a source that isn't one of the job's files is left out: the model's own shape is right for it."""
    by_file, k, out = {f["source_sha256"]: (dep, f["solids"]) for dep, f in facts.items()}, 1000 * uu.calculate_unit_scale(ifc), []
    for el in elements:
        source = ue.get_pset(el, "BlenderMCP_Source") or {}
        dep, solids = by_file.get(source.get("SourceSha256"), (None, []))
        n = source.get("Solid")
        if not isinstance(n, int) or not 0 <= n < len(solids) or getattr(el, "HasOpenings", None):
            continue
        m = np.array(up.get_local_placement(el.ObjectPlacement), float)
        turn = m[:3, :3]
        if np.abs(turn @ turn.T - np.eye(3)).max() > 1e-6 or np.linalg.det(turn) < 0 or not like_its_solid(*shape(el), solids[n]):
            continue
        m[:3, 3] *= k
        out.append({"guid": el.GlobalId, "dependency": dep, "solid": n, "matrix_mm": m.tolist()})
    return out
