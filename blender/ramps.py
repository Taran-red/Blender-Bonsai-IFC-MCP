"""Geometry of ramps, worked out in plain numbers (mm; no IFC, no Blender): straight sloping runs joined by level landings, and
the line a railing beside one follows. elements.py turns it into IFC; the verifier measures the result with rampcheck.py, which
shares no code with this file.

The sizes used where a job names none come from the US Access Board's guide to ramps (a run rises 30 inches at most, a landing
where a ramp turns is 60 by 60 inches). Local building codes decide, and some are stricter."""
import math

RISE = 760.0  # a run rises no further before a landing
LANDING = 1525.0  # length of a landing the job gives no length for
LEAST = 300.0  # no landing is shorter
EDGE, CORNER = 50.0, 150.0  # from the ramp's side to a railing's middle line; the least a landing juts out for one to turn on it
TURNS = {"none": 0, "left": 90, "right": -90, "half_left": 180, "half_right": 180}


def _square(width):
    """Side of a quarter turn's landing: as the rule asks, or the ramp's own width; never a jut too small for a railing."""
    return max(width, LANDING) if width >= LANDING or width <= LANDING - CORNER else width + CORNER


def layout(height, width, slope, landings=None, thickness=None, top=0.0):
    """A ramp in its own axes: x up the first run from its foot, y to the left with 0 in the middle, z up. slope: how far it goes
    for each mm it rises (12 for 1 in 12). landings (lowest first): `turn`, and where given `up` (its height), `length` and `gap`
    (between the two runs of a half turn); without heights they share the rise evenly; None puts straight ones where a run would
    rise more than RISE. thickness: of the slab, straight down; without one the ramp is solid down to its foot. top: length of a
    level landing at the top."""
    if height <= 0 or width <= 0:
        raise ValueError("height and width must be positive")
    if not 4 <= slope <= 100:
        raise ValueError(f"a slope of 1 in {slope:g} is outside 1 in 4 to 1 in 100 (steeper: a stair)")
    if thickness is not None and thickness < 50:
        raise ValueError(f"the slab's thickness must be at least 50 mm (got {thickness:.0f}); leave it out for a solid ramp")
    if landings is None:
        landings = [{"turn": "none"}] * (math.ceil(height / RISE - 1e-9) - 1)
    said = [p["up"] for p in landings if "up" in p]
    if said and len(said) < len(landings):
        raise ValueError("give the height of the landings for all of them or none")
    ups = [0.0, *(said or [height * i / (len(landings) + 1) for i in range(1, len(landings) + 1)]), height]
    if any(b - a < 1 for a, b in zip(ups, ups[1:])):
        raise ValueError(f"the landings must be in order, between 0 and {height:.0f} mm up (got {[round(u) for u in ups[1:-1]]})")
    if 0 < top < LEAST:
        raise ValueError(f"the top landing must be at least {LEAST:.0f} mm long (got {top:.0f})")
    deep = math.inf if thickness is None else float(thickness)
    x, y, heading, runs, slabs = 0.0, 0.0, 0, [], []

    def at(u, w):
        c, d = round(math.cos(math.radians(heading)), 12), round(math.sin(math.radians(heading)), 12)
        return x + u * c - w * d, y + u * d + w * c

    def slab(outline, up):
        slabs.append({"outline": outline, "top": up, "bottom": max(up - deep, 0.0)})
    for i, (a, b) in enumerate(zip(ups, ups[1:])):
        run = (b - a) * slope
        under = [(run, max(b - deep, 0.0))]
        if a < deep < b:
            under.append(((deep - a) * slope, 0.0))
        profile = [(0.0, a), (run, b), *under, (0.0, max(a - deep, 0.0))]
        runs.append({"at": (x, y), "heading": heading, "run": run, "base": a, "rise": b - a,
                     "profile": [p for p, q in zip(profile, profile[-1:] + profile[:-1]) if math.dist(p, q) > 1e-6]})
        if i == len(landings):
            break
        p = landings[i]
        turn, gap, left = p["turn"], float(p.get("gap", 0)), 1 if p["turn"].endswith("left") else -1
        long = float(p.get("length") or (_square(width) if turn in ("left", "right") else max(width, LANDING) if turn != "none" else LANDING))
        if long < LEAST or gap < 0:
            raise ValueError(f"landing {i + 1} must be at least {LEAST:.0f} mm long (got {long:.0f}), and its gap not less than 0")
        if turn in ("left", "right") and long < width:
            raise ValueError(f"landing {i + 1} turns a quarter: it is square, at least as wide as the ramp ({width:.0f} mm, got {long:.0f})")
        far = {"none": width / 2, "left": long - width / 2, "right": long - width / 2}.get(turn, gap + 1.5 * width)
        slab([at(run, -left * width / 2), at(run + long, -left * width / 2), at(run + long, left * far), at(run, left * far)][::left], b)
        slabs[-1].update(turn=turn, length=long, gap=gap)
        x, y = at(run + long, 0) if turn == "none" else at(run, left * (gap + width)) if turn.startswith("half") else at(run + long - width / 2, left * far)
        heading += TURNS[turn]
    end = at(run + top, 0)
    if top:
        slab([at(run, -width / 2), at(run + top, -width / 2), at(run + top, width / 2), at(run, width / 2)], height)
        slabs[-1].update(turn=None, length=float(top), gap=0.0)
    return {"slope": float(slope), "height": float(height), "runs": runs, "landings": slabs, "end": end, "end_heading": heading % 360}


