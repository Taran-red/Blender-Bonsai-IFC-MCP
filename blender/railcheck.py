"""The verifier's own measuring of railings, from meshes (mm). It shares no code with railings.py: it walks along where the
job puts each railing, looks straight down for the height of its rail and straight along it for the spaces it leaves.
"""
import numpy as np

from elementcheck import stair_path, vertical_hits

INSIDE = 50.0  # a stair's railing runs this far inside the stair's side


def _zone(verts, faces, zone, height, gap, most):
    """Measure along one straight stretch. zone: `a` (its start), `way` (both complex), `long`, `up` (floor or nose height at
    its start), `slope`, `treads` ([(from, to, up)]: what everything stands on; up None: the slope itself), `what`. most: how far the rail may be over
    `height` (a landing's rail climbs to meet the next flight)."""
    q = (verts[:, 0] + 1j * verts[:, 1] - zone["a"]) / zone["way"]
    v = np.stack([q.real, q.imag, verts[:, 2] - zone["up"] - zone["slope"] * q.real], 1)  # up: over the floor or the noses
    long, what, problems = zone["long"], zone["what"], []
    tops = []
    for u in np.linspace(0, long, 25)[1:-1] + 0.37:
        z = vertical_hits(v, faces, u, 0.31)
        z = z[z < height + most + 400]
        if not len(z):
            return [f"there is no railing along {what} (nothing {u:.0f} mm along it)"], [], long, 0.0
        tops.append(float(z[-1]))
    spots = np.linspace(0, long, 25)[1:-1]
    rail = (spots > 30) & (spots < long - 30)  # between its corner posts, which may be higher
    along, high = spots[rail], (tops + zone["slope"] * spots)[rail]
    run = float(np.hypot(np.diff(along), np.diff(high)).sum()) * long / (along[-1] - along[0]) if len(along) > 1 else long
    if min(tops) < height - 2 or max(tops) > height + most + 2:
        wrong = min(tops) if min(tops) < height - 2 else max(tops)
        problems.append(f"the rail is {wrong:.0f} mm above {what}, expected {height:.0f}")
    x = vertical_hits(v[:, [1, 2, 0]], faces, 0.31, height / 2)  # the same look, along the railing at half its height
    at, widest = 0.0, 0.0
    for a, b in zip(x[::2], x[1::2]):
        if b > 0 and a < long:
            widest, at = max(widest, a - at), max(at, b)
    widest = float(max(widest, long - at))
    if widest > gap + 1:
        problems.append(f"the gap between balusters along {what} is up to {widest:.0f} mm, at most {gap:.0f} asked")
    for lo, hi, up in zone["treads"]:
        for u in np.arange(lo + 5.3, min(hi, long), 12.5):
            z = vertical_hits(v, faces, u, 0.31)
            if len(z) and z[0] < height - 60:  # below the rail: a post or a baluster
                off = z[0] if up is None else z[0] + zone["slope"] * u - up  # None: it stands on the slope itself
                if abs(off) > 1.5:
                    problems.append(f"a post or baluster doesn't stand on {what}: it ends {off:.0f} mm from the tread or floor under it")
                    return problems, tops, widest, run
    return problems, tops, widest, run


def _measure(verts, faces, zones, height, gap):
    problems, exact, widest, total = [], [], 0.0, 0.0
    for zone in zones:
        if zone["long"] < 1:
            continue
        found, tops, most, run = _zone(verts, faces, zone, height, gap, zone["most"])
        problems += found
        widest, total = max(widest, most), total + run
        if zone["exact"]:
            exact += tops
    return {"problems": problems[:6], "height_mm": round(float(np.median(exact)), 1) if exact else None,
            "widest_gap_mm": round(widest, 1), "length_mm": round(total)}


def stair_zones(risers, height, going, width, landings, side):
    """Where a railing beside a stair goes: along each flight, and around the open edges of each landing."""
    flights, stops, _, _ = stair_path(risers, going, width, landings)
    r, s = height / risers, 1j if side == "left" else -1j
    aside, zones = s * (width / 2 - INSIDE), []
    for i, f in enumerate(flights):
        up, n = f["first"] * r, f["risers"]
        zones.append({"a": f["from"] + f["way"] * aside, "way": f["way"], "long": (n - 1) * going, "up": up + r, "slope": r / going,
                      "treads": [((k - 1) * going, k * going, k * r - r) for k in range(1, n)], "most": 34.0, "exact": True,
                      "what": f"flight {i + 1}" if landings else "the stair"})
        if i == len(flights) - 1:
            break
        g, stop = flights[i + 1], stops[i]
        way, turned = f["way"], g["way"] / f["way"]
        enters, leaves = f["from"] + way * (aside + (n - 1) * going), g["from"] + g["way"] * aside
        if abs(turned - 1) < 1e-6:
            corners = [enters, leaves]
        else:
            across = ((g["from"] - f["from"]) / way).imag
            deep = INSIDE if (across > 0) == (side == "left") else 2 * stop["half"][0] - INSIDE
            corners = [enters, enters + way * deep] + ([leaves + way * deep] if abs(turned + 1) < 1e-6 else []) + [leaves]
        for a, b in zip(corners, corners[1:]):
            if abs(b - a) > 1:
                zones.append({"a": a, "way": (b - a) / abs(b - a), "long": abs(b - a), "up": stop["level"] * r, "slope": 0.0,
                              "treads": [(0.0, abs(b - a), 0.0)], "most": r + 34.0, "exact": False, "what": f"landing {i + 1}"})
    return zones


def on_stair(verts, faces, risers, height, going, width, landings, side, rail, gap):
    """Measure a railing beside a stair, in the first flight's axes. rail: its height over the steps' noses and the landings."""
    return _measure(verts, faces, stair_zones(risers, height, going, width, landings, side), rail, gap)


def along_path(verts, faces, path, closed, rail, gap):
    """Measure a railing along a path (its middle line) on a level floor; z from that floor."""
    pts = [complex(*p) for p in path]
    zones = [{"a": a, "way": (b - a) / abs(b - a), "long": abs(b - a), "up": 0.0, "slope": 0.0, "treads": [(0.0, abs(b - a), 0.0)],
              "most": 0.0, "exact": True, "what": f"side {i}"}
             for i, (a, b) in enumerate(zip(pts, pts[1:] + (pts[:1] if closed else [])), 1) if abs(b - a) > 1]
    return _measure(verts, faces, zones, rail, gap)


def unsupported(verts, faces, others):
    """Posts and balusters of a level railing with nothing under them: their middles on plan. others: {name: (verts, faces)}."""
    foot = verts[:, 2].min()
    feet = []
    for tri in faces[np.all(np.abs(verts[faces][:, :, 2] - foot) < 1, axis=1)]:  # undersides, put together by shared corners
        corners = {tuple(np.round(p, 1)) for p in verts[tri][:, :2]}
        joined = [f for f in feet if f & corners]
        feet = [f for f in feet if not f & corners] + [corners.union(*joined)]
    out = []
    for corners in map(list, feet):
        x, y = (np.min(corners, axis=0) + np.max(corners, axis=0)) / 2
        for m in others.values():
            lo, hi = m[0].min(0), m[0].max(0)
            if lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1] and np.any(np.abs(vertical_hits(*m, x, y) - foot) <= 5):
                break
        else:
            out.append((round(float(x)), round(float(y))))
    return sorted(out)
