"""The verifier's own measuring of pipe runs, from the finished mesh: where each piece is open, which pieces meet, whether an end
sits on its nozzle, the sizes of pipes and bends, and pipes.csv read back. Also the free space asked for around equipment.
Plain numpy; it has its own tables and shares nothing with the generator (piping.py)."""
import csv
import math
import re

import numpy as np

PIPES = {15: (21.3, 2.0), 20: (26.9, 2.3), 25: (33.7, 2.6), 32: (42.4, 2.6), 40: (48.3, 2.6), 50: (60.3, 2.9), 65: (76.1, 2.9),
         80: (88.9, 3.2), 100: (114.3, 3.6), 125: (139.7, 4.0), 150: (168.3, 4.5), 200: (219.1, 6.3), 250: (273.0, 6.3), 300: (323.9, 7.1)}
BENDS = {15: 38, 20: 38, 25: 38, 32: 48, 40: 57, 50: 76, 65: 95, 80: 114, 100: 152, 125: 190, 150: 229, 200: 305, 250: 381, 300: 457}
REDUCERS = {20: 38, 25: 51, 32: 51, 40: 64, 50: 76, 65: 89, 80: 89, 100: 102, 125: 127, 150: 140, 200: 152, 250: 178, 300: 203}  # by the larger end
FACES = {  # flanges: (outside diameter, bolt circle, bolts)
    "PN16": {15: (95, 65, 4), 20: (105, 75, 4), 25: (115, 85, 4), 32: (140, 100, 4), 40: (150, 110, 4), 50: (165, 125, 4), 65: (185, 145, 8),
             80: (200, 160, 8), 100: (220, 180, 8), 125: (250, 210, 8), 150: (285, 240, 8), 200: (340, 295, 12), 250: (405, 355, 12),
             300: (460, 410, 12)},
    "CLASS150": {15: (90, 60.3, 4), 20: (100, 69.9, 4), 25: (110, 79.4, 4), 32: (115, 88.9, 4), 40: (125, 98.4, 4), 50: (150, 120.7, 4),
                 65: (180, 139.7, 4), 80: (190, 152.4, 4), 100: (230, 190.5, 8), 125: (255, 215.9, 8), 150: (280, 241.3, 8),
                 200: (345, 298.5, 8), 250: (405, 362, 12), 300: (485, 431.8, 12)}}
VALVES = {"PN16": {"gate": (115, 120, 125, 130, 140, 150, 170, 180, 190, 200, 210, 230, 250, 270),  # length over the flanges, DN15 to DN300
                   "globe": (130, 150, 160, 180, 200, 230, 290, 310, 350, 400, 480, 600, 730, 850),
                   "check": (130, 150, 160, 180, 200, 230, 290, 310, 350, 400, 480, 600, 730, 850),
                   "ball": (115, 120, 125, 130, 140, 150, 170, 180, 190, 325, 350, 400, 450, 500)},
          "CLASS150": {"gate": (108, 117, 127, 140, 165, 178, 190, 203, 229, 254, 267, 292, 330, 356),
                       "globe": (108, 117, 127, 140, 165, 203, 216, 241, 292, 356, 406, 495, 622, 698),
                       "check": (108, 117, 127, 140, 165, 203, 216, 241, 292, 330, 356, 495, 622, 698),
                       "ball": (108, 117, 127, 140, 165, 178, 190, 203, 229, None, 267, 292, 330, 356)}}
VALVES = {s: {k: dict(zip(PIPES, row)) for k, row in kinds.items()} for s, kinds in VALVES.items()}
USES = {"gate": "ISOLATING", "globe": "REGULATING", "ball": "ISOLATING", "check": "CHECK"}  # what the model calls each kind
MEET = 1.0  # mm between two ends that are joined, along and across
SQUARE = 0.5  # degrees between their axes
FAR = 100.0  # mm: beyond this an end isn't at that nozzle at all


def expected(name, wall=None):
    """(outside diameter, wall) that a job's pipe size should have."""
    od, usual = PIPES[int(re.sub(r"\D", "", name))]
    return od, usual if wall is None else float(wall)


