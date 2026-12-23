"""Triangle meshes of pipe ends, flanges and plates for the piping tests, made without the code under test."""
import numpy as np

N = 72


def _axes(way):
    way = np.asarray(way, float) / np.linalg.norm(way)
    u = np.cross(way, (0, 0, 1) if abs(way[2]) < 0.9 else (1, 0, 0))
    u /= np.linalg.norm(u)
    return u, np.cross(way, u), way


def joined(*meshes):
    vs, fs, n = [], [], 0
    for v, f in meshes:
        vs.append(np.asarray(v, float))
        fs.append(np.asarray(f, int) + n)
        n += len(v)
    return np.vstack(vs), np.vstack(fs)


def tube(at, way, long, od, bore):
    """A hollow cylinder from `at` along `way`."""
    u, v, w = _axes(way)
    a = np.linspace(0, 2 * np.pi, N, endpoint=False)
    ring = np.outer(np.cos(a), u) + np.outer(np.sin(a), v)
    at = np.asarray(at, float)
    verts = np.vstack([at + ring * od / 2, at + ring * bore / 2, at + w * long + ring * od / 2, at + w * long + ring * bore / 2])
    faces = []
    for i in range(N):
        j = (i + 1) % N
        o0, o1, i0, i1 = i, j, N + i, N + j
        O0, O1, I0, I1 = o0 + 2 * N, o1 + 2 * N, i0 + 2 * N, i1 + 2 * N
        faces += [(o0, o1, O1), (o0, O1, O0), (i0, I1, i1), (i0, I0, I1), (o0, i1, o1), (o0, i0, i1), (O0, O1, I1), (O0, I1, I0)]
    return verts, np.array(faces)


def _sheet(outer, holes):
    """Triangles of a flat face with holes in 2D (points, faces), by constrained triangulation."""
    import pytest
    Delaunay = pytest.importorskip("scipy.spatial").Delaunay  # in the server's Python, not in Blender's
    pts = np.vstack([outer, *holes])
    d = Delaunay(pts)
    mid = pts[d.simplices].mean(1)

    def inside(p, ring):
        q = np.roll(ring, -1, 0)
        hit = ((ring[:, 1] > p[:, None, 1]) != (q[:, 1] > p[:, None, 1])) & (
            p[:, None, 0] < (q[:, 0] - ring[:, 0]) * (p[:, None, 1] - ring[:, 1]) / (q[:, 1] - ring[:, 1] + 1e-300) + ring[:, 0])
        return hit.sum(1) % 2 == 1
    keep = inside(mid, outer)
    for h in holes:
        keep &= ~inside(mid, h)
    f = d.simplices[keep]
    a, b, c = pts[f[:, 0]], pts[f[:, 1]], pts[f[:, 2]]
    flip = (b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0] < 0
    f[flip] = f[flip][:, ::-1]
    return pts, f


def _thick(outer, holes, at, way, thick):
    u, v, w = _axes(way)
    pts, f = _sheet(outer, holes)
    flat = np.asarray(at, float) + pts[:, :1] * u + pts[:, 1:] * v
    n, faces, start = len(pts), [*f[:, ::-1], *(f + len(pts))], 0
    for k, ring in enumerate([outer, *holes]):
        m = len(ring)
        for i in range(m):
            a, b = start + i, start + (i + 1) % m
            faces += [(a, b, b + n), (a, b + n, a + n)] if k == 0 else [(a, b + n, b), (a, a + n, b + n)]
        start += m
    return np.vstack([flat, flat + w * thick]), np.array(faces)


def _circle(x, y, d, n=N):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.stack([x + np.cos(a) * d / 2, y + np.sin(a) * d / 2], 1)


def flange_mesh(at, way, od, bore, thick, circle, count, hole):
    """A flat flange disc with a bore and bolt holes, from `at` along `way`."""
    turn = np.pi / count + 2 * np.pi * np.arange(count) / count
    return _thick(_circle(0, 0, od), [_circle(0, 0, bore), *(_circle(np.cos(t) * circle / 2, np.sin(t) * circle / 2, hole, 24) for t in turn)],
                  at, way, thick)


def plate():
    """A square base plate with four bolt holes, and one with a round hole in the middle."""
    sq = np.array([(-100, -100), (100, -100), (100, 100), (-100, 100)], float)
    a = _thick(sq, [_circle(x, y, 18, 24) for x in (-70, 70) for y in (-70, 70)], (0, 0, 0), (0, 0, 1), 15)
    return joined(a, _thick(sq, [_circle(0, 0, 60)], (500, 0, 0), (0, 0, 1), 15))


def lathe(at, way, outline):
    """A solid of revolution about `way` from `at`: outline [(radius, along)], from the axis round to the axis again."""
    u, v, w = _axes(way)
    a = np.linspace(0, 2 * np.pi, N, endpoint=False)
    ring = np.outer(np.cos(a), u) + np.outer(np.sin(a), v)
    verts, faces = np.vstack([np.asarray(at, float) + ring * r + w * z for r, z in outline]), []
    for k in range(len(outline) - 1):
        for i in range(N):
            j = (i + 1) % N
            p, q = k * N, (k + 1) * N
            faces += [(p + i, p + j, q + j), (p + i, q + j, q + i)]
    return verts, np.array(faces)


def shoulder():
    """A motor with a shaft: the face round the shaft is a flat ring, but nothing is open."""
    return lathe((0, 0, 0), (1, 0, 0), [(0, 0), (140, 0), (140, 500), (60, 500), (60, 640), (0, 640)])


def counterbore():
    """A block with a stepped hole: the step at the bottom is a flat ring round a hole, but no pipe end."""
    return lathe((0, 0, 0), (1, 0, 0), [(0, 0), (200, 0), (200, 500), (120, 500), (120, 400), (50, 400), (50, 100), (0, 100)])


def reducer(at, way, long, big, small, aside=(0, 0, 0)):
    """A reducer from `at` along `way`: big and small are (outside diameter, bore) of its two ends, aside how far the far end is off centre."""
    u, v, w = _axes(way)
    a = np.linspace(0, 2 * np.pi, N, endpoint=False)
    ring = np.outer(np.cos(a), u) + np.outer(np.sin(a), v)
    at, far = np.asarray(at, float), np.asarray(at, float) + w * long + np.asarray(aside, float)
    verts = np.vstack([at + ring * big[0] / 2, at + ring * big[1] / 2, far + ring * small[0] / 2, far + ring * small[1] / 2])
    return verts, tube(at, way, long, *big)[1]
