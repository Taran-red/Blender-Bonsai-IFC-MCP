"""The verifier's look at one element of an exported STEP file, as a separate CAD kernel read it back, against the finished model."""
import numpy as np


def middle(verts, faces):
    """(volume, centre of mass) of a closed mesh."""
    a, b, c = (verts[faces[:, i]] for i in range(3))
    each = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
    return abs(each.sum()), ((a + b + c) / 4 * each[:, None]).sum(axis=0) / each.sum()


def compare(parts, verts, faces, source=None):
    """parts: what was read back for the element; verts, faces: its mesh in the model (mm, world); source: the facts of the solid it came
    from when it has to be that very solid. Returns {volume_rel_err, size_err_mm, out_of_place_mm, faces, problems}."""
    near = verts - verts.min(axis=0)  # far from the origin the sums would lose digits
    want, centre = middle(near, faces)
    got = sum(p["volume_mm3"] for p in parts)
    lo = np.min([p["min_mm"] for p in parts], axis=0)
    hi = np.max([np.add(p["min_mm"], p["bbox_mm"]) for p in parts], axis=0)
    at = sum(np.array(p["centre_mm"]) * p["volume_mm3"] for p in parts) / max(got, 1e-9)
    rel, size = abs(got - want) / max(want, 1e-9), float(np.abs((hi - lo) - (verts.max(axis=0) - verts.min(axis=0))).max())
    off, centre_off = float(np.abs(lo - verts.min(axis=0)).max()), float(np.abs(at - lo - centre).max())  # the middle as seen from its own corner
    said = []
    if rel > 0.01:
        said.append(f"its volume is {rel:.1%} off")
    if size > 1:
        said.append(f"its size is {size:.1f} mm off")
    if off > 1:
        said.append(f"it is {off:.4g} mm out of place")
    # triangles pull the middle of a curved part a little to one side: allow 0.2% of its size
    if centre_off > max(1, 0.002 * float((hi - lo).max())):
        said.append(f"its middle is {centre_off:.1f} mm off: turned round, or another shape")
    if source and (len(parts) != 1 or parts[0]["face_types"] != source["face_types"]
                   or abs(got - source["volume_mm3"]) > 1e-6 * source["volume_mm3"]):
        said.append(f"it is not its source's exact shape ({sum(p['faces'] for p in parts)} faces for {source['faces']})")
    return {"volume_rel_err": round(rel, 5), "size_err_mm": round(size, 3), "out_of_place_mm": round(off, 3),
            "faces": sum(p["faces"] for p in parts), "problems": said}
