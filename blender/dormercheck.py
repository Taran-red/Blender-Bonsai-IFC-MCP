"""Measures dormers and roof windows from the finished model's meshes: how many layers of roof lie over each spot and how high, whether the
walls close the dormer against both roofs, and where the window is. Shares nothing with dormers.py.

Axes: u to the right as seen from outside, n down the slope, both from the asked point on plan; z up. mm.
"""
import numpy as np
import shapely

from elementcheck import vertical_hits

NEAR = 3.0


def sloping(verts, tri):
    """Is this a sheet that slopes (between 2 and 80 degrees)?"""
    c = np.cross(verts[tri[:, 1]] - verts[tri[:, 0]], verts[tri[:, 2]] - verts[tri[:, 0]])
    size = np.linalg.norm(c, axis=1)
    big = np.argmax(size)
    return bool(0.17 < abs(c[big, 2]) / size[big] < 0.9994)


class Slope:
    """The sloping slab as the mesh has it: z = `under` - n * `s` for its underside at the asked point, `deep` more for its surface."""

    def __init__(self, verts, tri, at):
        c = np.cross(verts[tri[:, 1]] - verts[tri[:, 0]], verts[tri[:, 2]] - verts[tri[:, 0]])
        size = np.linalg.norm(c, axis=1)
        up = np.where(c[:, 2] > 0.05 * np.maximum(size, 1e-9), size, 0)
        n = c[np.argmax(up)] / size[np.argmax(up)]
        flat = np.hypot(n[0], n[1])
        self.out, self.s, self.at = n[:2] / flat, float(flat / n[2]), np.array(at, float)
        self.right = np.array([-self.out[1], self.out[0]])
        q = self.turn(verts)
        level = q[:, 2] + q[:, 1] * self.s  # of every corner, with the slope taken out
        self.under, self.deep = float(level.min()), float(level.max() - level.min())
        faces = q[tri[c[:, 2] > 0.05 * np.maximum(size, 1e-9)]][:, :, :2]
        whole = shapely.union_all(shapely.polygons(faces), grid_size=0.01)
        self.rim = shapely.union_all([shapely.Polygon(g.exterior) for g in getattr(whole, "geoms", [whole])])  # without its holes

    def turn(self, verts):
        d = verts[:, :2] - self.at
        return np.column_stack([d @ self.right, d @ self.out, verts[:, 2]])

    def lay(self, verts):
        """In the slab's own plane: across, up the slope, and square to it, 0 on its surface at the asked point."""
        q, k = self.turn(verts), np.hypot(1, self.s)
        z = q[:, 2] - self.under - self.deep
        return np.column_stack([q[:, 0], (z * self.s - q[:, 1]) / k, (z + q[:, 1] * self.s) / k])


def _asked(m, shape, width, glass, sill, head, pitch):
    """What was asked for, in numbers: the two edges, the front's height, the dormer's underside, the main roof's, and how far back it runs."""
    a, b, s = -width / 2, width / 2, m.s
    d = np.tan(np.radians(pitch)) if pitch is not None else s if shape == "gable" else s / 3
    eaves = m.under + m.deep + sill + glass[1] + head
    own = (lambda u, n: eaves + min(u - a, b - u) * d) if shape == "gable" else (lambda u, n: eaves - n * d)
    low = lambda n: m.under - n * s  # noqa: E731
    back = (m.under - own(0, 0)) / s if shape == "gable" else -(own(0, 0) - m.under) / (s - d)
    return a, b, d, eaves, own, low, back


def footprint(main, at, shape, width, glass, sill, head, overhang, pitch=None, **_):
    """The corners of the rectangle on plan that a dormer and its roof change."""
    m = Slope(*main, at)
    a, b, _, _, _, _, back = _asked(m, shape, width, glass, sill, head, pitch)
    return [m.at + u * m.right + n * m.out for u, n in ((a - overhang, back), (b + overhang, back), (b + overhang, overhang), (a - overhang, overhang))]


def window_footprint(main, at, width, height):
    m = Slope(*main, at)
    k = np.hypot(1, m.s)
    low, high = height / 2 / k, -height / 2 / k - m.deep * m.s / k ** 2
    return [m.at + u * m.right + n * m.out for u, n in ((-width / 2, low), (width / 2, low), (width / 2, high), (-width / 2, high))]


