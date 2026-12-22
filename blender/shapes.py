"""Geometry of stairs, pitched roofs and curved walls, worked out in plain numbers (mm, degrees; no IFC, no Blender).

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


TURNS = {"none": 0, "left": 90, "right": -90, "half_left": 180, "half_right": 180}


def stair_flights(height, going, waist, width, landings=(), risers=None):
    """A stair as straight flights joined by landings, in its own axes: x up the first flight from the foot of its first
    riser, y to the left with 0 in the middle of that flight, z up. Each landing: `after` (it is reached by that riser),
    `turn` (none, left, right, half_left, half_right), `length` (along the way in; not for quarter turns, which are
    square) and `gap` (between the two flights of a half turn). A landing takes the place of one tread."""
    whole = stair(height, going, waist, risers)
    n, r = whole["risers"], whole["riser"]
    if width <= 0:
        raise ValueError("width must be positive")
    marks = [0, *(int(p["after"]) for p in landings), n]
    if marks != sorted(set(marks)) and landings:
        raise ValueError(f"landings must be in order, after risers 2 to {n - 2} (this stair has {n} risers)")
    counts = [b - a for a, b in zip(marks, marks[1:])]
    if min(counts) < 2:
        raise ValueError(f"every flight needs at least 2 risers; the landings leave flights of {counts} (of {n} in all)")
    drop = waist / math.cos(math.atan2(r, going))
    x, y, heading, flights, slabs = 0.0, 0.0, 0, [], []
    for i, m in enumerate(counts):
        run, base = (m - 1) * going, marks[i] * r
        profile = [(0.0, 0.0)]
        for k in range(1, m):
            profile += [((k - 1) * going, k * r), (k * going, k * r)]
        if i < len(landings):  # its soffit runs on under the landing until it meets the landing's underside
            under = m * r - waist
            if under <= 1e-6:
                raise ValueError(f"landing {i + 1} is only {m * r:.0f} mm up: not above its own thickness ({waist:.0f} mm)")
            meet = (under + drop) * going / r
            profile += [(run, under), (meet, under)]
        elif i:
            profile.append((run, (m - 1) * r - drop))
        else:
            profile = whole["profile"]
        if i:  # starts on the landing's edge, as deep as its own waist
            profile.append((0.0, -drop))
        elif i < len(landings):
            profile.append((drop * going / r, 0.0))
        c, d = math.cos(math.radians(heading)), math.sin(math.radians(heading))
        at = lambda u, w, x=x, y=y, c=c, d=d: (x + u * c - w * d, y + u * d + w * c)  # noqa: E731  along, left -> stair axes
        flights.append({"at": (x, y), "base": base, "heading": heading, "risers": m, "run": run, "profile": profile})
        if i == len(landings):
            break
        p = landings[i]
        turn, gap = p["turn"], float(p.get("gap", 0))
        length = width if turn in ("left", "right") else float(p.get("length") or width)
        if length < meet - run - 1e-6:
            raise ValueError(f"landing {i + 1} is too short: {length:.0f} mm, at least {meet - run:.0f} mm for the flight below it")
        lo, hi = -width / 2, width / 2
        if turn == "half_left":
            hi += gap + width
        elif turn == "half_right":
            lo -= gap + width
        slabs.append({"outline": [at(run, lo), at(run + length, lo), at(run + length, hi), at(run, hi)],
                      "top": marks[i + 1] * r, "thickness": waist})
        x, y = {"none": at(run + length, 0), "left": at(run + width / 2, width / 2), "right": at(run + width / 2, -width / 2),
                "half_left": at(run, gap + width), "half_right": at(run, -gap - width)}[turn]
        heading += TURNS[turn]
    return {"risers": n, "riser": r, "going": going, "flights": flights, "landings": slabs}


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


def _side(side, length, width):
    """(point, size): a side's own axes, u along it (towards +x or +y) and v outwards from the wall's outer face -> plan,
    and how long the side is."""
    return {"-y": (lambda u, v: (u, -v), length), "+y": (lambda u, v: (u, width + v), length),
            "-x": (lambda u, v: (-v, u), width), "+x": (lambda u, v: (length + v, u), width)}[side]


def _check_wings(shape, length, width, overhang, ridge, wings):
    if wings and shape not in ("gable", "hip"):
        raise ValueError("wings are for gable and hip roofs")
    eaves = {"x": ("-y", "+y"), "y": ("-x", "+x")}[ridge] if shape == "gable" else ("-y", "+y", "-x", "+x")
    widest = min(length, width) if shape == "hip" else width if ridge == "x" else length
    by_side = {}
    for i, w in enumerate(wings, 1):
        if w["side"] not in eaves:
            raise ValueError(f"wing {i} is on {w['side']}, a gable end: put it on an eaves side ({' or '.join(eaves)}) or turn the ridge")
        if w["width"] <= 0 or w["length"] <= 0:
            raise ValueError(f"wing {i}: width and length must be positive")
        if w["width"] > widest + 1e-6:
            raise ValueError(f"wing {i} is wider ({w['width']:.0f} mm) than the main roof's span ({widest:.0f} mm): "
                             "make the wider part the main roof")
        size = _side(w["side"], length, width)[1]
        if w["offset"] < -1e-6 or w["offset"] + w["width"] > size + 1e-6:
            raise ValueError(f"wing {i} runs past the {w['side']} side: {w['offset']:.0f} to {w['offset'] + w['width']:.0f} of {size:.0f} mm")
        by_side.setdefault(w["side"], []).append((w["offset"], w["offset"] + w["width"], i))
    for rows in by_side.values():
        rows.sort()
        for a, b in zip(rows, rows[1:]):
            if b[0] - a[1] < 2 * overhang - 1e-6 or b[0] < a[1]:
                raise ValueError(f"wings {a[2]} and {b[2]} are {b[0] - a[1]:.0f} mm apart: too close for an overhang of "
                                 f"{overhang:.0f} mm on both")


def _area(ring):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) / 2


def _simple(ring):
    """Split an outline where one of its corners touches another of its edges, and drop what has no area."""
    ring = [p for p, q in zip(ring, ring[-1:] + ring[:-1]) if math.dist(p, q) > 1e-3]
    if len(ring) < 3 or abs(_area(ring)) < 1:
        return []
    n = len(ring)
    for i, p in enumerate(ring):
        for j in range(n):
            k = (j + 1) % n
            if i in (j, k):
                continue
            a, b = ring[j], ring[k]
            along = math.dist(a, p) + math.dist(p, b) - math.dist(a, b)
            if along < 1e-6:  # p lies on the edge j-k: two outlines that meet there
                turned = ring[i:] + ring[:i]
                m = (j - i) % n
                return _simple(turned[:m + 1]) + _simple([p] + turned[m + 1:])
    return [ring]


def _with_wings(planes, shape, length, width, overhang, wings):
    """Cut each wing's valleys out of the main plane it runs into, and add the wing's own planes. All planes have one
    pitch, so a valley runs at 45 degrees on plan, from the overhang's inner corner to the wing's ridge."""
    o, planes = overhang, dict(planes)
    out = {}
    for side, ring in planes.items():
        mine = [w for w in wings if w["side"] == side]
        point, size = _side(side, length, width)
        cuts = [[point(w["offset"] - o, o), point(w["offset"] + w["width"] / 2, -w["width"] / 2),
                 point(w["offset"] + w["width"] + o, o)] for w in mine]
        if cuts:
            on_eaves = [i for i, p in enumerate(ring) if min(math.dist(p, point(u, o)) for u in (-o, size + o)) < 1e-6]
            first = next(i for i in on_eaves if (i + 1) % len(ring) in on_eaves)
            ring = ring[first:] + ring[:first]  # the eaves are now ring[0] -> ring[1]
            (ex, ey), (fx, fy) = ring[0], ring[1]
            along = lambda p: (p[0] - ex) * (fx - ex) + (p[1] - ey) * (fy - ey)  # noqa: E731
            cuts = sorted((c if along(c[0]) < along(c[2]) else c[::-1] for c in cuts), key=lambda c: along(c[1]))
            ring = [ring[0], *(p for c in cuts for p in c), *ring[1:]]
        pieces = _simple(ring) if cuts else [ring]
        for k, piece in enumerate(pieces, 1):
            out[side if len(pieces) == 1 else f"{side} {k}"] = piece
    for i, w in enumerate(wings, 1):
        point, _ = _side(w["side"], length, width)
        a, b, mid, end = w["offset"] - o, w["offset"] + w["width"] + o, w["offset"] + w["width"] / 2, w["length"] + o
        tip = w["length"] - w["width"] / 2 if shape == "hip" else end
        low, high = ("-y", "+y") if w["side"][1] == "x" else ("-x", "+x")
        faces = {low: [(a, o), (a, end), (mid, tip), (mid, -w["width"] / 2)], high: [(b, end), (b, o), (mid, -w["width"] / 2), (mid, tip)]}
        if shape == "hip":
            faces[w["side"]] = [(a, end), (b, end), (mid, tip)]
        for name, ring in faces.items():
            ring = [point(u, v) for u, v in ring]
            out[f"Wing {i} {name}"] = ring if _area(ring) > 0 else ring[::-1]
    return out


def _wing_rise(w, shape, length, width, slope):
    """Height of a wing's underside, as _rise."""
    def rise(x, y):
        u, v = {"-y": (x, -y), "+y": (x, y - width), "-x": (y, -x), "+x": (y, x - length)}[w["side"]]
        u -= w["offset"]
        return slope * (min(u, w["width"] - u, w["length"] - v) if shape == "hip" else min(u, w["width"] - u))
    return rise


