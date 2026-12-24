"""How tanks, pumps, pipework and furniture are drawn on plans, elevations and sections.

The drawing engine fills whatever a view cuts, and draws the edge of every flat strip a faceted round face is made of. That suits walls; a
tank comes out black. Here cut equipment becomes an outline, drawn over what lies behind it, and the lines between strips go. Lines on
paper don't say which part they belong to, so each is matched with the edges of the model as this view shows them."""
import math

import numpy as np

KINDS = ("IfcDistributionElement", "IfcFurnishingElement", "IfcTransportElement", "IfcBuildingElementProxy")
FACETED = ("IfcFacetedBrep", "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel", "IfcTessellatedFaceSet")
CSS = """
.blender-mcp-equipment path { fill: #fff; fill-rule: evenodd; stroke: #000; stroke-width: 0.25; }
"""
GENTLE = math.cos(math.radians(30))  # strips of a round face meet at less than this
FLAT = math.cos(math.radians(0.5))
NEAR = 0.015  # mm of paper


def is_equipment(el):
    return any(el.is_a(kind) for kind in KINDS)


def is_faceted(el):
    """Whether its body is made of flat faces: the engine draws exact curved faces cleanly by itself."""
    todo = [i for r in (el.Representation.Representations if el.Representation else ()) if r.RepresentationIdentifier == "Body" for i in r.Items]
    while todo:
        item = todo.pop()
        if any(item.is_a(kind) for kind in FACETED if not (kind == "IfcTessellatedFaceSet" and item.file.schema == "IFC2X3")):
            return True
        if item.is_a("IfcMappedItem"):
            todo += item.MappingSource.MappedRepresentation.Items
        elif item.is_a("IfcBooleanResult"):
            todo += [item.FirstOperand, item.SecondOperand]
    return False


def solids(ifc, model):
    """The meshes (world mm) of faceted equipment and of everything else, for drop_strips; both empty in a model without such equipment."""
    import multiprocessing

    import ifcopenshell.geom
    parts = [e for e in ifc.by_type("IfcElement") if e.Representation and not e.is_a("IfcFeatureElement")]
    faceted = [e for e in parts if is_equipment(e) and is_faceted(e)]
    if not faceted:
        return [], []
    rest, others = [e for e in parts if e not in set(faceted)], []
    if rest:
        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        it = ifcopenshell.geom.iterator(settings, ifc, multiprocessing.cpu_count(), include=rest)
        more = it.initialize()
        while more:
            shape = it.get().geometry
            others.append((np.array(shape.verts).reshape(-1, 3) * 1000, np.array(shape.faces).reshape(-1, 3)))
            more = it.next()
    return [model.mesh(e) for e in faceted], others


def outline(ifc, group):
    """Mark the cut equipment of one view and put it on top of what the view shows behind it. Returns how many parts."""
    cut = [g for g in group.childNodes if g.nodeType == 1 and g.getAttribute("ifc:guid") and is_equipment(ifc.by_guid(g.getAttribute("ifc:guid")))]
    for g in cut:
        g.setAttribute("class", g.getAttribute("class") + " blender-mcp-equipment")
        group.appendChild(g)
    return len(cut)