def _plane_patches(verts, faces):
    """Flat connected patches of a mesh: (unit normal, triangles' corner coordinates)."""
    keys = np.round(verts * 200).astype(np.int64)
    _, idx = np.unique(keys, axis=0, return_inverse=True)
    tri = verts[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(n, axis=1)
    ok = a > 1e-9
    tri, n, ids = tri[ok], n[ok] / a[ok, None], idx.ravel()[faces[ok]]
    if len(tri) and np.einsum("ij,ij->", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])) < 0:
        n = -n
    d = np.einsum("ij,ij->i", n, tri.mean(1))
    order = {}
    for i in range(len(tri)):
        order.setdefault((*np.round(n[i] * 500).astype(int), int(round(d[i] * 5))), []).append(i)
    for members in order.values():
        if len(members) < 16:
            continue
        up = {}

        def root(x):
            while up.setdefault(x, x) != x:
                up[x] = up[up[x]]
                x = up[x]
            return x
        for i in members:
            r = root(ids[i][0])
            up[root(ids[i][1])] = r
            up[root(ids[i][2])] = r
        parts = {}
        for i in members:
            parts.setdefault(root(ids[i][0]), []).append(i)
        for part in parts.values():
            yield n[part].mean(0) / np.linalg.norm(n[part].mean(0)), tri[part]


def mouths(verts, faces):
    """Every place a piece is open: {"at", "facing" (outwards), "od", "bore", "bolts": (circle, count) or None,
    "hole": the way to one of the bolt holes}."""
    found, whole = [], np.asarray(verts, float)[np.asarray(faces, int)]
    names = np.array([hash(c) for c in map(tuple, np.round(whole.reshape(-1, 3) * 200).astype(np.int64))]).reshape(-1, 3)

    def touching(tri):
        mine = [hash(c) for c in set(map(tuple, np.round(tri.reshape(-1, 3) * 200).astype(np.int64)))]
        return np.isin(names, mine).any(1)
    for way, tri in _plane_patches(np.asarray(verts, float), np.asarray(faces, int)):
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
        mid = (tri.mean(1) * area[:, None]).sum(0) / area.sum()
        corners = tri.reshape(-1, 3) - mid
        far = np.linalg.norm(corners, axis=1)
        out, inner = far.max(), far.min()
        slack = max(0.05, 0.004 * out)
        if inner < 1 or out - inner < 3 * slack / 2:
            continue
        between = corners[(far < out - slack) & (far > inner + slack)]
        bolts, taken, hole_way = None, 0.0, None
        if len(between):
            r = np.linalg.norm(between, axis=1)
            u = corners[far.argmax()] / out
            angle = np.sort(np.arctan2(between @ np.cross(way, u), between @ u))
            gaps = np.diff(np.append(angle, angle[0] + 2 * math.pi))
            hole = np.ptp(r)
            wide = np.flatnonzero(gaps > hole / r.mean() * 0.4)
            count = len(wide)
            if count < 3:
                continue
            first = angle[wide[0] + 1:wide[1] + 1]
            turn = (first[0] + first[-1]) / 2
            hole_way = u * math.cos(turn) + np.cross(way, u) * math.sin(turn)
            bolts, taken = (float(r.max() + r.min()), count), count * math.pi / 4 * hole ** 2
        ring = math.pi * (out ** 2 - inner ** 2) - taken
        if abs(area.sum() - ring) > 0.03 * ring + 2:
            continue  # not a round ring
        # Does anything that touches its rim or its bore stand out in front of it: a shaft, a raised face, the side of a hole?
        beside = whole[touching(tri)].reshape(-1, 3) - mid
        front = beside[beside @ way > 0.05]
        across = np.linalg.norm(front - (front @ way)[:, None] * way, axis=1)
        if np.any(across > out - slack):
            continue  # at the bottom of a hole
        found.append({"shut": len(front) > 0, "at": mid, "facing": way, "od": 2 * float(out), "bore": 2 * float(inner), "bolts": bolts, "hole": hole_way})
    for m in found:  # a raised face: the flange's size and bolt holes are on the face just behind it
        for o in found:
            step = (m["at"] - o["at"]) @ m["facing"]
            if o["bolts"] and not m["bolts"] and 0.05 < step < 10 and o["facing"] @ m["facing"] > 0.9999 and o["od"] > m["od"] \
                    and np.linalg.norm(np.cross(o["at"] - m["at"], m["facing"])) < 1:
                m.update(od=o["od"], bolts=o["bolts"], hole=o["hole"])
    found = [m for m in found if not m.pop("shut")]
    return [m for m in found if not any(  # the back of a flange faces like the end of its neck: keep the outermost
        o["facing"] @ m["facing"] > 0.9999 and (o["at"] - m["at"]) @ m["facing"] > 0.05
        and np.linalg.norm(np.cross(o["at"] - m["at"], m["facing"])) < 1 for o in found)]


def _apart(a, b):
    """(gap along b's axis, distance across it, angle in degrees) between two mouths that should face each other."""
    step = a["at"] - b["at"]
    along = float(step @ b["facing"])
    return along, float(np.linalg.norm(step - along * b["facing"])), math.degrees(math.acos(max(-1.0, min(1.0, float(-a["facing"] @ b["facing"])))))