def crossing(main, at, others, ring, top=None):
    """Which of `others` ({name: mesh}) run through the hole in the slab with this outline on plan (up to `top` mm above the slab)."""
    m, hole = Slope(*main, at), shapely.Polygon(ring)
    q, out = m.turn(np.array([[*p, 0.0] for p in ring])), []
    spots = [(u, n) for u in np.linspace(q[:, 0].min(), q[:, 0].max(), 14)[1:-1] + 0.3 for n in np.linspace(q[:, 1].min(), q[:, 1].max(), 14)[1:-1] + 0.4]
    for name, (v, t) in others.items():
        w = m.turn(v)
        if np.any(w.max(0)[:2] < q.min(0)[:2]) or np.any(w.min(0)[:2] > q.max(0)[:2]):
            continue
        for u, n in spots:
            z = vertical_hits(w, t, u, n)
            low = m.under - n * m.s
            if len(z) and hole.contains(shapely.Point(m.at + u * m.right + n * m.out)) and z[-1] > low + 5 and z[0] < low + m.deep + (top or 0):
                out.append(name)
                break
    return out


def dormer(main, roofs, walls, window, at, shape, width, glass, sill, head, wall, overhang, pitch=None):
    """main: the mesh of the slab it stands in. roofs: {name: mesh} of every sloping slab, that one too. walls: {"front", "left", "right"}: meshes.
    glass: (width, height) of the window. ({what was measured}, problems)"""
    m = Slope(*main, at)
    a, b, d, eaves, own, low, back = _asked(m, shape, width, glass, sill, head, pitch)
    mid, s, out = own(0, 0), m.s, []
    meshes = {k: (m.turn(v), t) for k, (v, t) in roofs.items()}
    bad, spots, within = {}, 0, m.rim.buffer(-6)  # past its rim lie the roof's other slopes
    for u in np.linspace(a - overhang - 60, b + overhang + 60, 27) + 0.37:
        for n in np.linspace(back - 60, overhang + 60, 33) + 0.53:
            # how far this spot is on the right side of each edge; one that is nearly on an edge says nothing
            aside, before, over, clear = min(u - a, b - u), -n, own(u, n) - low(n), own(u, n) - low(n) - m.deep
            reach, end = min(u - a, b - u) + overhang, overhang - n
            inside, beside = aside > 0 and before > 0, aside < 0 < reach and before > 0
            if not within.contains(shapely.Point(u, n)) or min(abs(aside), abs(before), abs(reach), abs(end)) < 6 or min(abs(over), abs(clear) if not inside else 1e9) < 6 * max(s, d, 0.2):
                continue
            want = []
            if not (inside and over > 0 or beside and over > 0 > clear):  # beside it, the dormer's roof takes over where it comes down to the main one
                want.append(low(n))
            if reach > 0 and end > 0 and over > 0:
                want.append(own(u, n))
            got = [z for v, t in meshes.values() if len(z := vertical_hits(v, t, u, n)) >= 2]
            spots += 1
            if len(got) != len(want):
                bad.setdefault("layers", []).append((len(got), len(want)))
                continue
            for z, w in zip(sorted(got, key=lambda z: z[0]), sorted(want)):
                bad.setdefault("height", []).append(abs(float(z[0]) - w))
                bad.setdefault("thick", []).append(abs(float(z[-1] - z[0]) - m.deep))
    if "layers" in bad:
        less = sum(g < w for g, w in bad["layers"])
        out.append(f"{len(bad['layers'])} of {spots} places don't have the layers of roof they should ({less} too few, {len(bad['layers']) - less} too many)")
    for k, what in (("height", "the roof's underside is up to {:.0f} mm from where the pitch, the window and the slope put it"), ("thick", "its roof's thickness is up to {:.0f} mm from the main roof's")):
        if max(bad.get(k, [0])) > NEAR:
            out.append(what.format(max(bad[k])))
    q = {k: (m.turn(v), t) for k, (v, t) in walls.items()}
    sizes = {"front": ((a, b), (-wall, 0)), "left": ((a, a + wall), (None, -wall)), "right": ((b - wall, b), (None, -wall))}
    for k, spans in sizes.items():
        lo, hi = q[k][0].min(0), q[k][0].max(0)
        off = max(abs(x - y) for i, (x0, x1) in enumerate(spans) for x, y in ((lo[i], x0), (hi[i], x1)) if y is not None)
        if off > NEAR:
            out.append(f"its {k} wall is {off:.0f} mm out of place on plan")
    gap = 0.0
    for u in np.linspace(a + 5, b - 5, 24):
        z = vertical_hits(*q["front"], u, -0.43 * wall)
        gap = max(gap, abs(z[0] - low(-wall)), abs(z[-1] - own(u, -0.43 * wall))) if len(z) >= 2 else np.inf
    if gap > NEAR:
        out.append("its front wall doesn't close it" + (f" ({gap:.0f} mm off)" if np.isfinite(gap) else ": there is a gap in it"))
    tail = (m.under - eaves) / s if shape == "gable" else back
    for k, u, edge in (("left", a + 1, a), ("right", b - 1, b)):
        gap = 0.0
        for n in np.linspace(tail + 25, -wall - 3, 24):
            z = vertical_hits(*q[k], u, n)
            gap = max(gap, abs(z[0] - low(n)), abs(z[-1] - own(edge, n))) if len(z) >= 2 else np.inf
        if gap > NEAR:
            out.append(f"its {k} wall doesn't close the side between the two roofs" + (f" ({gap:.0f} mm off)" if np.isfinite(gap) else ": there is a gap in it"))
    base = m.under + m.deep + sill
    if window is None:
        out.append("it has no window")
    else:
        w = m.turn(window[0])
        lo, hi = w.min(0), w.max(0)
        off = max(abs(lo[0] + glass[0] / 2), abs(hi[0] - glass[0] / 2), abs(lo[2] - base), abs(hi[2] - base - glass[1]))
        if off > NEAR or lo[1] < -wall - NEAR or hi[1] > NEAR:
            out.append(f"its window is {max(off, hi[1], -wall - lo[1]):.0f} mm out of place")
        z = vertical_hits(*q["front"], 0.41, -0.43 * wall)
        if len(z) != 4 or max(abs(z[1] - base), abs(z[2] - base - glass[1])) > NEAR:
            out.append("the hole for its window isn't where the window belongs")
    return {"front_mm": round(float(width)), "eaves_mm": round(eaves), "ridge_mm" if shape == "gable" else "top_mm": round(mid if shape == "gable" else float(own(0, back))),
            "runs_back_mm": round(-back), "pitch_deg": round(float(np.degrees(np.arctan(d))), 1), "main_pitch_deg": round(float(np.degrees(np.arctan(s))), 1)}, out


