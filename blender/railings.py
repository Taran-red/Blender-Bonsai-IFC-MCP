"""Geometry of railings, worked out in plain numbers (mm; no IFC, no Blender): posts, a top rail and upright balusters that
stand on the steps or the floor, beside a stair or along a path.

elements.py turns the pieces into IFC solids. The verifier measures the result with railcheck.py, which shares no code
with this file.
"""
import math

POST, RAIL, CAP = 50.0, 50.0, 40.0  # square posts; the top rail's width and height
BAR = 14.0  # square balusters
EDGE = 50.0  # from the stair's side to the railing's middle line
BAY = 1200.0  # posts are no further apart than this, give or take half a tread


def beside(s, width, side):
    """The straight runs of a railing along one side (left or right, looking up) of a stair from shapes.stair_flights, in the
    stair's axes. Each run: where it starts, its way on plan, its length, `line` (the height its rails follow, [(along, up)]:
    the steps' noses on a flight, the floor on a landing) and `floor` (what its posts and balusters stand on, [(from, to, up)])."""
    if width < 2 * EDGE + POST:
        raise ValueError(f"the stair is too narrow ({width:.0f} mm) for a railing {EDGE:.0f} mm inside its edge")
    left, r, going, flights = 1 if side == "left" else -1, s["riser"], s["going"], s["flights"]
    runs, start = [], 0.0  # start: how far before this flight's first riser its run begins (at a corner on the landing)

    def spot(f, u, aside=None):
        c, d = math.cos(math.radians(f["heading"])), math.sin(math.radians(f["heading"]))
        w = left * (width / 2 - EDGE) if aside is None else aside
        return f["at"][0] + u * c - w * d, f["at"][1] + u * d + w * c

    def way(degrees):
        return round(math.cos(math.radians(degrees)), 12), round(math.sin(math.radians(degrees)), 12)
    run = None
    for i, f in enumerate(flights):
        base, end, top = f["base"], f["run"], f["base"] + f["risers"] * r
        if run is None:
            run = {"at": spot(f, -start), "way": way(f["heading"]), "line": [], "floor": []}
            if start >= going:
                run["line"] = [(0.0, base), (start - going, base)]
            elif start:  # no room to come up to the first step's nose: the corner post takes the difference
                run["line"] = [(0.0, base + r - start * r / going)]
            if start:
                run["floor"] = [(0.0, start, base)]
            o = start
        run["line"] += [(o, base + r), (o + end, top)]
        run["floor"] += [(o + (k - 1) * going, o + k * going, base + k * r) for k in range(1, f["risers"])]
        if i == len(flights) - 1:
            runs.append({**run, "length": o + end})
            break
        g, slab = flights[i + 1], s["landings"][i]
        c, d = way(f["heading"])
        reach = max((x - f["at"][0]) * c + (y - f["at"][1]) * d for x, y in slab["outline"]) - end  # the landing's depth
        aside = -(g["at"][0] - f["at"][0]) * d + (g["at"][1] - f["at"][1]) * c  # where the next flight starts, to the left
        turn = round(g["heading"] - f["heading"]) % 360
        if turn == 0:
            run["floor"].append((o + end, o + end + reach, top))
            run["line"].append((o + end + reach - going, top))  # a landing is always longer than a tread (shapes.stair_flights)
            o += end + reach
            continue
        inner = (aside > 0) == (left > 0)
        start = EDGE if inner else reach - EDGE
        run["floor"].append((o + end, o + end + start, top))
        run["line"].append((o + end + start, top))
        runs.append({**run, "length": o + end + start})
        if turn == 180:  # and across the landing to the flight that comes back
            across = -left * (width / 2 - EDGE) + aside  # the same side of a flight that goes the other way
            span = across - left * (width / 2 - EDGE)
            runs.append({"at": spot(f, end + start), "way": way(f["heading"] + (90 if span > 0 else -90)), "length": abs(span),
                         "line": [(0.0, top), (abs(span), top)], "floor": [(0.0, abs(span), top)]})
        run = None
    return {"runs": runs, "closed": False}


def along(path, closed=False):
    """The runs of a railing whose middle line is a path on a level floor (up is measured from it)."""
    path = [tuple(map(float, p)) for p in path]
    if closed and len(path) > 3 and math.dist(path[0], path[-1]) < 1e-6:
        path = path[:-1]
    if len(path) < 2:
        raise ValueError("a railing's path needs at least two points")
    if closed and len(path) < 3:
        raise ValueError("a closed railing needs at least three points")
    runs = []
    for i, (a, b) in enumerate(zip(path, path[1:] + path[:1] if closed else path[1:]), 1):
        n = math.dist(a, b)
        if n < 2 * POST:
            raise ValueError(f"side {i} of the railing is too short: {n:.0f} mm, at least {2 * POST:.0f} mm for its two posts")
        runs.append({"at": a, "way": ((b[0] - a[0]) / n, (b[1] - a[1]) / n), "length": n, "line": [(0.0, 0.0), (n, 0.0)],
                     "floor": [(0.0, n, 0.0)]})
    for i in range(0 if closed else 1, len(runs)):
        (ax, ay), (bx, by) = runs[i - 1]["way"], runs[i]["way"]
        if ax * bx + ay * by < -0.7072:
            raise ValueError(f"the railing turns back too sharply at point {i + 1}: its rails would run into each other")
    return {"runs": runs, "closed": closed}


