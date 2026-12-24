"""The verifier's own look at equipment on the drawings; shares no code with equipment.py.

It slices the model along straight scan lines and keeps what is nearest to the viewer. Where that changes from one part to another, jumps in
depth or turns a corner, the drawing needs a line; where a face only curves on, a line is wrong. Coordinates are a view's own, in mm of the
model: right, up, and towards the viewer from the view's plane."""
import numpy as np

CORNER, CURVE = np.cos(np.radians(40)), np.cos(np.radians(25))  # turns sharper than the first need a line, gentler than the second mustn't have one
STEP, NEAR = 0.15, 0.35  # mm of paper: between looks along a scan line; how far off a line may be


def _slice(verts, faces, up, level):
    """The cut through a mesh at one level: segments [n, 2, 2] of (along, depth) and their faces' normals."""
    along = 1 - up
    tri = verts[faces]
    side = tri[:, :, up] > level
    hit = side.any(1) & ~side.all(1)
    tri, side = tri[hit], side[hit]
    if not len(tri):
        return np.zeros((0, 2, 2)), np.zeros((0, 3))
    lone = np.where(side.sum(1) == 1, side.argmax(1), (~side).argmax(1))
    row = np.arange(len(tri))
    tip, ends = tri[row, lone], []
    for k in (1, 2):
        far = tri[row, (lone + k) % 3]
        t = (level - tip[:, up]) / (far[:, up] - tip[:, up])
        ends.append((tip + (far - tip) * t[:, None])[:, [along, 2]])
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    return np.stack(ends, 1), n / np.maximum(np.linalg.norm(n, axis=1), 1e-9)[:, None]


def _nearest(cuts, at):
    """What a viewer meets first behind the plane at every place along a scan line: (part number or -1, or -2 inside something the view
    cuts, depth, normal)."""
    who, deep, normal = np.full(len(at), -1), np.full(len(at), -np.inf), np.zeros((len(at), 3))
    inside = np.zeros(len(at), bool)
    for k, (seg, n) in enumerate(cuts):
        if not len(seg):
            continue
        a, b = seg[:, 0], seg[:, 1]
        low, high = np.minimum(a[:, 0], b[:, 0]), np.maximum(a[:, 0], b[:, 0])
        on = (at[:, None] >= low) & (at[:, None] < high)
        t = (at[:, None] - a[:, 0]) / np.where(np.abs(b[:, 0] - a[:, 0]) < 1e-9, 1e-9, b[:, 0] - a[:, 0])
        z = np.where(on, a[:, 1] + (b[:, 1] - a[:, 1]) * np.where(on, t, 0), -np.inf)
        inside |= ((z > 0) & on).sum(1) % 2 == 1
        z = np.where(z > 0, -np.inf, z)
        i = z.argmax(1)
        best = z[np.arange(len(at)), i]
        first = best > deep + 0.01
        who[first], deep[first], normal[first] = k, best[first], n[i[first]]
    who[inside] = -2
    return who, deep, normal


