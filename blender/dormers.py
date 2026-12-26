"""Dormers and roof windows in a sloping roof slab. dormercheck.py measures them.

A dormer stands in a hole through the slab: a front wall with a window, two side walls that taper out along the slope, and a gable or
shed roof as thick, straight down, as the main one, so that the two meet edge to edge. Every piece is a plain extrusion. Axes: u along the
eaves, to the right as seen from outside; n outwards, down the slope; z up. mm.
"""
import numpy as np
import shapely

RIDGE = 200  # mm: what stays of the main slab round a hole: under its ridge and beside its ends and hips
EDGE = 100  # mm: and above its low edge
APART = 100  # mm: between two holes, and between what overhangs one and the next


def _room(main, hole, what, taken):
    """Refuses a hole that leaves too little of the slab, or is in the way of another."""
    ring, h = shapely.Polygon(main["ring"]), shapely.Polygon(hole)
    a, back, b, front = h.bounds
    low = ring.intersection(shapely.LineString([((a + b) / 2, ring.bounds[1] - 1), ((a + b) / 2, ring.bounds[3] + 1)])).bounds
    if not low or low[3] - front < EDGE - 0.5:
        raise ValueError(f"{what} is too close to the low edge of the roof: {EDGE} mm of it have to stay in front; move at_mm up the slope")
    if back - low[1] < RIDGE - 0.5:
        raise ValueError(f"{what} would run into the ridge (or the upper edge): {RIDGE} mm of roof have to stay above it, {back - low[1]:.0f} are left; "
                         "make it lower or narrower, or move at_mm down the slope")
    if not ring.contains(h.buffer(RIDGE - 1, join_style="mitre").intersection(shapely.box(a - RIDGE, back, b + RIDGE, front))):
        raise ValueError(f"{what} is too close to an end or a hip of the roof: {RIDGE} mm have to stay beside it; move at_mm or make it narrower")
    for name, other in (taken or {}).items():
        gap = shapely.box(a, back, b, front).distance(other)
        if gap < APART:
            raise ValueError(f"{what} is too close to {name} ({gap:.0f} mm, {APART} needed): move at_mm")


def layout(main, shape, width, at, window, sill, head, wall, overhang, slope, taken=None):
    """main: {"ring": the slab's plan, "z0", "slope", "deep"}: its underside is z0 - n * slope high and its thickness, straight down, deep.
    at: (u, n) of the middle of its front, on the outer face. window: (width, height), sill above the roof's surface, head over it.
    slope: rise over run of its own roof; None: as steep as the main roof (gable) or a third of that (shed).

    {"planes": [{"side", "corners": [(u, n, z of the underside)]}], "hole": plan, "side": the side walls' outline [(n, z)], "foot", "eaves", "front", ...}"""
    z0, s, deep = main["z0"], main["slope"], main["deep"]
    a, b, f = at[0] - width / 2, at[0] + width / 2, at[1]
    under = lambda n: z0 - n * s  # noqa: E731
    if wall * s > deep - 20:
        raise ValueError(f"wall_mm {wall:.0f} is too thick for this roof: at most {(deep - 20) / s:.0f} mm")
    if window[0] > width - 2 * wall - 100:
        raise ValueError(f"the window ({window[0]:.0f} mm) is too wide for a front of {width:.0f} mm: at most {width - 2 * wall - 100:.0f} mm between the side walls")
    gable = shape == "gable"
    d = (s if gable else s / 3) if slope is None else slope
    if not gable and d > s - 0.05:
        raise ValueError(f"a shed dormer's roof has to be flatter than the main one ({np.degrees(np.arctan(s)):.0f} degrees): set pitch_deg lower")
    eaves = under(f) + deep + sill + window[1] + head  # of the front wall
    high = (lambda u, n: eaves + min(u - a, b - u) * d) if gable else (lambda u, n: eaves + (f - n) * d)
    if gable:
        meets = lambda u, up: (z0 + up - high(u, 0)) / s  # noqa: E731  where the dormer's underside is as high as the main one's, or its top (up = deep)
    else:
        meets = lambda u, up: (z0 + up - eaves - f * d) / (s - d)  # noqa: E731
    mid, end = (a + b) / 2, f + overhang
    l, r = a - overhang, b + overhang
    top = [(mid, meets(mid, 0))] if gable else []
    # beside the walls the main slab stops where the dormer's roof comes down to it: from there up that one is the roof
    beside = lambda wall, edge: [(wall, meets(wall, deep)), (edge, meets(edge, deep))] if overhang else []  # noqa: E731
    hole = [(a, f), *beside(a, l), (l, meets(l, 0)), *top, (r, meets(r, 0)), *reversed(beside(b, r)), (b, f)]
    if min(n for _, n in hole) >= f - wall:
        raise ValueError("the dormer is lower than the roof behind it")
    if overhang and max(meets(l, deep), meets(r, deep)) > f - 50:
        raise ValueError(f"overhang_mm {overhang:.0f} would go into the main roof beside the dormer: make it smaller")
    _room(main, hole, "the dormer", taken)
    if gable:
        rings = {"left": [(l, end), (l, meets(l, 0)), *top, (mid, end)], "right": [(mid, end), *top, (r, meets(r, 0)), (r, end)]}
    else:
        rings = {"shed": [(l, end), (l, meets(l, 0)), (r, meets(r, 0)), (r, end)]}
    inner = f - wall
    tail = meets(a, 0)
    return {"planes": [{"side": k, "corners": [(u, n, high(u, n)) for u, n in r]} for k, r in rings.items()], "hole": hole,
            "side": [(tail, under(tail)), (inner, under(inner)), (inner, high(a, inner))], "a": a, "b": b, "front": f, "inner": inner, "foot": under(inner),
            "eaves": eaves, "ridge": high(mid, f), "top": [(0, eaves), *([(width / 2, high(mid, f))] if gable else []), (width, eaves)], "slope": d,
            "head_inside": high(a, inner), "window": {"offset": (width - window[0]) / 2, "sill": under(f) + deep + sill - under(inner)}}


def in_slope(main, width, height, at, taken=None):
    """A window lying in the slope, its hole square through the slab. height: up the slope. at: (u, n) of its middle, on the roof's surface.
    {"corners": [(u, n, z)] on the surface, the low left one first, "hole": plan, "thick": the slab's thickness, square to it}"""
    s, deep = main["slope"], main["deep"]
    lean = float(np.hypot(1, s))
    run, thick = height / lean, deep / lean
    a, b, low, high = at[0] - width / 2, at[0] + width / 2, at[1] + run / 2, at[1] - run / 2
    hole = [(a, low), (b, low), (b, high - thick * s / lean), (a, high - thick * s / lean)]
    _room(main, hole, "the roof window", taken)
    return {"corners": [(u, n, main["z0"] - n * s + deep) for u, n in ((a, low), (b, low), (b, high), (a, high))], "hole": hole, "thick": thick}
