"""Small closed meshes for the geometry tests: (verts n x 3, triangles)."""
import math

import numpy as np


def _ears(ring):
    """Triangles of a simple anticlockwise polygon (concave ones too)."""
    idx, out = list(range(len(ring))), []
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])  # noqa: E731
    while len(idx) > 3:
        for k in range(len(idx)):
            i, j, m = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = ring[i], ring[j], ring[m]
            if cross(a, b, c) <= 1e-9:
                continue
            if any(cross(a, b, ring[q]) > 1e-9 and cross(b, c, ring[q]) > 1e-9 and cross(c, a, ring[q]) > 1e-9
                   for q in idx if q not in (i, j, m)):
                continue
            out.append((i, j, m))
            del idx[k]
            break
        else:  # only flat corners left: they add no area
            break
    return out + ([tuple(idx)] if len(idx) == 3 else [])


def prism(ring, height):
    ring = [tuple(map(float, p)) for p in ring]
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) < 0:
        ring = ring[::-1]
    n, caps = len(ring), _ears(ring)
    verts = np.array([(x, y, 0.0) for x, y in ring] + [(x, y, float(height)) for x, y in ring])
    tris = [(c, b, a) for a, b, c in caps] + [(a + n, b + n, c + n) for a, b, c in caps]
    for i in range(n):
        j = (i + 1) % n
        tris += [(i, j, j + n), (i, j + n, i + n)]
    return verts, np.array(tris)


def join(*meshes):
    vs, fs, n = [], [], 0
    for v, f in meshes:
        vs.append(np.asarray(v, float))
        fs.append(np.asarray(f) + n)
        n += len(v)
    return np.vstack(vs), np.vstack(fs)


def turned(verts, deg):
    a = math.radians(deg)
    return verts @ np.array([[math.cos(a), math.sin(a), 0], [-math.sin(a), math.cos(a), 0], [0, 0, 1]])
