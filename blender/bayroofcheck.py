"""Measures the roof over a bay in the finished model against what the job asked for: covered everywhere, the pitch, the
thickness and the overhang, tight against the wall above, closed at the sides, no window behind it. Shares nothing with
bayroof.py.
"""
import math

import numpy as np

from elementcheck import vertical_hits
from movecheck import BETWEEN, NEAR, _along

BESIDE = 350  # how far the wall above may stand in or out from where the wall was, mm


def _box(m, by):
    q = _along(m["v"], by)
    return q.min(0), q.max(0)


def wrong(new, step, bay, thick_wall):
    """new: measure() of the finished model. step: {"by", "roof": {"pitch", "thickness", "overhang", "slab", "cheeks"}}. bay: the
    outline of the moved part and its heights (shape, from z, to z) as partcheck.py expects it. (what it found, problems)"""
    by, ask = step["by"], step["roof"]
    a, _, b, outer = bay[0].bounds
    top, was = bay[2], bay[0].bounds[3] - float(np.hypot(*by))
    slab, cheeks = new.get(ask["slab"]), [new[g] for g in ask["cheeks"] if g in new]
    if slab is None:
        return [], ["there is no roof over the bay"]
    name = slab["name"]
    above = {}
    for g, m in new.items():
        lo, hi = _box(m, by)
        if m["kind"] == "IfcWall" and g not in ask["cheeks"] and top - 50 <= lo[2] <= top + BETWEEN and hi[0] - lo[0] > hi[1] - lo[1] \
                and abs(hi[1] - was) < BESIDE and min(b, hi[0]) - max(a, lo[0]) > NEAR:
            above[g] = lo, hi
    if not above:
        return [], [f"{name}: there is no wall above for it to stand against"]
    face = max(hi[1] for _, hi in above.values())
    mid, base = ((a + b) / 2, (face + outer) / 2), top
    for g, m in new.items():
        if m["kind"] in ("IfcSlab", "IfcCovering") and g != ask["slab"] and not m["tilted"]:
            q = _along(m["v"], by)
            if top - 50 <= q[:, 2].min() <= top + BETWEEN and len(z := vertical_hits(q, m["t"], *mid)):
                base = max(base, float(z[-1]))
    slope, over = math.tan(math.radians(ask["pitch"])), ask["overhang"]
    under = lambda y: base + (outer - y) * slope  # noqa: E731
    q, problems = _along(slab["v"], by), []
    lo, hi = q.min(0), q.max(0)
    out = {"left": a - lo[0], "right": hi[0] - b, "front": hi[1] - outer}
    if max(abs(v - over) for v in out.values()) > NEAR:
        problems.append(f"{name}: the overhang is " + ", ".join(f"{v:.0f} mm ({k})" for k, v in out.items()) + f", not {over:.0f} mm")
    if abs(lo[1] - face) > NEAR:
        problems.append(f"{name}: it is {abs(lo[1] - face):.0f} mm " + ("away from" if lo[1] > face else "inside") + " the wall above")
    bare, off, deep = 0, 0.0, []
    for x in np.linspace(a, b, 9)[:-1] + (b - a) / 17:
        for y in np.linspace(face, outer, 9)[:-1] + (outer - face) / 17:
            z = vertical_hits(q, slab["t"], x, y)
            if len(z) != 2:
                bare += 1
                continue
            off = max(off, abs(float(z[0]) - under(y)))
            deep.append(float(z[1] - z[0]) * math.cos(math.radians(ask["pitch"])))
    if bare:
        problems.append(f"{name}: {bare} of 64 places in the bay aren't under one layer of roof")
    if off > NEAR:
        problems.append(f"{name}: its underside is up to {off:.0f} mm from where {ask['pitch']:g} degrees puts it")
    if deep and max(abs(d - ask["thickness"]) for d in deep) > NEAR:
        problems.append(f"{name}: it is {np.median(deep):.0f} mm thick, not {ask['thickness']:.0f} mm")
    problems += _sides(name, cheeks, by, (a, b), (face, outer), base, under, thick_wall)
    for m in new.values():
        if m["kind"] == "opening" and m["host"] in above:
            low, high = _box(m, by)
            if high[0] > lo[0] and low[0] < hi[0] and high[2] > base and low[2] < hi[2] - NEAR:
                filled = next((x["name"] for x in new.values() if x["host"] == m["host"] and x["kind"] != "opening" and np.abs(x["v"].mean(0) - m["v"].mean(0)).max() < 200), m["name"])
                problems.append(f"{name}: it covers {filled} in the wall above")
    if hi[2] > min(h[2] for _, h in above.values()) + NEAR:
        problems.append(f"{name}: it reaches over the top of the wall above")
    said = f"{name}: {ask['pitch']:g} degrees, {ask['thickness']:.0f} mm thick, {over:.0f} mm overhang; {hi[2] - base:.0f} mm up the wall above"
    return [said], problems


def _sides(name, cheeks, by, ends, depth, base, under, t):
    """Between the bay's end walls and the roof: closed on both sides, as thick as the wall below, and nothing else."""
    (a, b), (face, outer), out = ends, depth, []
    if under(face) - base < 1:
        return [f"{name}: a flat roof has no side walls, but there are {len(cheeks)}"] if cheeks else []
    if len(cheeks) != 2:
        out.append(f"{name}: {len(cheeks)} side walls under it, not 2")
    for which, x0 in (("one side", a), ("the other side", b - t)):
        near = min(cheeks, key=lambda m: abs(_box(m, by)[0][0] - x0), default=None)
        if near is None:
            continue
        q = _along(near["v"], by)
        lo, hi = q.min(0), q.max(0)
        gap = np.abs(np.array([lo[0] - x0, hi[0] - x0 - t, lo[1] - face, hi[1] - outer, lo[2] - base, hi[2] - under(face)])).max()
        for y in np.linspace(face, outer, 12)[1:-1] + 0.3:
            z = vertical_hits(q, near["t"], x0 + 0.37 * t, y)
            gap = max(gap, abs(z[0] - base), abs(z[1] - under(y))) if len(z) == 2 else max(gap, under(y) - base)
        if gap > NEAR:
            out.append(f"{name}: the side wall on {which} doesn't close the gap under it ({gap:.0f} mm off)")
    return out
