"""Beams, rafters and braces on the floor plans: the engine draws what a plan cuts and what lies below, so what carries the ceiling is
missing from it. Here every one between a plan's cut and the next floor gets a dashed outline, as pipes do (pipeplan.py). The verifier
compares them with the beams themselves in pipeplancheck.py, which shares no code with this."""
import numpy as np

import pipeplan

CSS = ".blender-mcp-overbeam path { fill: none; stroke: #000; stroke-width: 0.18; stroke-dasharray: 2.4 0.9; }\n"
WITH = ("IfcCurtainWall", "IfcRailing", "IfcStair", "IfcRamp", "IfcDoor", "IfcWindow")  # members of these belong to them


def collect(ifc, model):
    """{guid: (verts, faces)} of every beam and member that stands for itself, world mm."""
    import ifcopenshell.util.element as ue
    out = {}
    for el in (e for kind in ("IfcBeam", "IfcMember") for e in ifc.by_type(kind)):
        whole = ue.get_aggregate(el)
        while whole is not None and not any(whole.is_a(k) for k in WITH):
            whole = ue.get_aggregate(whole)
        if el.Representation and whole is None:
            verts, faces = (np.array(x).reshape(-1, 3) for x in model.mesh(el))
            if len(faces):
                out[el.GlobalId] = (verts, faces)
    return out


def drawn(doc, beams, lo, hi, spot):
    """The dashed outlines of what lies between two heights, as a group."""
    return pipeplan.drawn(doc, {g: pipeplan.overhead(v, f, lo, hi) for g, (v, f) in beams.items() if v[:, 2].max() > lo and v[:, 2].min() < hi}, spot, "overbeam", "data_beam")