def _legs(s, width, side):
    """The ramp's edge on one side (left or right, looking up) as straight legs: {"at", "heading", "length", "line": [(along, up)]}."""
    mine, legs = 1 if side == "left" else -1, []

    def leg(at, heading, points):
        legs.append({"at": at, "heading": heading, "line": points, "length": points[-1][0]})
    before = 0.0  # how much of the landing the edge of the next run starts with
    go_on = False  # does the edge run straight on from the last leg?
    for i, r in enumerate(s["runs"]):
        c, d = round(math.cos(math.radians(r["heading"])), 12), round(math.sin(math.radians(r["heading"])), 12)
        at = lambda u, w: (r["at"][0] + u * c - w * d, r["at"][1] + u * d + w * c)  # noqa: E731,B023
        points = [(-before, r["base"]), (0.0, r["base"]), (r["run"], r["base"] + r["rise"])][0 if before else 1:]
        if go_on:
            o = legs[-1]["length"]
            legs[-1]["line"] += [(o + u, z) for u, z in points[1:]]
        else:
            leg(at(points[0][0], mine * width / 2), r["heading"], [(u - points[0][0], z) for u, z in points])
        last, before, go_on = legs[-1], 0.0, False
        slab, top = s["landings"][i] if i < len(s["landings"]) else None, r["base"] + r["rise"]

        def level(more):
            last["line"].append((last["line"][-1][0] + more, top))  # noqa: B023
        if slab and slab["turn"] in (None, "none"):
            level(slab["length"])
            go_on = True
        elif slab:
            inner, long = (1 if slab["turn"].endswith("left") else -1) == mine, slab["length"]
            half, turn = slab["turn"].startswith("half"), r["heading"] + (90 if slab["turn"].endswith("left") else -90)
            if not inner:
                level(long)
            if half:
                leg(at(r["run"] + (0 if inner else long), mine * width / 2), turn,
                    [(0.0, top), (slab["gap"] + (0 if inner else 2 * width), top)])
                before = 0.0 if inner else long
            elif not inner:
                before = long
            elif long > width:
                if long - width < CORNER - 1e-6:
                    raise ValueError(f"landing {i + 1} juts out {long - width:.0f} mm: no room for the railing's corner; make it "
                                     f"{width:.0f} mm (the ramp's width) or at least {width + CORNER:.0f} mm")
                leg(at(r["run"], mine * width / 2), turn, [(0.0, top), (long - width, top)])
                leg(at(r["run"], mine * (width / 2 + long - width)), r["heading"], [(0.0, top), (long - width, top)])
        last["length"] = last["line"][-1][0]
    return legs


def beside(s, width, side, open_top=False):
    """The straight runs of a railing along one side of a ramp from layout(), as railings.build takes them: EDGE inside the ramp's
    side and round its landings. They have no `floor`: posts and balusters stand on the line itself. open_top: stop
    where the top landing starts, for a door beside it."""
    if open_top:
        if not s["landings"] or s["landings"][-1]["turn"] is not None:
            raise ValueError("leave_top_landing_open is for a ramp with a top landing (top_landing_mm)")
        s = {**s, "landings": s["landings"][:-1]}
    if width < 2 * EDGE + 50:
        raise ValueError(f"the ramp is too narrow ({width:.0f} mm) for a railing {EDGE:.0f} mm inside its edge")
    legs, runs = _legs(s, width, side), []

    def way(leg):
        a = math.radians(leg["heading"])
        return round(math.cos(a), 12), round(math.sin(a), 12)

    def inward(leg):
        (c, d), k = way(leg), 1 if side == "left" else -1
        return k * d, -k * c
    dot = lambda p, q: p[0] * q[0] + p[1] * q[1]  # noqa: E731
    for i, leg in enumerate(legs):
        u, n = way(leg), inward(leg)
        start = EDGE * dot(inward(legs[i - 1]), u) if i else 0.0
        end = leg["length"] + (EDGE * dot(inward(legs[i + 1]), u) if i + 1 < len(legs) else 0.0)
        line = leg["line"]
        inside = [(p, z) for p, z in line if start + 1e-6 < p < end - 1e-6]
        line = [(start, _up(line, start)), *inside, (end, _up(line, end))]
        runs.append({"at": (leg["at"][0] + u[0] * start + n[0] * EDGE, leg["at"][1] + u[1] * start + n[1] * EDGE), "way": u,
                     "line": [(p - start, z) for p, z in line], "floor": None, "length": end - start})
    return {"runs": runs, "closed": False}


def _up(line, u):
    if u <= line[0][0]:
        return line[0][1]
    for (a, za), (b, zb) in zip(line, line[1:]):
        if b > a and u <= b:
            return za + (zb - za) * (u - a) / (b - a)
    return line[-1][1]