def roof(shape, length, width, pitch, thickness, overhang, ridge=None, low_side=None, wings=()):
    """Roof slabs over a length x width rectangle (the walls' outer faces) with a corner at (0, 0). Each plane: its plan
    outline (anticlockwise) and the underside's height at each corner. `vertical` is the slabs' thickness measured
    straight up, so neighbours meet in a clean mitre and the eaves are plumb. wings: lower roofs at right angles that run
    into an eaves side (`side`, `offset` along it towards +x or +y, `width`, `length` out from the wall's outer face)."""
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
    _check_wings(shape, length, width, overhang, ridge, wings)
    if wings:
        plans = _with_wings(plans, shape, length, width, overhang, wings)
    of = {f"Wing {i}": _wing_rise(w, shape, length, width, slope) for i, w in enumerate(wings, 1)}
    planes = [{"side": side, "outline": plan, "z": [of.get(side.rpartition(" ")[0], rise)(x, y) for x, y in plan]}
              for side, plan in plans.items()]
    top = max(rise(x, y) for x in (0, xm, length) for y in (0, ym, width))
    return {"planes": planes, "vertical": thickness / math.cos(math.radians(pitch)), "ridge": top, "ridge_axis": ridge,
            "low_side": low_side}


def gable_walls(shape, length, width, pitch, thickness, ridge=None, low_side=None, wings=()):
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
    for i, w in enumerate(wings, 1):
        point, _ = _side(w["side"], length, width)
        a, b = point(w["offset"], w["length"]), point(w["offset"] + w["width"], w["length"])
        if w["side"] in ("+y", "-x"):  # so that the house is on its left
            a, b = b, a
        run, h = w["width"], math.tan(math.radians(pitch)) * w["width"] / 2
        pointed.append({"side": f"Wing {i}", "start": a, "direction": ((b[0] - a[0]) / run, (b[1] - a[1]) / run), "length": run,
                        "height": h, "profile": [(0, 0), (run, 0), (run / 2, h)]})
    return pointed + level