def joints(open_at):
    """{piece: its mouths} -> ([(piece, piece) that meet], [(piece, mouth) left open])."""
    ends = [(k, m) for k, ms in open_at.items() for m in ms]
    pairs, used = [], set()
    for i, (k, m) in enumerate(ends):
        for j in range(i + 1, len(ends)):
            q, o = ends[j]
            if q == k or i in used or j in used or abs(m["od"] - o["od"]) > 1 or abs(m["bore"] - o["bore"]) > 1:
                continue
            along, across, angle = _apart(m, o)
            if abs(along) <= MEET and across <= MEET and angle <= SQUARE:
                pairs.append((k, q))
                used |= {i, j}
    return pairs, [e for i, e in enumerate(ends) if i not in used]


def meets(end, nozzles):
    """Does this open end sit on one of the equipment's own? Judged against the nearest one that faces it."""
    near = [(float(np.linalg.norm(end["at"] - n["at"])), i) for i, n in enumerate(nozzles) if n["facing"] @ end["facing"] < -0.7]
    if not near or min(near)[0] > FAR:
        return {"problems": [f"no open end of the equipment faces it within {FAR:.0f} mm"]}
    n = nozzles[min(near)[1]]
    along, across, angle = _apart(end, n)
    problems = []
    if abs(along) > MEET:
        problems.append(f"it stops {abs(along):.1f} mm short of the nozzle" if along > 0 else f"it runs {abs(along):.1f} mm into the nozzle")
    if across > MEET:
        problems.append(f"it is {across:.1f} mm off the nozzle's centre")
    if angle > SQUARE:
        problems.append(f"it is {angle:.1f} degrees off the nozzle's axis")
    if n["bolts"] and end["bolts"]:
        (mine, a), (its, b) = end["bolts"], n["bolts"]
        if abs(mine - its) > 2 or a != b:
            problems.append(f"the flanges don't bolt together: {a} holes on a {mine:.0f} mm bolt circle against {b} on {its:.0f} mm")
        elif end["hole"] is not None:
            turn = math.degrees(math.atan2(np.cross(end["hole"], n["hole"]) @ n["facing"], end["hole"] @ n["hole"])) % (360 / a)
            turn = min(turn, 360 / a - turn)
            if turn > 1:
                problems.append(f"the flanges' bolt holes don't line up: turned by {turn:.0f} degrees")
        how = "bolted"
    elif n["bolts"] or end["bolts"]:
        problems.append("only one of the two ends has a flange")
        how = "nothing"
    else:
        if abs(n["od"] - end["od"]) > max(1.5, 0.015 * end["od"]):
            problems.append(f"the nozzle is {n['od']:.1f} mm across, the pipe {end['od']:.1f} mm")
        how = "welded"
    return {"joined": how, "gap_mm": round(abs(along), 2), "off_centre_mm": round(across, 2), "off_axis_deg": round(angle, 2), "problems": problems}


def _volume(verts, faces):
    a, b, c = (verts[faces[:, i]] - verts.mean(0) for i in range(3))
    return abs(float(np.einsum("ij,ij->", a, np.cross(b, c)))) / 6


def _bore(open_at, od, wall):
    problems = []
    for m in open_at:
        if abs(m["od"] - od) > 0.5 + 0.003 * od:
            problems.append(f"is {m['od']:.1f} mm across, expected {od:g}")
        elif abs((m["od"] - m["bore"]) / 2 - wall) > 0.3:
            problems.append(f"has a wall of {(m['od'] - m['bore']) / 2:.1f} mm, expected {wall:g}")
    return problems[:1]


def straight(verts, faces, od, wall):
    """A straight pipe: its length and its size at both ends and (from its volume) in between."""
    verts, open_at = np.asarray(verts, float), mouths(verts, faces)
    if len(open_at) != 2 or open_at[0]["facing"] @ open_at[1]["facing"] > -0.99999:
        return {"length_mm": 0.0, "problems": [f"isn't a straight pipe open at both ends ({len(open_at)} open ends)"]}
    long = float(np.linalg.norm(open_at[1]["at"] - open_at[0]["at"]))
    problems = _bore(open_at, od, wall)
    want = math.pi * (od - wall) * wall * long
    got = _volume(verts, np.asarray(faces))
    if not problems and abs(got - want) > 0.03 * want + 100:
        problems.append(f"holds {got / want * 100:.0f} % of the steel it should")
    return {"length_mm": round(long, 1), "problems": problems}


