"""The verifier's own measuring of stairs, roofs and curved walls, from meshes (mm). It shares no code with shapes.py/elements.py:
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


HEADINGS = {"none": 1, "left": 1j, "right": -1j, "half_left": -1, "half_right": -1}


def stair_path(risers, going, width, landings=()):
    """Where each flight starts and which way it goes, and each landing's middle and half sizes, walked from the job's
    own numbers in the plane of complex numbers (x + iy; the first flight goes along +x from 0)."""
    at, way, done, flights, stops = 0j, 1 + 0j, 0, [], []
    for p in [*landings, None]:
        n = (int(p["after"]) if p else risers) - done
        flights.append({"from": at, "way": way, "first": done, "risers": n})
        done += n
        at += way * (n - 1) * going
        if p is None:
            return flights, stops, at, way
        turn, gap = p["turn"], float(p.get("gap") or 0)
        if turn in ("left", "right"):
            stops.append({"mid": at + way * width / 2, "way": way, "half": (width / 2, width / 2), "level": done})
            at += way * width / 2 + way * HEADINGS[turn] * width / 2
        else:
            deep = float(p.get("length") or width)
            if turn == "none":
                stops.append({"mid": at + way * deep / 2, "way": way, "half": (deep / 2, width / 2), "level": done})
                at += way * deep
            else:
                aside = way * (1j if turn == "half_left" else -1j) * (width + gap)
                stops.append({"mid": at + way * deep / 2 + aside / 2, "way": way, "half": (deep / 2, width + gap / 2), "level": done})
                at += aside
        way *= HEADINGS[turn]


def stair_points(risers, height, going, width, landings=()):
    """Points to stand on: nine on every tread and every landing ({"x", "y", "z", "tread": its riser, "flight"})."""
    flights, stops, _, _ = stair_path(risers, going, width, landings)
    out = []
    for i, f in enumerate(flights):
        for k in range(1, f["risers"]):
            for x in ((k - 1) * going + 1.3, (k - 0.5) * going, k * going - 1.7):
                for y in (-0.47 * width, 0.013 * width, 0.46 * width):
                    q = f["from"] + f["way"] * complex(x, y)
                    out.append({"x": q.real, "y": q.imag, "z": (f["first"] + k) * height / risers, "tread": f["first"] + k, "flight": i})
    for i, s in enumerate(stops):
        for a in (-0.93, 0.017, 0.94):
            for b in (-0.95, 0.013, 0.92):
                q = s["mid"] + s["way"] * complex(a * s["half"][0], b * s["half"][1])
                out.append({"x": q.real, "y": q.imag, "z": s["level"] * height / risers, "tread": s["level"], "flight": i})
    return out


def stair_walk(verts, faces, risers, height, going, width, landings=()):
    """Walk a stair with landings (all its parts as one mesh, in the first flight's axes): every tread and landing must be
    at its height, reach its edges, and stop there."""
    r, problems = height / risers, []
    flights, stops, _, _ = stair_path(risers, going, width, landings)

    def top(q, level):  # is there a surface at this height here?
        return bool(np.any(np.abs(vertical_hits(verts, faces, q.real, q.imag) - level) <= 1))
    for f in flights:
        for k in range(1, f["risers"]):
            z, on = (f["first"] + k) * r, lambda x, y, f=f: f["from"] + f["way"] * complex(x, y)
            inside = [on(x, y) for x in ((k - 1) * going + 2, k * going - 2) for y in (3.1 - width / 2, 0.013 * width, width / 2 - 2.9)]
            beyond = [on((k - 1) * going - 2, 0.017 * width), on(k * going + 2, 0.017 * width),
                      on((k - 0.5) * going, -width / 2 - 2), on((k - 0.5) * going, width / 2 + 2)]
            if not all(top(q, z) for q in inside):
                problems.append(f"step {f['first'] + k} is not a full {going:.0f} x {width:.0f} mm tread {z:.0f} mm up")
            elif any(top(q, z) for q in beyond):
                problems.append(f"step {f['first'] + k} is larger than {going:.0f} x {width:.0f} mm")
    for i, s in enumerate(stops, 1):
        (a, b), z = s["half"], s["level"] * r
        on = lambda x, y, s=s: s["mid"] + s["way"] * complex(x, y)  # noqa: E731
        if not all(top(on(x, y), z) for x in (2.3 - a, 0.013 * a, a - 2.1) for y in (2.7 - b, 0.017 * b, b - 2.4)):
            problems.append(f"landing {i} is not a full {2 * a:.0f} x {2 * b:.0f} mm floor {z:.0f} mm up")
        elif any(top(q, z) for q in (on(a + 2, 0.31 * b), on(0.29 * a, b + 2), on(0.29 * a, -b - 2))):
            problems.append(f"landing {i} is larger than {2 * a:.0f} x {2 * b:.0f} mm")
    if abs(verts[:, 2].max() - (height - r)) > 1:
        problems.append(f"the last step is {verts[:, 2].max():.0f} mm up, expected {height - r:.0f}")
    return {"problems": problems[:6], "riser_mm": round(r, 1), "going_mm": round(going, 1),
            "steps": risers - len(flights), "flights": len(flights)}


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
    """headroom_at for one straight flight in its own axes."""
    return headroom_at(stair_points(risers, height, going, width), others)


def headroom_at(points, others):
    """Least clear height over the treads under any other element ({name: (verts, faces)} in the same axes as the points).
    0 when a tread is inside something. min_mm is None with nothing overhead."""
    best = {"min_mm": None, "over": None, "tread": None, "by_tread": {}}
    for p in points:
        x, y, z, k = p["x"], p["y"], p["z"], p["tread"]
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


def _roof_height(shape, length, width, slope, ridge, low_side, wings):
    """Height of the underside over (x, y), and whether it is over the building, from distances to rectangles: a hip
    roof rises with the distance to the nearest wall, a gable roof with the distance to the nearest eaves, and where a
    wing meets the main roof the higher one shows."""
    def main(x, y):
        if shape == "gable":  # height follows the distance to the nearest eaves
            return min(y, width - y) if (ridge or ("x" if length >= width else "y")) == "x" else min(x, length - x)
        if shape == "hip":
            return min(x, length - x, y, width - y)
        return {"-y": y, "+y": width - y, "-x": x, "+x": length - x}[low_side or "-y"]
    rects = [(0.0, 0.0, length, width, main)]
    for w in wings:
        a, b, n, side = w["offset"], w["offset"] + w["width"], w["length"], w["side"]
        x0, x1 = (a, b) if side[1] == "y" else ((-n, 0.0) if side == "-x" else (length, length + n))
        y0, y1 = (a, b) if side[1] == "x" else ((-n, 0.0) if side == "-y" else (width, width + n))
        def wing(x, y, x0=x0, x1=x1, y0=y0, y1=y1, side=side):
            across = min(x - x0, x1 - x) if side[1] == "y" else min(y - y0, y1 - y)
            end = {"-x": x - x0, "+x": x1 - x, "-y": y - y0, "+y": y1 - y}[side]
            return min(across, end) if shape == "hip" else across
        rects.append((x0, y0, x1, y1, wing))

    def height(x, y):
        best = main(x, y) if 0 <= x <= length and 0 <= y <= width else None
        for w, (x0, y0, x1, y1, wing) in zip(wings, rects[1:]):
            half = w["width"] / 2  # a wing's roof runs on into the main roof as far as its ridge
            grown = {"-x": (x0, y0, x1 + half, y1), "+x": (x0 - half, y0, x1, y1), "-y": (x0, y0, x1, y1 + half),
                     "+y": (x0, y0 - half, x1, y1)}[w["side"]]
            if grown[0] <= x <= grown[2] and grown[1] <= y <= grown[3]:
                best = wing(x, y) if best is None else max(best, wing(x, y))
        return None if best is None else slope * best
    return rects, height


def roof(verts, faces, shape, length, width, pitch, thickness, overhang, ridge=None, low_side=None, wings=(), skip=None):
    """Measure a whole roof in its own axes (without the places where skip(x, y)): the main part's outer wall faces run from (0, 0) to (length, width), z from
    the wall tops. Every point over the building must be under exactly one slab, at the height the pitch gives."""
    slope = math.tan(math.radians(pitch))
    rects, height = _roof_height(shape, length, width, slope, ridge, low_side, wings)
    bare, double, off, thick, worst, points = 0, 0, 0, [], (0.0, 0, 0), 0
    n = 11
    for x0, y0, x1, y1, _ in rects:
        for i in range(n):
            for j in range(n):
                x, y = x0 + (i + 0.4137) / n * (x1 - x0), y0 + (j + 0.5719) / n * (y1 - y0)  # off every ridge, hip and mid line
                if skip and skip(x, y):
                    continue
                z, points = vertical_hits(verts, faces, x, y), points + 1
                if len(z) < 2:
                    bare += 1
                    continue
                double += len(z) > 2
                err = float(z[0] - height(x, y))
                off += abs(err) > 2
                worst = max(worst, (abs(err), round(x), round(y)))
                thick.append(float(z[1] - z[0]) * math.cos(math.radians(pitch)))
    problems = []
    if bare:
        problems.append(f"{bare} of {points} points of the building are not covered by the roof")
    if double:
        problems.append(f"{double} of {points} points are under overlapping roof slabs")
    if off:
        problems.append(f"the underside is up to {worst[0]:.0f} mm off at ({worst[1]}, {worst[2]}): wrong pitch, shape or height")
    if thick and max(abs(t - thickness) for t in thick) > 1:
        problems.append(f"the slabs are {np.median(thick):.0f} mm thick, expected {thickness:.0f}")
    lo, hi = verts.min(0), verts.max(0)
    out = [min(r[0] for r in rects) - lo[0], min(r[1] for r in rects) - lo[1],
           hi[0] - max(r[2] for r in rects), hi[1] - max(r[3] for r in rects)]
    if max(abs(o - overhang) for o in out) > 1:
        problems.append(f"the overhang is {min(out):.0f}-{max(out):.0f} mm, expected {overhang:.0f}")
    if wings:  # the inner corners too: covered up to the overhang and no further
        wrong = 0
        for x in np.linspace(lo[0] - 60, hi[0] + 60, 41) + 0.37:
            for y in np.linspace(lo[1] - 60, hi[1] + 60, 41) + 0.53:
                gap = min(max(r[0] - x, x - r[2], r[1] - y, y - r[3]) for r in rects) - overhang  # < 0: under the roof
                if abs(gap) > 3:
                    wrong += (len(vertical_hits(verts, faces, x, y)) > 0) != (gap < 0)
        if wrong:
            problems.append(f"the roof's outline is wrong at {wrong} points (walls plus {overhang:.0f} mm of overhang)")
    up = float(np.median(thick)) / math.cos(math.radians(pitch)) if thick else 0.0
    return {"problems": problems, "ridge_mm": round(float(hi[2]) - up, 1), "covered_points": points - bare,
            "thickness_mm": round(float(np.median(thick)), 1) if thick else None}


def rim(verts, faces):
    """Length around the outside of a patch of triangles: the edges that only one of them has."""
    seen = {}
    for tri in faces:
        pts = [tuple(np.round(verts[i], 2)) for i in tri]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            seen[frozenset((a, b))] = seen.get(frozenset((a, b)), 0) + 1
    return sum(float(np.linalg.norm(np.subtract(*map(np.array, e)))) for e, n in seen.items() if n == 1 and len(e) == 2)


def circle(start, through, end):
    """Centre, radius and signed angle (radians, positive = anticlockwise) of the arc through three points, from the two
    equations "as far from the first point as from the others"."""
    p, q, r = (np.array(v, float) for v in (start, through, end))
    c = np.linalg.solve(2 * np.array([q - p, r - p]), [q @ q - p @ p, r @ r - p @ p])
    first = complex(*(p - c))
    to = lambda v: float(np.angle(complex(*(v - c)) / first)) % (2 * math.pi)  # noqa: E731
    turn = to(r) if to(q) < to(r) else to(r) - 2 * math.pi
    return c, float(np.linalg.norm(p - c)), turn


def curved_wall(verts, start, through, end, thickness, height, align="center"):
    """Measure a curved wall (world XY, z from its base). Only its outer corners and faces count, so openings don't matter."""
    c, radius, turn = circle(start, through, end)
    grow = {"center": 0.5, "left": 0.0, "right": 1.0}[align]  # share of the thickness on the right of its line
    if turn < 0:  # turning right, the centre is on the right
        grow = 1 - grow
    want = (radius - (1 - grow) * thickness, radius + grow * thickness)
    rel = verts[:, :2] - c
    far, first = np.hypot(*rel.T), complex(*(np.array(start, float) - c))
    ang = np.angle((rel[:, 0] + 1j * rel[:, 1]) / first * np.exp(-0.5j * turn)) + turn / 2  # measured from the arc's middle
    got_turn = (float(ang.min()), float(ang.max()))
    want_turn = (min(0.0, turn), max(0.0, turn))
    problems = []
    if abs(far.min() - want[0]) > 1.5 or abs(far.max() - want[1]) > 1.5:
        problems.append(f"its faces have radii {far.min():.0f} and {far.max():.0f} mm, expected {want[0]:.0f} and {want[1]:.0f}")
    if max(abs(g - w) for g, w in zip(got_turn, want_turn)) * radius > 1.5:
        problems.append(f"it runs from {math.degrees(got_turn[0]):.1f} to {math.degrees(got_turn[1]):.1f} degrees of its circle, "
                        f"expected {math.degrees(want_turn[0]):.1f} to {math.degrees(want_turn[1]):.1f}")
    if abs(verts[:, 2].min()) > 1 or abs(verts[:, 2].max() - height) > 1:
        problems.append(f"it stands from {verts[:, 2].min():.0f} to {verts[:, 2].max():.0f} mm, expected 0 to {height:.0f}")
    return {"problems": problems, "radii_mm": [round(float(far.min()), 1), round(float(far.max()), 1)],
            "turn_deg": round(math.degrees(turn), 2), "length_mm": round(abs(turn) * sum(want) / 2, 1)}


def curved_openings(verts, faces, start, through, end, thickness, height, align, openings):
    """Is the wall open exactly where the job put each opening (offset along its line, width, sill, height)? Looks straight
    down through the middle of its thickness (world XY, z from the wall's base)."""
    c, radius, turn = circle(start, through, end)
    way, first = np.sign(turn), complex(*(np.array(start, float) - c))
    left = {"center": 0.0, "left": thickness / 2, "right": -thickness / 2}[align]  # its middle, left of its line
    middle, problems = radius - way * left, []
    for o in openings:
        centre = way * (o["offset"] + o["width"] / 2) / radius
        def solid(aside, z, centre=centre):  # aside: along the opening's own straight width, from its middle
            q = first / abs(first) * complex(middle, way * aside) * np.exp(1j * centre) + complex(*c)
            return bool(np.sum(vertical_hits(verts, faces, q.real, q.imag) > z) % 2)
        half, lo, hi = o["width"] / 2, o["sill"], o["sill"] + o["height"]
        inside = [(a, z) for a in (-half + 3, 0.017 * half, half - 3) for z in (lo + 3, (lo + hi) / 2, hi - 3)]
        around = [(a, z) for a, z in ((0.021 * half, lo - 3), (0.021 * half, hi + 3)) if 0 < z < height]
        for edge, a in ((o["offset"], -half - 3), (radius * abs(turn) - o["offset"] - o["width"], half + 3)):
            if edge > 10:
                around.append((a, (lo + hi) / 2))
        if any(solid(*p) for p in inside) or not all(solid(*p) for p in around):
            problems.append(f"the wall is not open exactly where {o['name']!r} goes ({o['offset']:.0f} mm along it, "
                            f"{o['width']:.0f} x {o['height']:.0f} mm)")
    return problems