def arc(start, through, end):
    """The circular arc from start through a point to end: centre, radius, the angle it starts at and how far it turns
    (radians, positive = anticlockwise)."""
    (ax, ay), (bx, by), (cx, cy) = start, through, end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    size = max(math.dist(start, end), math.dist(start, through), math.dist(through, end))
    if size < 1 or abs(d) < 1e-6 * size * size:
        raise ValueError("the three points lie on a straight line (leave out through_mm for a straight one)")
    sq = [x * x + y * y for x, y in (start, through, end)]
    x = (sq[0] * (by - cy) + sq[1] * (cy - ay) + sq[2] * (ay - by)) / d
    y = (sq[0] * (cx - bx) + sq[1] * (ax - cx) + sq[2] * (bx - ax)) / d
    a0, a1 = math.atan2(ay - y, ax - x), math.atan2(cy - y, cx - x)
    turn = (a1 - a0) % (2 * math.pi)
    return {"centre": (x, y), "radius": math.dist((x, y), start), "start_angle": a0,
            "sweep": turn if d > 0 else turn - 2 * math.pi}


def curved_wall(start, through, end, thickness, align="center"):
    """arc() plus the radii of the wall's two faces, right and left looking from start to end."""
    a = arc(start, through, end)
    left = {"center": thickness / 2, "left": thickness, "right": 0.0}[align]  # how far the body reaches to the left
    inward = 1 if a["sweep"] > 0 else -1  # turning left, the centre is on the left
    a["r_left"], a["r_right"] = a["radius"] - inward * left, a["radius"] + inward * (thickness - left)
    if min(a["r_left"], a["r_right"]) < 1:
        raise ValueError(f"a radius of {a['radius']:.0f} mm is too tight for a {thickness:.0f} mm thick wall")
    return a