def bend(verts, faces, od, wall):
    """A bend: its angle and centre line radius, from where its two ends are and which way they face."""
    verts, open_at = np.asarray(verts, float), mouths(verts, faces)
    if len(open_at) != 2:
        return {"angle": 0.0, "radius_mm": 0.0, "problems": [f"isn't a bend open at both ends ({len(open_at)} open ends)"]}
    a, b = open_at
    angle = math.acos(max(-1.0, min(1.0, float(-a["facing"] @ b["facing"]))))
    radius = float(np.linalg.norm(a["at"] - b["at"])) / 2 / max(math.sin(angle / 2), 1e-9)
    problems = _bore(open_at, od, wall)
    want = math.pi * (od - wall) * wall * radius * angle
    got = _volume(verts, np.asarray(faces))
    if not problems and abs(got - want) > 0.04 * want + 100:
        problems.append(f"holds {got / want * 100:.0f} % of the steel it should")
    return {"angle": round(math.degrees(angle), 2), "radius_mm": round(radius, 1), "problems": problems}


def reducer(verts, faces, walls=None):
    """A reducer, from its two ends: the sizes it joins (the larger first), its length, and whether they share an axis or a level top or
    bottom. walls: {DN: wall} where the job gives one."""
    open_at = sorted(mouths(verts, faces), key=lambda m: -m["od"])
    if len(open_at) != 2 or open_at[0]["facing"] @ open_at[1]["facing"] > -0.99999:
        return {"sizes": [], "style": None, "problems": [f"isn't a reducer open at both ends ({len(open_at)} open ends)"]}
    problems, dns = [], []
    for m in open_at:
        dn = next((d for d, (od, _) in PIPES.items() if abs(od - m["od"]) <= 0.5 + 0.003 * od), None)
        if dn is None:
            problems.append(f"is open {m['od']:.1f} mm wide, which is no pipe size")
            continue
        dns.append(dn)
        problems += _bore([m], PIPES[dn][0], (walls or {}).get(dn, PIPES[dn][1]))
    big, small = open_at
    step = small["at"] - big["at"]
    long = float(step @ small["facing"])
    aside = step - long * small["facing"]
    off, level = float(np.linalg.norm(aside)), (big["od"] - small["od"]) / 2
    style = None
    if len(dns) == 2 and dns[0] == dns[1]:
        problems.append("has the same size at both ends")
    elif len(dns) == 2:
        if abs(long - REDUCERS[dns[0]]) > 1:
            problems.append(f"is {long:.0f} mm long, expected {REDUCERS[dns[0]]}")
        if off <= 0.5:
            style = "concentric"
        elif abs(off - level) > 0.5:
            problems.append(f"has ends {off:.1f} mm off each other's axis: neither concentric nor flat along one side ({level:.1f} mm)")
        elif abs(aside[2]) < off * 0.999:
            problems.append("has its flat side neither at the top nor at the bottom")
        else:
            style = "eccentric_flat_top" if aside[2] > 0 else "eccentric_flat_bottom"
    cone = lambda a, b: math.pi / 12 * long * (a * a + a * b + b * b)  # noqa: E731
    want, got = cone(big["od"], small["od"]) - cone(big["bore"], small["bore"]), _volume(np.asarray(verts, float), np.asarray(faces))
    if not problems and abs(got - want) > 0.04 * want + 100:
        problems.append(f"holds {got / want * 100:.0f} % of the steel it should")
    return {"sizes": [f"DN{d}" for d in dns], "style": style, "problems": problems}


def flange(verts, faces, od, wall, size):
    """A weld neck flange: its neck fits the pipe, and its face is one of the standards'."""
    open_at = mouths(verts, faces)
    face = [m for m in open_at if m["bolts"]]
    if len(open_at) != 2 or len(face) != 1:
        return {"standard": None, "problems": [f"isn't a flange with one bolted face and one neck ({len(open_at)} open ends, {len(face)} with bolt holes)"]}
    face, neck = face[0], next(m for m in open_at if not m["bolts"])
    problems, (circle, count) = _bore([neck], od, wall), face["bolts"]
    if face["facing"] @ neck["facing"] > -0.99999:
        problems.append("has a neck that isn't square to its face")
    dn = int(re.sub(r"\D", "", size))
    is_a = next((n for n, t in FACES.items() if abs(t[dn][0] - face["od"]) < 1 and abs(t[dn][1] - circle) < 1.5 and t[dn][2] == count), None)
    if is_a is None:
        problems.append(f"is no {size} flange: {face['od']:.0f} mm across, {count} holes on a {circle:.0f} mm circle")
    return {"standard": is_a, "problems": problems}