def edges(verts, faces):
    """A solid's edges, without those inside a flat face: (ends [n, 2, 3], the normals on both sides [n, 2, 3], whether it only parts two
    strips of a round face [n]). A fold between just two faces is a real corner however shallow; a round face bends on at the next strip."""
    v, f = np.asarray(verts, float).reshape(-1, 3), np.asarray(faces, int).reshape(-1, 3)
    none = np.zeros((0, 2, 3)), np.zeros((0, 2, 3)), np.zeros(0, bool)
    if not len(f):
        return none
    _, first, to = np.unique(np.round(v, 2), axis=0, return_index=True, return_inverse=True)
    v, f = v[first], to.ravel()[f]
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    size = np.linalg.norm(n, axis=1)
    f, n = f[size > 1e-6], n[size > 1e-6] / size[size > 1e-6][:, None]
    if not len(f):
        return none
    e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    of = np.tile(np.arange(len(f)), 3)
    order = np.lexsort((e[:, 1], e[:, 0]))
    e, of = e[order], of[order]
    start = np.flatnonzero(np.r_[True, (e[1:] != e[:-1]).any(1)])
    pair = np.diff(np.r_[start, len(e)]) == 2
    a = of[start]
    b = np.where(pair, of[np.minimum(start + 1, len(e) - 1)], a)
    bend = np.where(pair, (n[a] * n[b]).sum(1), -1.0)
    face = np.arange(len(f))  # the flat face each triangle is part of: the smallest number spreads over it
    while True:
        low, new = np.minimum(face[a], face[b])[bend > FLAT], face.copy()
        np.minimum.at(new, a[bend > FLAT], low)
        np.minimum.at(new, b[bend > FLAT], low)
        new = new[new]
        if (new == face).all():
            break
        face = new
    gentle = (bend <= FLAT) & (bend > GENTLE)
    pairs = np.stack([face[a[gentle]], face[b[gentle]]], 1)
    others = np.bincount(np.unique(np.concatenate([pairs, pairs[:, ::-1]]), axis=0)[:, 0], minlength=len(f)) if len(pairs) else np.zeros(len(f), int)
    soft = gentle & ((others[face[a]] > 1) | (others[face[b]] > 1))
    return v[e[start]][bend <= FLAT], np.stack([n[a], n[b]], 1)[bend <= FLAT], soft[bend <= FLAT]


def pieces(path):
    """A path's straight pieces: [((x, y), (x, y))]."""
    out = []
    for part in path.split("M")[1:]:
        closed = part.rstrip()[-1:] in ("Z", "z")
        at = [tuple(map(float, p.split(","))) for p in part.replace("L", " ").replace("Z", " ").replace("z", " ").split()]
        out += list(zip(at, at[1:] + (at[:1] if closed else [])))
    return out


def lie_on(points, lines, cell=3.0):
    """For each point whether one of the lines passes through it. Only lines near a patch of paper are compared with the points in it."""
    out = np.zeros(len(points), bool)
    if not len(points) or not len(lines):
        return out
    low, high = lines.min(1) - NEAR, lines.max(1) + NEAR
    _, patch = np.unique(np.floor(points / cell).astype(int), axis=0, return_inverse=True)
    patch = patch.ravel()
    order = np.argsort(patch, kind="stable")
    for some in np.split(order, np.flatnonzero(np.diff(patch[order])) + 1):
        p = points[some]
        close = ((low <= p.max(0)) & (high >= p.min(0))).all(1)
        a, d = lines[close, 0], lines[close, 1] - lines[close, 0]
        q = p[:, None] - a
        along = np.clip((q * d).sum(2) / np.maximum((d ** 2).sum(1), 1e-12), 0, 1)[..., None]
        out[some] = (((along * d - q) ** 2).sum(2) < NEAR ** 2).any(1) if len(a) else False
    return out