def length(railing):
    """Length along the top rail."""
    return sum(math.dist(a, b) for run in railing["runs"] for a, b in zip(run["line"], run["line"][1:]) if b[0] > a[0])


def _up(line, u):
    for (a, za), (b, zb) in zip(line, line[1:]):
        if b > a and u <= b:
            return za + (zb - za) * (u - a) / (b - a)
    return line[-1][1]


def _strip(line, a, b, high, low=None, foot=None):
    """Side profile from a to b, up to `high` over the line with its bends, from `low` over it or from a level foot."""
    us = [a, *(u for u, _ in line if a + 1e-6 < u < b - 1e-6), b]
    bottom = [(a, foot), (b, foot)] if low is None and foot is not None else [(u, _up(line, u) + (low or 0.0)) for u in us]
    return bottom + [(u, _up(line, u) + high) for u in reversed(us)]


def _stand(floor, u, half):
    """(place, height) for something `half` wide each way near u: moved along until it is on one step only. Without a floor
    (a ramp) it stands on the line itself."""
    if floor is None:
        return u, None
    lo, hi, z = next((p for p in floor if u <= p[1] + 1e-6), floor[-1])
    return (min(max(u, lo + half), hi - half), z) if hi - lo >= 2 * half else (u, z)


def build(railing, height, gap):
    """The pieces: {"what", "at", "way", "profile" [(along, up)], "thick"}, each an upright side profile given a thickness
    about its line. height: top of the rail over the floor or the steps' noses, measured straight up; gap: the widest
    clear space between balusters."""
    if height < 300:
        raise ValueError(f"a railing's height must be at least 300 mm (got {height:.0f})")
    if gap < 20:
        raise ValueError(f"the gap between balusters must be at least 20 mm (got {gap:.0f})")
    runs, closed, out = railing["runs"], railing["closed"], []
    half = POST / 2

    def piece(what, run, profile, thick):
        out.append({"what": what, "at": run["at"], "way": run["way"], "profile": profile, "thick": thick})

    def foot(run, a, b, k):  # under an end or corner post: the step or floor it stands on, or the ramp's own slope
        return [(u, run["floor"][k][2] if run["floor"] else _up(run["line"], min(max(u, 0.0), run["length"]))) for u in (a, b)]

    def end(run, u):  # the top of an end or corner post on this run: as high as its rail where they meet
        return max(_up(run["line"], min(max(v, 0.0), run["length"])) for v in (u - half, u + half)) + height
    for i, run in enumerate(runs):
        n, line = run["length"], run["line"]
        first, last = i == 0 and not closed, i == len(runs) - 1 and not closed
        a, b = half if first else 0.0, n - half if last else n  # the middles of its end posts
        if first:
            piece("post", run, [*foot(run, 0.0, POST, 0), (POST, end(run, a)), (0.0, end(run, a))], POST)
        after = None if last else runs[(i + 1) % len(runs)]
        top = end(run, b) if last else max(end(run, b), end(after, 0.0))
        piece("post", run, [*foot(run, b - half, b + half, -1), (b + half, top), (b - half, top)], POST)
        posts, bays = [a], math.ceil((b - a) / BAY - 1e-9)
        for k in range(1, bays):
            u = a + (b - a) * k / bays
            u, z = _stand(run["floor"], u, half)
            posts.append(u)
            piece("post", run, _strip(line, u - half, u + half, height - CAP, foot=z), POST)
        posts.append(b)
        if b - a <= POST + 1:
            continue
        piece("rail", run, _strip(line, a + half, b - half, height, low=height - CAP), RAIL)
        for p, q in zip(posts, posts[1:]):
            p, q = p + half, q - half
            clear = gap if len(run["floor"] or [0]) == 1 else gap - BAR / 2  # one may move that far to stand on a single step
            bars = max(0, math.ceil((q - p - clear) / (clear + BAR) - 1e-9))
            space = (q - p - bars * BAR) / (bars + 1)
            for k in range(bars):
                u, z = _stand(run["floor"], p + space + k * (space + BAR) + BAR / 2, BAR / 2)
                piece("baluster", run, _strip(line, u - BAR / 2, u + BAR / 2, height - CAP, foot=z), BAR)
    return out