def valve(verts, faces, od, wall, size, want):
    """A flanged valve: the length over its two faces, their standard and bore, which way its stem points and how high it is.
    want: {"kind", "standard", "stem"} and perhaps "length" and "height"."""
    verts, open_at = np.asarray(verts, float), mouths(verts, faces)
    if len(open_at) != 2 or not all(m["bolts"] for m in open_at) or open_at[0]["facing"] @ open_at[1]["facing"] > -0.99999:
        return {"length_mm": 0.0, "standard": None, "at": verts.mean(0), "way": None, "problems": ["isn't a valve with two bolted faces in line"]}
    a, b = open_at
    way, middle, dn, problems = b["facing"], (a["at"] + b["at"]) / 2, int(re.sub(r"\D", "", size)), []
    long = abs(float((b["at"] - a["at"]) @ way))
    if np.linalg.norm(np.cross(b["at"] - a["at"], way)) > 0.5:
        problems.append("has two faces that don't share an axis")
    is_a = [next((n for n, t in FACES.items() if abs(t[dn][0] - m["od"]) < 1 and abs(t[dn][1] - m["bolts"][0]) < 1.5 and t[dn][2] == m["bolts"][1]), None)
            for m in open_at]
    if None in is_a:
        m = open_at[is_a.index(None)]
        problems.append(f"is no {size} flange: {m['od']:.0f} mm across, {m['bolts'][1]} holes on a {m['bolts'][0]:.0f} mm circle")
    elif set(is_a) != {want["standard"]}:
        problems.append(f"has {' and '.join(sorted(set(is_a)))} flanges, expected {want['standard']}")
    if any(abs(m["bore"] - (od - 2 * wall)) > 0.6 for m in open_at):
        problems.append(f"has a bore of {a['bore']:.1f} mm, expected {od - 2 * wall:.1f}")
    expect = want.get("length") or VALVES[want["standard"]][want["kind"]].get(dn)
    if expect and abs(long - expect) > 1:
        problems.append(f"is {long:.0f} mm long, expected {expect:g} for a {want['kind']} valve")
    stem = np.asarray(want["stem"], float)
    reach = lambda d: float(((verts - middle) @ d).max())  # noqa: E731
    high, side = reach(stem), np.cross(way, stem)
    if high < 1.02 * max(reach(-stem), reach(side), reach(-side)):
        problems.append("has its stem pointing another way than the job says")
    elif want.get("height") and abs(high - want["height"]) > 1:
        problems.append(f"is {high:.0f} mm high, expected {want['height']:g}")
    return {"length_mm": round(long, 1), "standard": is_a[0], "at": middle, "way": way, "problems": problems}


def tee(open_at, od, wall):
    """A tee, from its openings: two in line of the pipe's size, one square to them. Also which way the pipe runs through."""
    if len(open_at) != 3:
        return {"way": None, "problems": [f"isn't open three ways ({len(open_at)} open ends)"]}
    for i in range(3):
        a, b = (open_at[k] for k in range(3) if k != i)
        c = open_at[i]
        if a["facing"] @ b["facing"] < -0.99999:
            problems = _bore([a, b], od, wall)
            if abs(a["facing"] @ c["facing"]) > 0.01:
                problems.append("has a branch that isn't square to it")
            return {"way": a["facing"], "branch": c, "problems": problems}
    return {"way": None, "problems": ["has no two ends in line"]}


def away(point, ends):
    """How far a point is from the line between two ends."""
    a, b = ends
    t = np.clip((point - a) @ (b - a) / max(float((b - a) @ (b - a)), 1e-9), 0, 1)
    return float(np.linalg.norm(a + t * (b - a) - point))


def odd_bends(angles):
    """The bends' angles that no standard fitting has (45 or 90 degrees): those are cut from a bigger one."""
    return [f"{a:g}" for a in sorted({round(a, 1) for a in angles}) if min(abs(a - 45), abs(a - 90)) > 0.15]


def _corner(open_at, i, to, radius, slope):
    """Does a leg this steep to axis i (1: along it, 0.707: at 45 degrees) turn in a bend whose corner is at `to` on that axis?"""
    for o in open_at:
        if abs(abs(o["facing"][i]) - slope) > 0.002:
            continue
        spot = o["at"] + o["facing"] * (to - o["at"][i]) / o["facing"][i]  # where its line gets there
        cut = np.linalg.norm(spot - o["at"])
        for p in open_at:
            if abs(np.linalg.norm(spot - p["at"]) - cut) > MEET or np.linalg.norm(np.cross(spot - p["at"], p["facing"])) > MEET:
                continue
            for turn in (float(o["facing"] @ p["facing"]), -float(o["facing"] @ p["facing"])):  # an end may face either way along its leg
                angle = math.acos(max(-1.0, min(1.0, turn)))
                if math.radians(1) < angle < math.radians(91) and abs(radius * math.tan(angle / 2) - cut) <= MEET:
                    return True
    return False


