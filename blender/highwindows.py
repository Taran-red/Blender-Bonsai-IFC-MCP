"""Windows and doors above a plan's cut: the engine draws the wall below them as if there were none. Here the opening each stands in gets
a light gap across its wall with a thin dashed outline, the usual sign for what is above a cut, and the window itself dashed inside
it. The verifier compares both with the model in highcheck.py, which shares no code with this."""
import numpy as np
import shapely

import pipeplan

CSS = (".blender-mcp-high path { fill: none; stroke: #000; stroke-width: 0.18; stroke-dasharray: 0.9 0.5; } "
       ".blender-mcp-high path.gap { fill: #fff; fill-rule: evenodd; }\n")


def collect(ifc, model):
    """{guid: {"mesh", "kind", "hole": its opening's mesh or None, "host": its wall's guid or None}} of every window and door, world mm."""
    out = {}
    for el in (e for cls in ("IfcWindow", "IfcDoor") for e in ifc.by_type(cls)):
        mesh = _mesh(model, el)
        if mesh:
            hole = next((r.RelatingOpeningElement for r in el.FillsVoids if r.RelatingOpeningElement.VoidsElements), None)
            out[el.GlobalId] = {"mesh": mesh, "kind": "windows" if el.is_a("IfcWindow") else "doors", "hole": _mesh(model, hole),
                                "host": hole and hole.VoidsElements[0].RelatingBuildingElement.GlobalId}
    return out


def _mesh(model, el):
    if el is None or not el.Representation:
        return None
    verts, faces = (np.array(x).reshape(-1, 3) for x in model.mesh(el))
    return (verts, faces) if len(faces) else None


def _solid(g, guid):
    """What a plan shows of one cut element, on paper."""
    out = shapely.Polygon()
    for part in g.getElementsByTagName("g"):
        if part.getAttribute("ifc:guid") == guid:
            for path in (p for p in part.childNodes if p.nodeName == "path"):
                for run in path.getAttribute("d").split("M")[1:]:
                    ring = [tuple(map(float, c.split(","))) for c in run.replace("L", " ").replace("Z", " ").split()]
                    if len(ring) > 3:
                        out = out.symmetric_difference(shapely.make_valid(shapely.Polygon(ring)))
    return out


def drawn(g, openings, lo, hi, spot):
    """(the group to add to a plan, the kinds in it). g: the plan as the engine drew it; lo, hi: its cut and the next floor (world mm)."""
    m, o = pipeplan._flat(spot)
    out, kinds = pipeplan._node(g.ownerDocument, "g", cls="blender-mcp-highs"), []
    for guid, w in openings.items():
        z = w["mesh"][0][:, 2]
        if z.min() < lo or z.min() >= hi:
            continue
        paper = lambda shape: shapely.transform(shape, lambda p: p @ m.T + o)  # noqa: E731
        shapes = {"frame": paper(pipeplan.overhead(*w["mesh"], lo, hi))}
        if w["hole"] is not None:
            shapes = {"gap": paper(pipeplan.overhead(*w["hole"], lo, hi)).intersection(_solid(g, w["host"])), **shapes}
        one = pipeplan._node(g.ownerDocument, "g", cls="blender-mcp-high", data_window=guid)
        for name, shape in shapes.items():
            rings = [r for p in shapely.get_parts(shape) if p.geom_type == "Polygon" and p.area > 0.01 for r in (p.exterior, *p.interiors)]
            if rings:
                one.appendChild(pipeplan._node(g.ownerDocument, "path", cls=name, d=" ".join(pipeplan._line(np.array(r.coords)[:, :2]) for r in rings)))
        if one.childNodes:
            out.appendChild(one)
            kinds.append(w["kind"])
    return out, sorted(set(kinds), reverse=True)
