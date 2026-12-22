"""The verifier's own measuring of stairs and roofs, from meshes (mm). It shares no code with shapes.py/elements.py:
it looks straight down (or up) through the solid at many points and compares what it hits with what the job asked for.
"""
import math

import numpy as np

COMFORT = (550, 700)  # 2 x riser + going, mm: the usual rule for a comfortable stair


def vertical_hits(verts, faces, x, y):
    """Heights where the vertical line through (x, y) crosses the mesh, lowest first."""
    t = verts[faces]
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    d = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    ok = np.abs(d) > 1e-9  # upright faces have no height to hit
    a, b, c, d = a[ok], b[ok], c[ok], d[ok]
    u = ((x - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (y - a[:, 1])) / d
    w = ((b[:, 0] - a[:, 0]) * (y - a[:, 1]) - (x - a[:, 0]) * (b[:, 1] - a[:, 1])) / d
    inside = (u >= 0) & (w >= 0) & (u + w <= 1)
    z = np.sort(a[inside, 2] + u[inside] * (b[inside, 2] - a[inside, 2]) + w[inside] * (c[inside, 2] - a[inside, 2]))
    return z[np.r_[True, np.diff(z) > 0.01]] if len(z) else z  # a line through a shared edge hits both faces


def _over(mesh, x, y):
    lo, hi = mesh[0].min(0), mesh[0].max(0)
    return lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1]


def stair(verts, faces, risers, height, going, width):
    """Measure a flight in its own axes: x along it from the first riser, y across it (0 = middle), z up from its foot."""
    r, run, problems, tops = height / risers, (risers - 1) * going, [], [0.0]
    lo, hi = verts.min(0), verts.max(0)
    if abs((hi[0] - lo[0]) - run) > 1 or abs(lo[0]) > 1:
        problems.append(f"the flight is {hi[0] - lo[0]:.0f} mm long from {lo[0]:.0f}, expected {run:.0f} from 0")
    if abs((hi[1] - lo[1]) - width) > 1 or abs(hi[1] + lo[1]) > 2:
        problems.append(f"the flight is {hi[1] - lo[1]:.0f} mm wide, expected {width:.0f} about its middle line")
    for k in range(1, risers):
        z = [h[-1] for h in (vertical_hits(verts, faces, (k - 0.5) * going, s * width) for s in (-0.31, 0.29)) if len(h)]
        tops.append(max(z) if z else float("nan"))
        if len(z) < 2 or max(abs(v - k * r) for v in z) > 1:
            problems.append(f"step {k} rises to {tops[-1]:.0f} mm, expected {k * r:.0f}")
    rise = float(np.nanmean(np.diff(tops))) if len(tops) > 1 else 0.0
    return {"problems": problems[:6], "riser_mm": round(rise, 1), "going_mm": round(float(hi[0] - lo[0]) / (risers - 1), 1),
            "steps": risers - 1}


def comfort(riser, going):
    """Warnings for a stair that is built as asked but hard to walk. Local building codes decide; these are common limits."""
    out = []
    if riser > 190:
        out.append(f"steep: each step rises {riser:.0f} mm (190 is a common limit)")
    if going < 220:
        out.append(f"short going: {going:.0f} mm deep treads (220 is a common minimum)")
    step = 2 * riser + going
    if not out and not COMFORT[0] <= step <= COMFORT[1]:
        out.append(f"2 x riser + going is {step:.0f} mm (comfortable is {COMFORT[0]}-{COMFORT[1]})")
    return out


def headroom(risers, height, going, width, others):
    """Least clear height over the treads under any other element ({name: (verts, faces)} in the flight's axes).
    0 when a tread is inside something. min_mm is None with nothing overhead."""
    best = {"min_mm": None, "over": None, "tread": None, "by_tread": {}}
    for k in range(1, risers):
        z = k * height / risers
        for x in ((k - 1) * going + 1.3, (k - 0.5) * going, k * going - 1.7):
            for y in (-0.47 * width, 0.013 * width, 0.46 * width):
                for name, mesh in others.items():
                    if not _over(mesh, x, y):
                        continue
                    up = vertical_hits(*mesh, x, y)
                    up = up[up > z + 1]
                    if len(up):
                        clear = 0.0 if len(up) % 2 else float(up[0] - z)
                        best["by_tread"][k] = round(min(clear, best["by_tread"].get(k, clear)), 1)
                        if best["min_mm"] is None or clear < best["min_mm"]:
                            best.update(min_mm=round(clear, 1), over=name, tread=k)
    return best


def too_low(room, least):
    """First and last tread with less than `least` clear height, or None."""
    low = [k for k, clear in room["by_tread"].items() if clear < least]
    return (min(low), max(low)) if low else None


def arrives(run, height, width, others):
    """Name of the element whose top is level with the top of the stair just past its end, or None."""
    for name, mesh in others.items():
        for y in (0.013 * width, -0.3 * width, 0.31 * width):
            if _over(mesh, run + 50, y) and np.any(np.abs(vertical_hits(*mesh, run + 50, y) - height) <= 5):
                return name
    return None


def roof(verts, faces, shape, length, width, pitch, thickness, overhang, ridge=None, low_side=None):
    """Measure a whole roof in its own axes: the building's outer wall faces run from (0, 0) to (length, width), z from
    the wall tops. Every point over the building must be under exactly one slab, at the height the pitch gives."""
    slope = math.tan(math.radians(pitch))
    if shape == "gable":  # height follows the distance to the nearest eaves
        across = (ridge or ("x" if length >= width else "y")) == "x"
        def run(x, y): return min(y, width - y) if across else min(x, length - x)
    elif shape == "hip":
        def run(x, y): return min(x, length - x, y, width - y)
    else:
        low = low_side or "-y"
        def run(x, y): return {"-y": y, "+y": width - y, "-x": x, "+x": length - x}[low]
    bare, double, off, thick, worst = 0, 0, 0, [], (0.0, 0, 0)
    n = 11
    for i in range(n):
        for j in range(n):
            x, y = (i + 0.4137) / n * length, (j + 0.5719) / n * width  # off every ridge, hip and mid line
            z = vertical_hits(verts, faces, x, y)
            if len(z) < 2:
                bare += 1
                continue
            double += len(z) > 2
            err = float(z[0] - slope * run(x, y))
            off += abs(err) > 2
            worst = max(worst, (abs(err), round(x), round(y)))
            thick.append(float(z[1] - z[0]) * math.cos(math.radians(pitch)))
    problems = []
    if bare:
        problems.append(f"{bare} of {n * n} points of the building are not covered by the roof")
    if double:
        problems.append(f"{double} of {n * n} points are under overlapping roof slabs")
    if off:
        problems.append(f"the underside is up to {worst[0]:.0f} mm off at ({worst[1]}, {worst[2]}): wrong pitch, shape or height")
    if thick and max(abs(t - thickness) for t in thick) > 1:
        problems.append(f"the slabs are {np.median(thick):.0f} mm thick, expected {thickness:.0f}")
    lo, hi = verts.min(0), verts.max(0)
    out = [-lo[0], -lo[1], hi[0] - length, hi[1] - width]
    if max(abs(o - overhang) for o in out) > 1:
        problems.append(f"the overhang is {min(out):.0f}-{max(out):.0f} mm, expected {overhang:.0f}")
    up = float(np.median(thick)) / math.cos(math.radians(pitch)) if thick else 0.0
    return {"problems": problems, "ridge_mm": round(float(hi[2]) - up, 1), "covered_points": n * n - bare,
            "thickness_mm": round(float(np.median(thick)), 1) if thick else None}