def moves_missed(open_at, moves, radius=0.0):
    """The job's moves that a run doesn't follow: {"x": 700} needs a leg at x = 700 or one along X that turns off there in a bend (of this
    radius), {"at": [x, y, z]} a leg whose line goes through it, {"x": 700, "diagonal": True} a leg at 45 degrees to X that turns there."""
    def there(o, i, to):
        """Is this end at `to`, on a leg that crosses the axis there or as the run's own end, not at a joint the pipe goes on from?"""
        return abs(o["at"][i] - to) <= MEET and (abs(o["facing"][i]) < 0.7 or not any(
            p is not o and np.linalg.norm(p["at"] - o["at"]) <= MEET for p in open_at))

    missed = []
    for m in moves:
        (kind, to), = ((k, v) for k, v in m.items() if k != "diagonal")
        if kind == "at":
            if not any(np.linalg.norm(np.cross(np.asarray(to, float) - o["at"], o["facing"])) <= MEET for o in open_at):
                missed.append("at_mm [" + ", ".join(f"{c:g}" for c in to) + "]")
            continue
        i = "xyz".index(kind)
        if m.get("diagonal"):
            if not _corner(open_at, i, to, radius, math.sqrt(0.5)):
                missed.append(f"{kind}_mm {to:g} on a diagonal")
        elif not any(there(o, i, to) for o in open_at) and not _corner(open_at, i, to, radius, 1.0):
            missed.append(f"{kind}_mm {to:g}")
    return missed


# --- supports

SPANS = {15: 2100, 20: 2100, 25: 2100, 32: 2100, 40: 2700, 50: 3000, 65: 3350, 80: 3650, 100: 4250, 125: 4250, 150: 5150, 200: 5750, 250: 6700, 300: 7000}


def support(verts, faces, straights, od):
    """Which straight (both its ends) a support holds, where along it, whether it goes up from there, and what is wrong with how it meets it."""
    verts = np.asarray(verts, float)
    middle, best = (verts.min(0) + verts.max(0)) / 2, None
    for i, (one, two) in enumerate(np.asarray(straights, float)):
        long = np.linalg.norm(two - one)
        way = (two - one) / long
        along = (verts - one) @ way
        if along.max() < 0 or along.min() > long:
            continue
        off = verts - one - along[:, None] * way
        tri = off[np.asarray(faces)]
        a, b = np.concatenate([tri, tri]).reshape(-1, 3), np.concatenate([tri[:, [1, 2, 0]]] * 2).reshape(-1, 3)
        t = np.clip(-(a * (b - a)).sum(1) / np.maximum(((b - a) ** 2).sum(1), 1e-12), 0, 1)
        close = float(np.linalg.norm(a + t[:, None] * (b - a), axis=1).min())  # nearest edge to the pipe's middle line
        if best is None or abs(close - od / 2) < abs(best[0] - od / 2):
            best = close, i, one + way * ((middle - one) @ way), bool(off[:, 2].max() > od / 2 + 20)
    if best is None or best[0] > 3 * od:
        return {"on": None, "at": None, "over": False, "problems": ["is nowhere near the pipe"]}
    gap = best[0] - od / 2
    return {"on": best[1], "at": best[2], "over": best[3],
            "problems": [] if abs(gap) <= MEET else [f"stops {gap:.0f} mm short of the pipe" if gap > 0 else f"goes {-gap:.0f} mm into the pipe"]}


def way_along(pieces, pairs):
    """A run from one end to the other: {id: (kind, its mouths' middles[, a bend's length])} and which meet -> {"order": [(id, begins at, in,
    out)], "long"}. Risers count for nothing: supports share out the weight of the level pipe."""
    beside = {i: [b if a == i else a for a, b in pairs if i in (a, b) and {a, b} <= set(pieces)] for i in pieces}
    here, came, at, out = next((i for i in pieces if len(beside[i]) < 2), next(iter(pieces))), None, 0.0, []
    while here is not None and here not in [i for i, *_ in out]:
        ends = [np.asarray(m, float) for m in pieces[here][1]]
        if len(ends) == 3:  # a tee: its run is the pair furthest in line
            ends = max(((a, b) for i, a in enumerate(ends) for b in ends[i + 1:]), key=lambda e: np.linalg.norm(e[0] - e[1]))
        nxt = next((i for i in beside[here] if i != came), None)
        if came is not None:
            last = pieces[came][1]
            ends = sorted(ends, key=lambda e: min(np.linalg.norm(e - np.asarray(m, float)) for m in last))
        elif nxt is not None:
            ends = sorted(ends, key=lambda e: -min(np.linalg.norm(e - np.asarray(m, float)) for m in pieces[nxt][1]))
        far = np.linalg.norm(ends[-1] - ends[0])
        long = pieces[here][2] if pieces[here][0] == "bend" else 0.0 if abs(ends[-1][2] - ends[0][2]) > 0.9 * far else float(far)
        out.append((here, at, ends[0], ends[-1]))
        at, came, here = at + long, here, nxt
    return {"order": out, "long": at}