def line_problems(name, parts, lines, scale, rows=6):
    """How the drawn lines (view mm, [n, 2, 2]) fit what can be seen of one part. parts: every part's mesh by name, in view coordinates."""
    names = [name, *(n for n in parts if n != name)]
    own = parts[name][0]
    low, high = own.min(0), own.max(0)
    if high[2] > 0 or not len(own):  # cut by the view, or in front of it
        return []
    pad, near = 1.5 * scale, NEAR * scale
    boxes = [(parts[n][0].min(0), parts[n][0].max(0)) for n in names]
    names, meshes = zip(*[(n, (parts[n][0], np.asarray(parts[n][1], int).reshape(-1, 3))) for n, (a, b) in zip(names, boxes)
                          if (a[:2] < high[:2] + pad).all() and (b[:2] > low[:2] - pad).all()])
    needed = lost = clean = extra = 0
    where = {}
    for up in (0, 1):
        along = 1 - up
        at = np.arange(low[along] - pad, high[along] + pad, STEP * scale) + 0.0137
        side = lines[:, :, up]
        for level in low[up] + (high[up] - low[up]) * (np.arange(rows) + 0.437) / rows:
            who, deep, normal = _nearest([_slice(v, f, up, level) for v, f in meshes], at)
            crossing = (side[:, 0] > level) != (side[:, 1] > level)
            a, b = lines[crossing, 0], lines[crossing, 1]
            drawn = a[:, along] + (b[:, along] - a[:, along]) * (level - a[:, up]) / (b[:, up] - a[:, up])
            turn = (normal[1:] * normal[:-1]).sum(1)
            lean = np.abs(normal[:, along]) / np.maximum(np.abs(normal[:, 2]), 0.05)  # how fast the depth may change on the face itself
            deep = np.where(np.isfinite(deep), deep, -1e9)
            jump = np.abs(deep[1:] - deep[:-1]) > 3 * STEP * scale * np.maximum(lean[1:], lean[:-1]) + 5
            same = who[1:] == who[:-1]
            mine = (who[1:] == 0) | (who[:-1] == 0)
            hard = mine & ~((who[1:] == -2) | (who[:-1] == -2)) & (~same | jump | (turn < CORNER))
            loose = ~same | jump | (turn < CURVE)
            middle = (at[1:] + at[:-1]) / 2
            for x in middle[hard]:
                needed += 1
                if not len(drawn) or np.abs(drawn - x).min() > near:
                    lost += 1
                    where.setdefault("lost", (x, level) if up else (level, x))
            for x in drawn:
                i = int(np.searchsorted(at, x))
                if 0 < i < len(at) and who[i] == 0 and who[i - 1] == 0:
                    clean += 1
                    if not (np.abs(middle[loose] - x) < near).any():
                        extra += 1
                        where.setdefault("extra", (x, level) if up else (level, x))
    out = []
    if lost > max(1, 0.1 * needed) or needed <= 4 and lost:
        out.append(f"{name}: an edge that can be seen has no line at {lost} of {needed} places, such as {where['lost'][0]:.0f}, {where['lost'][1]:.0f}")
    if extra > 1:
        out.append(f"{name}: lines cross it at {extra} places where its face only curves on, such as {where['extra'][0]:.0f}, {where['extra'][1]:.0f}")
    return out


def material(verts, faces, scale, most=30):
    """Places well inside what a view's plane cuts of a part, [n, 2] in view mm; none when it isn't cut or is too thin to be seen filled."""
    verts, faces = np.asarray(verts, float), np.asarray(faces, int).reshape(-1, 3)
    if not len(faces) or verts[:, 2].min() >= 0 or verts[:, 2].max() <= 0:
        return np.zeros((0, 2))
    low, high = verts[:, :2].min(0), verts[:, :2].max(0)
    x, y = (np.linspace(low[k], high[k], most + 2)[1:-1] + 0.0137 for k in (0, 1))
    at = np.stack(np.meshgrid(x, y), -1).reshape(-1, 2)
    tri = verts[faces]
    tri = tri[tri[:, :, 2].max(1) > 0]

    def solid(p):
        a, b, c = tri[:, 0, :2], tri[:, 1, :2], tri[:, 2, :2]
        out = np.zeros(len(p), bool)
        for i in range(0, len(p), 100):
            q = p[i:i + 100, None]
            cross = lambda s, t: (t[:, 0] - s[:, 0]) * (q[..., 1] - s[:, 1]) - (t[:, 1] - s[:, 1]) * (q[..., 0] - s[:, 0])  # noqa: B023,E731
            u, v, w = cross(b, c), cross(c, a), cross(a, b)
            total = u + v + w
            hit = ((u > 0) & (v > 0) & (w > 0)) | ((u < 0) & (v < 0) & (w < 0))
            z = (u * tri[:, 0, 2] + v * tri[:, 1, 2] + w * tri[:, 2, 2]) / np.where(np.abs(total) < 1e-9, 1e-9, total)
            out[i:i + 100] = (hit & (z > 0)).sum(1) % 2 == 1
        return out
    keep, off = solid(at), 0.4 * scale
    for step in ((off, 0), (-off, 0), (0, off), (0, -off)):
        at = at[keep]
        if not len(at):
            break
        keep = solid(at + step)
    return at[keep] if len(at) else at