def lie_on_seen(points, lines, tris, cell=3.0):
    """Like lie_on, for lines and triangles with a third coordinate, the mm towards the viewer: only what is behind the view's plane and
    has nothing in front of it at that very place counts. An edge at the back of a tank is no reason to keep a line on its front."""
    out = np.zeros(len(points), bool)
    if not len(points) or not len(lines):
        return out
    low, high = lines[..., :2].min(1) - NEAR, lines[..., :2].max(1) + NEAR
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    flat = np.abs(area) > 1e-9  # one seen edge-on hides nothing
    a, b, c, area = a[flat], b[flat], c[flat], area[flat]
    least, most = np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c)
    _, patch = np.unique(np.floor(points / cell).astype(int), axis=0, return_inverse=True)
    patch = patch.ravel()
    order = np.argsort(patch, kind="stable")
    for some in np.split(order, np.flatnonzero(np.diff(patch[order])) + 1):
        p = points[some]
        close = ((low <= p.max(0)) & (high >= p.min(0))).all(1)
        start, d = lines[close, 0], lines[close, 1] - lines[close, 0]
        q = p[:, None] - start[:, :2]
        along = np.clip((q * d[:, :2]).sum(2) / np.maximum((d[:, :2] ** 2).sum(1), 1e-12), 0, 1)[..., None]
        which, line = np.nonzero(((along * d[:, :2] - q) ** 2).sum(2) < NEAR ** 2)
        at = start[line] + along[which, line] * d[line]
        behind = at[:, 2] <= 0.5
        which, at = which[behind], at[behind]
        if not len(at):
            continue
        over = ((least[:, :2] <= at[:, :2].max(0)) & (most[:, :2] >= at[:, :2].min(0))).all(1) & (least[:, 2] < 0)
        A, B, C, whole = a[over], b[over], c[over], area[over]
        for i in range(0, len(at), 64):
            x, y, z = at[i:i + 64, None].transpose(2, 0, 1)
            v = ((x - A[:, 0]) * (C[:, 1] - A[:, 1]) - (y - A[:, 1]) * (C[:, 0] - A[:, 0])) / whole
            w = ((B[:, 0] - A[:, 0]) * (y - A[:, 1]) - (B[:, 1] - A[:, 1]) * (x - A[:, 0])) / whole
            front = A[:, 2] + v * (B[:, 2] - A[:, 2]) + w * (C[:, 2] - A[:, 2])
            hidden = ((v > -1e-6) & (w > -1e-6) & (v + w < 1 + 1e-6) & (front <= 0.5) & (front > z + 1)).any(1)
            out[some[which[i:i + 64][~hidden]]] = True
    return out


def drop_strips(group, faceted, others, plane, page, scale):
    """Take the lines between the strips of round faces out of what a view shows beyond its cut. faceted: the meshes (world mm) of equipment
    made of flat faces; others: those of everything else. A line that is also an edge which can be seen stays. Returns how many pieces went."""
    plane = np.asarray(plane, float)
    u, w, towards, origin = plane[:3, 0], plane[:3, 1], plane[:3, 2], plane[:3, 3] * 1000
    soft, real, tris = [], [], []
    see = lambda p: np.concatenate([page[0][2] + (p - origin) @ u[:, None] / scale, page[1][2] - (p - origin) @ w[:, None] / scale,  # noqa: E731
                                    (p - origin) @ towards[:, None]], -1)
    for k, (verts, faces) in enumerate([*faceted, *others]):
        ends, normals, strip = edges(verts, faces)
        side = normals @ towards
        strip = strip & (side[:, 0] * side[:, 1] > 1e-6) if k < len(faceted) else np.zeros(len(ends), bool)  # where one side turns away it is the outline
        shown = see(ends)
        soft.append(shown[strip][..., :2])
        real.append(shown[~strip])
        tris.append(see(np.asarray(verts, float).reshape(-1, 3))[np.asarray(faces, int).reshape(-1, 3)])
    if not sum(map(len, soft)):
        return 0
    paths = [p for g in group.getElementsByTagName("g") if g.getAttribute("class") == "projection" for p in g.childNodes if p.nodeName == "path"]
    each = [(p, piece) for p in paths if set(p.getAttribute("d")) <= set("MLZz0123456789.,-+e \n\t") for piece in pieces(p.getAttribute("d"))]
    if not each:
        return 0
    line = np.array([piece for _, piece in each])
    points = (line[:, :1] + (line[:, 1:] - line[:, :1]) * np.array([0.1, 0.5, 0.9])[:, None]).reshape(-1, 2)
    gone = lie_on(points, np.concatenate(soft)).reshape(-1, 3).all(1)
    gone[gone] = ~lie_on_seen(points.reshape(-1, 3, 2)[gone].reshape(-1, 2), np.concatenate(real), np.concatenate(tris)).reshape(-1, 3).all(1)
    kept = {}
    for (p, piece), go in zip(each, gone):
        kept.setdefault(id(p), (p, []))[1].append(None if go else piece)
    for p, left in kept.values():
        if None not in left:
            continue
        d, last = [], None
        for piece in left:
            if piece:
                d += ([] if piece[0] == last else [f"M{piece[0][0]},{piece[0][1]}"]) + [f"L{piece[1][0]},{piece[1][1]}"]
            last = piece and piece[1]
        if d:
            p.setAttribute("d", " ".join(d))
        else:
            p.parentNode.removeChild(p)
    return int(gone.sum())