def station(way, piece, at):
    """How far along the run a place on one of its straights is."""
    _, begins, one, _ = next(o for o in way["order"] if o[0] == piece)
    return begins + float(np.linalg.norm(np.asarray(at, float) - one))


def far_apart(at, long, held, spacing):
    """Where a run goes too far without a support: more than the spacing between two, or half of it to an end that nothing holds."""
    at, most = sorted(at), f"{spacing:g}"
    if not at:
        if not any(held):
            return ["no support, and neither end is held"] if long else []
        allowed = spacing if all(held) else spacing / 2
        return [f"{long:.0f} mm from one end to the other with no support, at most {allowed:g}"] if long > allowed + 1 else []
    out = [f"{b - a:.0f} mm between two supports, at most {most}" for a, b in zip(at, at[1:]) if b - a > spacing + 1]
    for gap, which, is_held in ((at[0], "first", held[0]), (long - at[-1], "last", held[1])):
        if gap > (spacing if is_held else spacing / 2) + 1:
            out.append(f"{gap:.0f} mm from the {which} support to the {'held' if is_held else 'open'} end, at most {spacing if is_held else spacing / 2:g}")
    return out


# --- pipes.csv

def read_list(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def list_problems(rows, measured):
    """What pipes.csv says against {line: {"pipes": [mm], "bends": [degrees], "tees": n, "flanges": n,
    "flange_sizes": [size], "reducers": ["concentric DN150 x DN100"], "valves": ["V-1 gate PN16 190 mm DN100"],
    "supports": ["floor"]}} as measured; the last four may be left out."""
    problems = [f"pipes.csv lists {name}, which isn't in the model" for name in sorted({r["Line"] for r in rows} - set(measured))]
    for name, m in measured.items():
        mine = [r for r in rows if r["Line"] == name]
        if not mine:
            problems.append(f"pipes.csv leaves out {name}")
            continue
        said = {"Bend": {}, "Tee": 0, "Flange": 0, "Reducer": [], "Valve": [], "Support": []}
        flanges = []
        cuts, total = [], 0.0
        for r in mine:
            kind = r["Item"].split()[0]
            if kind == "Pipe":
                total += float(r["Quantity"])
                cuts += [float(x) for x in r["Cut lengths (mm)"].split(";")]
            elif kind == "Bend":
                deg = int(r["Item"].split()[1])
                said["Bend"][deg] = said["Bend"].get(deg, 0) + int(r["Quantity"])
            elif kind == "Reducer":
                said["Reducer"] += [f"{r['Item'].split()[1]} {r['Size']}"] * int(r["Quantity"])
            elif kind == "Valve":
                said["Valve"] += [f"{r['Item'].removeprefix('Valve ')} {r['Size']}"] * int(r["Quantity"])
            elif kind == "Support":
                said["Support"] += [r["Item"].split()[1]] * int(r["Quantity"])
            else:
                said[kind] += int(r["Quantity"])
                flanges += [r["Size"]] * int(r["Quantity"]) if kind == "Flange" else []
        real = sorted(m["pipes"])
        if len(cuts) != len(real) or any(abs(a - b) > 1 for a, b in zip(sorted(cuts), real)):
            problems.append(f"{name}: pipes.csv cuts the pipe to {'; '.join(f'{c:.0f}' for c in sorted(cuts))} mm, the model has {'; '.join(f'{c:.0f}' for c in real)}")
        elif abs(total * 1000 - sum(real)) > 2:
            problems.append(f"{name}: pipes.csv says {total:g} m of pipe, the model has {sum(real) / 1000:.3f} m")
        turns = {}
        for b in m["bends"]:
            turns[round(b)] = turns.get(round(b), 0) + 1
        for what, a, b in (("bends", said["Bend"], turns), ("tees", said["Tee"], m["tees"]), ("flanges", said["Flange"], m["flanges"])):
            if a != b:
                problems.append(f"{name}: pipes.csv lists {a} {what}, the model has {b}")
        for what, a, b in (("reducers", said["Reducer"], m.get("reducers", [])), ("sizes of flanges", flanges, m.get("flange_sizes", flanges)),
                           ("valves", said["Valve"], m.get("valves", [])), ("supports", said["Support"], m.get("supports", []))):
            if sorted(a) != sorted(b):
                problems.append(f"{name}: pipes.csv lists the {what} {', '.join(sorted(a)) or 'none'}, the model has {', '.join(sorted(b)) or 'none'}")
    return problems


# --- free space

def _clip(poly, axis, limit, sign):
    out = []
    for p, q in zip(poly, poly[1:] + poly[:1]):
        dp, dq = sign * (p[axis] - limit), sign * (q[axis] - limit)
        if dp <= 0:
            out.append(p)
        if (dp < 0 < dq) or (dq < 0 < dp):
            out.append(p + (q - p) * (dp / (dp - dq)))
    return out


def zones(lo, hi, sides, distance, floor, height):
    """The boxes to keep free beside a bounding box (all in the equipment's own axes): as wide as that side, from just above the floor."""
    out = []
    for side in sides:
        k = "xy".index(side[1])
        a, b = np.array([lo[0], lo[1], floor + 20], float), np.array([hi[0], hi[1], floor + height], float)
        a[k], b[k] = (hi[k], hi[k] + distance) if side[0] == "+" else (lo[k] - distance, lo[k])
        out.append({"side": side, "lo": a, "hi": b})
    return out


def reaches(verts, faces, lo, hi):
    """How much of a box something takes up: the longest side (mm) of the part of its surface inside, 0 for nothing.
    Standing against the box doesn't count."""
    verts, lo, hi = np.asarray(verts, float), np.asarray(lo, float) + 1, np.asarray(hi, float) - 1
    if np.any(hi <= lo) or np.any(verts.min(0) >= hi) or np.any(verts.max(0) <= lo):
        return 0.0
    tri = verts[faces]
    close = tri[np.all(tri.min(1) < hi, 1) & np.all(tri.max(1) > lo, 1)]
    a, b = np.full(3, np.inf), np.full(3, -np.inf)
    for t in close:
        poly = list(t)
        for k in range(3):
            poly = _clip(poly, k, hi[k], 1) if poly else poly
            poly = _clip(poly, k, lo[k], -1) if poly else poly
        if poly:
            a, b = np.minimum(a, np.min(poly, 0)), np.maximum(b, np.max(poly, 0))
    if np.all(np.isfinite(a)):
        return float((b - a).max())
    mid = (lo + hi) / 2 + (0.0137, 0.0211, 0)  # nothing of its surface inside: is the box inside it?
    p, u, w = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    det = u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]
    ok = np.abs(det) > 1e-9
    d = mid - p[ok]
    s = (d[:, 0] * w[ok, 1] - d[:, 1] * w[ok, 0]) / det[ok]
    t = (u[ok, 0] * d[:, 1] - u[ok, 1] * d[:, 0]) / det[ok]
    up = p[ok, 2] + s * u[ok, 2] + t * w[ok, 2]
    hits = (s >= 0) & (t >= 0) & (s + t <= 1) & (up > mid[2])
    return float((hi - lo).max()) if hits.sum() % 2 else 0.0