def roof_window(main, window, at, width, height):
    """({what was measured}, problems): it lies in the slope, as large as asked, its middle over the asked point, in a hole of its own size."""
    m, out = Slope(*main, at), []
    slab, glass = (m.lay(main[0]), main[1]), m.lay(window[0])
    lo, hi = glass.min(0), glass.max(0)
    off = max(abs(lo[0] + width / 2), abs(hi[0] - width / 2), abs(lo[1] + height / 2), abs(hi[1] - height / 2))
    if off > NEAR:
        out.append(f"it is {off:.0f} mm from the place and size asked for")
    thick = m.deep / np.hypot(1, m.s)
    if lo[2] < -thick - NEAR or hi[2] > NEAR:
        out.append("it doesn't lie in the slope, between the roof's surface and its underside")
    x, y = np.meshgrid(np.linspace(-width / 2 + 6, width / 2 - 6, 9) + 0.13, np.linspace(-height / 2 + 6, height / 2 - 6, 9) + 0.17)
    if any(len(vertical_hits(*slab, *p)) for p in zip(x.ravel(), y.ravel())):
        out.append("the roof isn't open under it")
    beside = [(k * (width / 2 + 8), t * height) for k in (-1, 1) for t in np.linspace(-0.47, 0.47, 7)] + [(t * width, k * (height / 2 + 8)) for k in (-1, 1) for t in np.linspace(-0.47, 0.47, 7)]
    if any(len(vertical_hits(*slab, *p)) < 2 for p in beside):
        out.append("the hole is larger than the window")
    return {"width_mm": round(float(hi[0] - lo[0])), "height_mm": round(float(hi[1] - lo[1])), "pitch_deg": round(float(np.degrees(np.arctan(m.s))), 1)}, out
