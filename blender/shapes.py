"""Geometry of stairs and pitched roofs, worked out in plain numbers (mm, degrees; no IFC, no Blender).

elements.py turns these into IFC solids. The verifier measures the result with elementcheck.py, which shares no code
with this file.
"""
import math

MAX_RISER_MM = 180.0  # a stair without a given riser count gets the fewest risers that keep each at or under this
SIDES = {"-y": ((0, 0), (1, 0)), "+x": ((1, 0), (1, 1)), "+y": ((1, 1), (0, 1)), "-x": ((0, 1), (0, 0))}  # walked anticlockwise


def stair(height, going, waist, risers=None):
    """A straight flight. Its side profile is (along, up) from the foot of the first riser: N risers and N-1 treads,
    because the floor it arrives at is the last step. waist: thickness of the slab under the steps, square to the slope."""
    if height <= 0 or going <= 0 or waist <= 0:
        raise ValueError("height, going and waist must be positive")
    n = math.ceil(height / MAX_RISER_MM - 1e-9) if risers is None else int(risers)
    if n < 2 or (risers is not None and n != risers):
        raise ValueError(f"a stair needs a whole number of risers, at least 2 risers (got {n if risers is None else risers})")
    r, run = height / n, (n - 1) * going
    profile = [(0.0, 0.0)]
    for k in range(1, n):
        profile += [((k - 1) * going, k * r), (k * going, k * r)]
    drop = waist / math.cos(math.atan2(r, going))  # the waist measured straight down
    under = (n - 1) * r - drop
    if under > 1e-6:
        profile += [(run, under), (drop * going / r, 0.0)]
    else:  # a short thick flight: solid down to the floor
        profile.append((run, 0.0))
    return {"risers": n, "treads": n - 1, "riser": r, "going": going, "run": run, "profile": profile}


def _rise(shape, length, width, slope, ridge, low_side):
    """Height of the roof's underside above the walls' top at plan point (x, y); 0 at the eaves' outer wall faces."""
    if shape == "gable":
        return (lambda x, y: slope * min(y, width - y)) if ridge == "x" else (lambda x, y: slope * min(x, length - x))
    if shape == "hip":
        return lambda x, y: slope * min(x, length - x, y, width - y)
    return {"-y": lambda x, y: slope * y, "+y": lambda x, y: slope * (width - y),
            "-x": lambda x, y: slope * x, "+x": lambda x, y: slope * (length - x)}[low_side]


def _options(shape, length, width, pitch, ridge, low_side):
    if shape not in ("gable", "hip", "shed"):
        raise ValueError(f"roof shape {shape!r} is not gable, hip or shed")
    if length <= 0 or width <= 0:
        raise ValueError("the roof's size must be positive")
    if not 5 <= pitch <= 75:
        raise ValueError(f"roof pitch {pitch:g} degrees is outside 5-75 (use a slab for a flat roof)")
    return ridge or ("x" if length >= width else "y"), low_side or "-y"


def roof(shape, length, width, pitch, thickness, overhang, ridge=None, low_side=None):
    """Roof slabs over a length x width rectangle (the walls' outer faces) with a corner at (0, 0). Each plane: its plan
    outline (anticlockwise) and the underside's height at each corner. `vertical` is the slabs' thickness measured
    straight up, so neighbours meet in a clean mitre and the eaves are plumb."""
    ridge, low_side = _options(shape, length, width, pitch, ridge, low_side)
    if thickness <= 0 or overhang < 0:
        raise ValueError("the roof's thickness must be positive and its overhang 0 or more")
    slope = math.tan(math.radians(pitch))
    rise = _rise(shape, length, width, slope, ridge, low_side)
    x0, y0, x1, y1 = -overhang, -overhang, length + overhang, width + overhang
    xm, ym = length / 2, width / 2
    if shape == "gable" and ridge == "x":
        plans = {"-y": [(x0, y0), (x1, y0), (x1, ym), (x0, ym)], "+y": [(x0, ym), (x1, ym), (x1, y1), (x0, y1)]}
    elif shape == "gable":
        plans = {"-x": [(x0, y0), (xm, y0), (xm, y1), (x0, y1)], "+x": [(xm, y0), (x1, y0), (x1, y1), (xm, y1)]}
    elif shape == "hip":
        half = min(length, width) / 2 + overhang
        a, b = ((x0 + half, ym), (x1 - half, ym)) if length >= width else ((xm, y0 + half), (xm, y1 - half))
        if length >= width:
            plans = {"-y": [(x0, y0), (x1, y0), b, a], "+x": [(x1, y0), (x1, y1), b],
                     "+y": [(x1, y1), (x0, y1), a, b], "-x": [(x0, y1), (x0, y0), a]}
        else:
            plans = {"-y": [(x0, y0), (x1, y0), a], "+x": [(x1, y0), (x1, y1), b, a],
                     "+y": [(x1, y1), (x0, y1), b], "-x": [(x0, y1), (x0, y0), a, b]}
        if math.dist(a, b) < 1e-6:  # a square plan: the ridge is a point
            plans = {k: p[:3] for k, p in plans.items()}
    else:
        plans = {low_side: [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]}
    planes = [{"side": side, "outline": plan, "z": [rise(x, y) for x, y in plan]} for side, plan in plans.items()]
    top = max(rise(x, y) for x in (0, xm, length) for y in (0, ym, width))
    return {"planes": planes, "vertical": thickness / math.cos(math.radians(pitch)), "ridge": top, "ridge_axis": ridge,
            "low_side": low_side}


def gable_walls(shape, length, width, pitch, thickness, ridge=None, low_side=None):
    """The walls that close the gap between level wall tops and the roof: gable triangles, and a shed roof's high side.
    Each runs start -> end along an outer face with its body on the left (inside); profile is (along, up)."""
    ridge, low_side = _options(shape, length, width, pitch, ridge, low_side)
    rise = _rise(shape, length, width, math.tan(math.radians(pitch)), ridge, low_side)
    pointed, level = [], []
    for side in ("-x", "+x", "-y", "+y"):
        (ax, ay), (bx, by) = [(x * length, y * width) for x, y in SIDES[side]]
        run = math.dist((ax, ay), (bx, by))
        h0, hm, h1 = rise(ax, ay), rise((ax + bx) / 2, (ay + by) / 2), rise(bx, by)
        if max(h0, hm, h1) < 1e-6:
            continue  # an eaves side
        ux, uy = (bx - ax) / run, (by - ay) / run
        if min(h0, h1) > 1e-6:  # a shed roof's high side, between the two end walls and as high as the roof at its inner face
            h = rise((ax + bx) / 2 - uy * thickness, (ay + by) / 2 + ux * thickness)
            n = run - 2 * thickness
            level.append({"side": side, "start": (ax + ux * thickness, ay + uy * thickness), "direction": (ux, uy),
                          "length": n, "height": h, "profile": [(0, 0), (n, 0), (n, h), (0, h)]})
            continue
        tip = (run / 2, hm) if h0 < 1e-6 and h1 < 1e-6 else (0, h0) if h0 > h1 else (run, h1)
        pointed.append({"side": side, "start": (ax, ay), "direction": (ux, uy), "length": run, "height": tip[1],
                        "profile": [(0, 0), (run, 0), tip]})
    return pointed + level