def hole(verts, straights, od, margin):
    """What is wrong with a hole cut for a pipe (its corners): round, centred on the straight that goes through it, and this much clear
    all round. straights: both ends of each straight pipe of the run."""
    best = None
    for one, two in np.asarray(straights, float):
        way = (two - one) / np.linalg.norm(two - one)
        along = (verts - one) @ way
        if along.max() < 0 or along.min() > np.linalg.norm(two - one):
            continue
        off = verts - one - along[:, None] * way
        middle = np.array([(off @ k).max() + (off @ k).min() for k in np.eye(3)]) / 2
        if best is None or np.linalg.norm(middle) < np.linalg.norm(best[0]):
            best = middle, off, way
    if best is None or np.linalg.norm(best[0]) > od:
        return ["is nowhere near the pipe"]
    middle, off, best_way = best
    if np.linalg.norm(middle) > 1:
        return [f"is {np.linalg.norm(middle):.0f} mm off the pipe's middle"]
    r = np.linalg.norm(off, axis=1)
    side = off[np.argmax(r)] / r.max()
    turn = np.sort(np.arctan2(np.cross(side, off) @ best_way, off @ side))
    if np.ptp(r) > 1 or np.diff([*turn, turn[0] + 2 * np.pi]).max() > 0.6:
        return ["isn't round"]
    return [f"leaves {r.mean() - od / 2:.0f} mm round the pipe, expected {margin:g}"] if abs(r.mean() - od / 2 - margin) > 1 else []
