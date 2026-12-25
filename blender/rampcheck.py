"""The verifier's own measuring of ramps and the railings beside them, from meshes (mm). It shares no code with ramps.py: it
walks the ramp from the job's own numbers and looks straight down through the solid at many points."""
import math

import numpy as np

from elementcheck import vertical_hits
from railcheck import INSIDE, _measure

# The US Access Board's guide to ramps: slope, clear width, rise of one run, landing where it turns, rise without handrails.
STEEPEST, NARROWEST, RUN_RISE, TURNING, UNRAILED = 12.0, 915.0, 762.0, 1525.0, 152.0
RAIL = 75.0  # what a railing takes off the clear width: its middle line's distance from the edge and half its rail


def path(height, width, slope, landings=None, thickness=None, top=0.0):
    """The ramp's runs and level floors in the plane of complex numbers, the first run along +x from 0:
    ([{"from", "way", "long", "up"}], [{"mid", "way", "half" (along, across), "up", "turn", "long", "gap"}], where it ends, its way there)."""
    if landings is None:
        landings = [{"turn": "none"}] * max(0, int(np.ceil(height / 760 - 1e-9)) - 1)
    n = len(landings) + 1
    ups = [0.0] + [float(p.get("up", height * k / n)) for k, p in enumerate(landings, 1)] + [float(height)]
    at, way, runs, floors = 0j, 1 + 0j, [], []
    for k in range(n):
        long = (ups[k + 1] - ups[k]) * slope
        runs.append({"from": at, "way": way, "long": long, "up": ups[k]})
        at += way * long
        if k == n - 1:
            break
        p, up = landings[k], ups[k + 1]
        turn, gap, aside = p["turn"], float(p.get("gap") or 0), 1j if p["turn"].endswith("left") else -1j
        if turn == "none":
            deep = float(p.get("length") or 1525)
            floors.append({"mid": at + way * deep / 2, "way": way, "half": (deep / 2, width / 2)})
            at += way * deep
        elif turn in ("left", "right"):
            deep = float(p.get("length") or (max(width, 1525) if not 1375 < width < 1525 else width + 150))
            floors.append({"mid": at + way * (deep / 2 + aside * (deep - width) / 2), "way": way, "half": (deep / 2, deep / 2)})
            at += way * (deep - width / 2 + aside * (deep - width / 2))
            way *= aside
        else:
            deep = float(p.get("length") or max(width, 1525))
            floors.append({"mid": at + way * (deep / 2 + aside * (width + gap) / 2), "way": way, "half": (deep / 2, width + gap / 2)})
            at += way * aside * (width + gap)
            way = -way
        floors[-1].update(up=up, turn=turn, long=deep, gap=gap)
    if top:
        floors.append({"mid": at + way * top / 2, "way": way, "half": (top / 2, width / 2), "up": float(height), "turn": "top", "long": float(top), "gap": 0.0})
        at += way * top
    return runs, floors, at, way


def points(height, width, slope, landings=None, thickness=None, top=0.0):
    """Points to stand on, along every run and floor ({"x", "y", "z", "tread": which part, counted up the ramp})."""
    runs, floors, _, _ = path(height, width, slope, landings, thickness, top)
    out = []
    for k, r in enumerate(runs):
        for u in np.linspace(3.1, r["long"] - 2.9, max(4, int(r["long"] / 300))):
            for s in (-0.47, 0.013, 0.46):
                out.append((r["from"] + r["way"] * complex(u, s * width), r["up"] + u / slope, 2 * k + 1))
    for k, f in enumerate(floors):
        for a in (-0.93, 0.017, 0.94):
            for b in (-0.95, 0.013, 0.92):
                out.append((f["mid"] + f["way"] * complex(a * f["half"][0], b * f["half"][1]), f["up"], 2 * k + 2))
    return [{"x": q.real, "y": q.imag, "z": z, "tread": k} for q, z, k in out]


def part(number, runs):
    """What the number of a part means in words."""
    return f"run {(number + 1) // 2}" if number % 2 else "the top landing" if number // 2 >= runs else f"landing {number // 2}"


def _floor_name(f, k):
    return "the top landing" if f["turn"] == "top" else f"landing {k}"


def walk(verts, faces, height, width, slope, landings=None, thickness=None, top=0.0):
    """Walk a ramp (all its parts as one mesh, in the first run's axes): every run must climb at the asked slope over its whole
    width and stop at its sides, every landing be level, whole and no larger, and all of it as thick as asked."""
    runs, floors, _, _ = path(height, width, slope, landings, thickness, top)
    problems, slopes = [], []

    def hits(q):
        return vertical_hits(verts, faces, q.real, q.imag)

    def on(q, z):
        return bool(np.any(np.abs(hits(q) - z) <= 1))

    def elsewhere(q):  # does another part of the ramp reach here?
        return any(-3 <= p.real <= r["long"] + 3 and abs(p.imag) <= width / 2 + 3 for r in runs for p in [(q - r["from"]) / r["way"]]) or any(
            abs(p.real) <= f["half"][0] + 1 and abs(p.imag) <= f["half"][1] + 1 for f in floors for p in [(q - f["mid"]) / f["way"]])

    def solid_under(q, z):  # how much solid lies right under the surface
        h = hits(q)
        k = int(np.argmin(np.abs(h - z))) if len(h) else 0
        return float(h[k] - h[k - 1]) if k else 0.0

    def as_thick(what, q, z):
        want, got = z if thickness is None else min(z, thickness), solid_under(q, z)
        if want > 2 and abs(got - want) > 1.5:
            problems.append(f"{what} isn't solid down to the ramp's foot ({got:.0f} of {want:.0f} mm)" if thickness is None else
                            f"{what} is {got:.0f} mm thick, expected {want:.0f}")
    for k, r in enumerate(runs, 1):
        us = np.linspace(2.3, r["long"] - 2.1, 9)
        spot = lambda u, y, r=r: r["from"] + r["way"] * complex(u, y)  # noqa: E731
        middle = [(u, hits(spot(u, 0.013 * width))) for u in us]
        got = [(u, h[np.argmin(np.abs(h - r["up"] - u / slope))]) for u, h in middle if len(h)]
        if len(got) > 1:
            fit = np.polyfit(*np.array(got).T, 1)[0]
            slopes.append(1 / fit if fit > 1e-6 else math.inf)
        wrong = [(u, z) for u, z in got if abs(z - r["up"] - u / slope) > 1]
        if len(got) < len(us) or wrong:
            u, z = wrong[-1] if wrong else (us[-1], float("nan"))
            problems.append(f"run {k} is {z:.0f} mm up {u:.0f} mm along it, expected {r['up'] + u / slope:.0f}: steeper or flatter than 1 in {slope:g}")
            continue
        sides = [spot(u, s * (width / 2 - 2.7)) for u in us for s in (-1, 1)]
        if not all(on(q, r["up"] + u / slope) for q, u in zip(sides, np.repeat(us, 2))):
            problems.append(f"run {k} is not {width:.0f} mm wide all along")
        beyond = [(spot(u, s * (width / 2 + 2)), u) for u in us[2:-2] for s in (-1, 1)]
        if any(on(q, r["up"] + u / slope) for q, u in beyond):
            problems.append(f"run {k} is wider than {width:.0f} mm")
        as_thick(f"run {k}", spot(r["long"] * 0.93, 0.21 * width), r["up"] + r["long"] * 0.93 / slope)
    for k, f in enumerate(floors, 1):
        (a, b), what = f["half"], _floor_name(f, k)
        spot = lambda x, y, f=f: f["mid"] + f["way"] * complex(x, y)  # noqa: E731
        if not all(on(spot(x, y), f["up"]) for x in (2.3 - a, 0.013 * a, a - 2.1) for y in (2.7 - b, 0.017 * b, b - 2.4)):
            problems.append(f"{what} is not a level {2 * a:.0f} x {2 * b:.0f} mm floor {f['up']:.0f} mm up")
            continue
        around = [spot(s * (a + 2), t * b) for s in (-1, 1) for t in (-0.93, 0.31, 0.94)] + [spot(t * a, s * (b + 2)) for s in (-1, 1) for t in (-0.93, 0.29, 0.94)]
        if any(on(q, f["up"]) for q in around if not elsewhere(q)):
            problems.append(f"{what} is larger than {2 * a:.0f} x {2 * b:.0f} mm")
        as_thick(what, spot(0.21 * a, 0.17 * b), f["up"])
    lo, hi = float(verts[:, 2].min()), float(verts[:, 2].max())
    if abs(hi - height) > 1 or abs(lo) > 1:
        problems.append(f"the ramp goes from {lo:.0f} to {hi:.0f} mm up, expected 0 to {height:.0f}")
    return {"problems": problems[:6], "slope_1_in": round(float(min(slopes)), 2) if slopes else None, "rises_mm": round(hi - lo, 1),
            "runs": len(runs), "landings": len(floors)}


def hard_going(height, width, slope, landings=None, thickness=None, top=0.0, rails=0):
    """Warnings for a ramp that is built as asked but hard or unsafe with a wheelchair. Local building codes decide."""
    runs, floors, _, _ = path(height, width, slope, landings, thickness, top)
    out, clear = [], width - RAIL * rails
    if slope < STEEPEST - 1e-6:
        out.append(f"steep: 1 in {slope:g} (1 in {STEEPEST:g} is a common limit for wheelchairs)")
    if clear < NARROWEST:
        out.append(f"narrow: {clear:.0f} mm clear" + (" between its railings" if rails > 1 else "") + f" ({NARROWEST:.0f} is a common minimum)")
    for k, r in enumerate(runs, 1):
        if r["long"] / slope > RUN_RISE:
            out.append(f"run {k} rises {r['long'] / slope:.0f} mm without a landing ({RUN_RISE:.0f} is a common limit)")
    for k, f in enumerate(floors, 1):
        if f["turn"] == "top":
            short = f["long"] < TURNING
        else:
            short = f["long"] < TURNING or f["turn"] in ("left", "right") and 2 * f["half"][1] < TURNING
        if short:
            out.append(f"{_floor_name(f, k)} is {f['long']:.0f} mm long ({TURNING:.0f} is a common minimum)")
    if not top:
        out.append("no top landing: at a door it needs a level place to stop (top_landing_mm)")
    if height > UNRAILED and rails < 2:
        out.append(f"rises {height:.0f} mm with {rails or 'no'} railing{'' if rails == 1 else 's'} (more than {UNRAILED:.0f} mm commonly needs one on both sides)")
    return out


def rail_zones(side, height, width, slope, landings=None, thickness=None, top=0.0):
    """Where a railing beside a ramp goes: along each run, and around the open edges of each landing."""
    runs, floors, end, _ = path(height, width, slope, landings, thickness, top)
    s = 1j if side == "left" else -1j
    aside, zones = s * (width / 2 - INSIDE), []

    def add(a, b, up, climb, what):
        if abs(b - a) > 1:
            zones.append({"a": a, "way": (b - a) / abs(b - a), "long": abs(b - a), "up": up, "slope": climb, "treads": [(0.0, abs(b - a), None)],
                          "most": 6.0, "exact": True, "what": what})
    for k, r in enumerate(runs):
        way, enters = r["way"], r["from"] + r["way"] * (r["long"] + aside)
        add(r["from"] + way * aside, enters, r["up"], 1 / slope, f"run {k + 1}")
        if k == len(floors):
            break
        f = floors[k]
        what, deep, corners = _floor_name(f, k + 1), f["long"], []
        if f["turn"] == "top":
            leaves = enters + way * deep
        else:
            leaves = runs[k + 1]["from"] + runs[k + 1]["way"] * aside
        inner = f["turn"].endswith(side)
        if f["turn"] in ("left", "right"):
            if not inner:
                corners = [enters + way * (deep - INSIDE)]
            elif deep - width < 1:
                corners = [enters + way * INSIDE]
            else:
                out = way * s * (deep - width)
                corners = [enters + way * INSIDE, enters + way * INSIDE + out, enters + way * (INSIDE + deep - width) + out]
        elif f["turn"].startswith("half"):
            by = INSIDE if inner else deep - INSIDE
            corners = [enters + way * by, leaves + way * by]
        stops = [enters, *corners, leaves]
        for a, b in zip(stops, stops[1:]):
            add(a, b, f["up"], 0.0, what)
    return zones


def railing(verts, faces, side, rail, gap, open_top=False, **ramp):
    """Measure a railing beside a ramp, in the first run's axes. rail: its height over the ramp, straight up. open_top: it must keep
    off the top landing."""
    m = _measure(verts, faces, rail_zones(side, **{**ramp, "top": 0.0} if open_top else ramp), rail, gap)
    if open_top:
        _, _, end, way = path(**{**ramp, "top": 0.0})
        past = float((((verts[:, 0] + 1j * verts[:, 1]) - end) / way).real[verts[:, 2] > ramp["height"] + 1].max())
        if past > 1:
            m["problems"].append(f"it runs {past:.0f} mm onto the top landing, in the way of the door the job leaves it open for")
    return m


def arrival(others, doors, height, width, slope, landings=None, thickness=None, top=0.0):
    """What the top of the ramp leads to: the nearest floor level with it (at most 13 mm off, a common limit for a threshold) and the
    nearest door standing at its height, within 600 mm of its last edge or of its top landing's sides. others, doors: {name: (verts,
    faces)} in the first run's axes."""
    _, floors, end, way = path(height, width, slope, landings, thickness, top)
    half = top / 2
    middle, out = end - way * half, {"floor": None, "step_mm": None, "door": None, "in_front_mm": None, "of_mm": None}

    def seen(verts):  # in the last piece's own axes, 0 in its middle
        q = (verts[:, 0] + 1j * verts[:, 1] - middle) / way
        return np.stack([q.real, q.imag, verts[:, 2] - height], 1)
    near = None
    for name, (verts, faces) in others.items():
        v = seen(verts)
        lo, hi = v.min(0), v.max(0)
        if hi[0] < -half - 600 or lo[0] > half + 600 or hi[1] < -width / 2 - 600 or lo[1] > width / 2 + 600 or hi[2] < -13.5:
            continue
        for far in (15, *range(60, 601, 60)):
            spots = [(half + far, t * width / 2) for t in (-0.61, 0.013, 0.63)]
            spots += [(t * half, s * (width / 2 + far)) for s in (-1, 1) for t in (-0.61, 0.017, 0.63)] if top else []
            steps = [z for x, y in spots for z in vertical_hits(v, faces, x, y) if abs(z) <= 13.5]
            if steps:
                if near is None or far < near:
                    near = far
                    out.update(floor=name, step_mm=round(float(min(steps, key=abs)), 1))
                break
    near = None
    for name, (verts, _) in doors.items():
        lo, hi = (g(axis=0) for g in (seen(verts).min, seen(verts).max))
        if abs(lo[2]) > 60:
            continue
        for a, b, gap in ((lo[1], hi[1], lo[0] - half), *(((lo[0], hi[0], g) for g in (lo[1] - width / 2, -width / 2 - hi[1])) if top else ())):
            edge = width / 2 if gap == lo[0] - half else half
            shown = min(b, edge) - max(a, -edge)
            if -300 <= gap <= 600 and shown > 0 and b - a > 300 and (near is None or abs(gap) < near):
                near = abs(gap)
                out.update(door=name, in_front_mm=round(float(shown)), of_mm=round(float(b - a)))
    return out


def blocked(walls, height, width, slope, landings=None, thickness=None, top=0.0):
    """The wall that closes off the whole last edge within 600 mm of it, a metre above the ramp's top, or None. walls as in arrival()."""
    _, _, end, way = path(height, width, slope, landings, thickness, top)
    behind = {}
    for side in (-0.35, 0.013, 0.37):
        for far in range(15, 616, 40):
            q = end + way * complex(far, side * width)
            for name, (verts, faces) in walls.items():
                if sum(z > height + 1000 for z in vertical_hits(verts, faces, q.real, q.imag)) % 2:  # inside it there
                    behind.setdefault(side, name)
    return behind[0.013] if len(behind) == 3 else None


def sizes(verts, faces):
    """A run's own length, width, area (along its slope) and volume in SI, from its mesh (mm)."""
    t = verts[faces]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = np.linalg.norm(n, axis=1) / 2
    lean = np.hypot(n[:, 0], n[:, 1])
    top = (n[:, 2] > 0) & (lean > 0.008 * n[:, 2]) & (lean < 0.3 * n[:, 2])
    if not top.any():
        return {}
    way = -n[top][np.argmax(area[top])]
    way[2] = 0
    way /= np.linalg.norm(way)
    p = t[top].reshape(-1, 3)
    across = p @ np.array([-way[1], way[0], 0])
    wide, whole = float(np.ptp(across)), float(area[top].sum())
    volume = abs(float(np.einsum("ij,ij->i", t[:, 0] - verts[0], np.cross(t[:, 1] - verts[0], t[:, 2] - verts[0])).sum())) / 6
    return {"Length": whole / wide / 1e3, "Width": wide / 1e3, "GrossArea": whole / 1e6, "GrossVolume": volume / 1e9}


# ---- on the plans

def arrows(root):
    """{a ramp run's guid: its arrow on this sheet: "line" (tail, tip on paper), "says"}."""
    out = {}
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") != "blender-mcp-ramp":
            continue
        ends = [np.array([[float(c) for c in p.split(",")] for p in e.getAttribute("d").replace("M", " ").replace("L", " ").split()]) for e in g.getElementsByTagName("path")]
        words = " ".join("".join(c.data for c in t.childNodes if c.nodeType == 3) for t in g.getElementsByTagName("text"))
        out[g.getAttribute("data-ramp")] = {"line": np.array([ends[0][0], ends[-1][1]]), "says": words}
    return out


def arrow_problems(found, runs, place, cut):
    """Compare a plan's arrows with the runs of its ramps ({guid: (name, (verts, faces))}, world mm): each points up its run, straight up
    the slope, over most of what the plan shows of it, and says how steep it is."""
    out = ["an arrow belongs to no ramp"] * bool(set(found) - set(runs))
    o = np.asarray(place(np.zeros(3)), float)
    back = np.linalg.inv(np.stack([np.asarray(place(np.array(e) * 1000.0), float) - o for e in ((1, 0, 0), (0, 1, 0))], 1) / 1000)
    for guid, (name, (v, faces)) in runs.items():
        def up(q, v=v, faces=faces):
            z = vertical_hits(v, faces, *q)
            return float(z[-1]) if len(z) else None
        if guid not in found:
            t = v[faces]
            n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            low = t[n[:, 2] > 0.5 * np.linalg.norm(n, axis=1)].reshape(-1, 3)  # its top
            shown = low[low[:, 2].argsort()]
            rise, reach = np.ptp(shown[:, 2]), np.linalg.norm(np.ptp([place(q) for q in shown], axis=0))
            if (min(cut, shown[-1, 2]) - shown[0, 2]) / rise * reach < 5:
                continue  # the plan shows next to nothing of its top
            out.append(f"{name}: no arrow says which way it goes up")
            continue
        a, b = ((np.asarray(p) - o) @ back.T for p in found[guid]["line"])
        long, (za, zb) = float(np.linalg.norm(b - a)), (up(a), up(b))
        if za is None or zb is None:
            out.append(f"{name}: its arrow is off the ramp")
            continue
        if zb - za < 1e-3 * long:
            out.append(f"{name}: its arrow points down or along it, not up")
            continue
        n = (b - a) / long
        across = [up((a + b) / 2 + s * 100 * np.array([-n[1], n[0]])) for s in (-1, 1)]
        if None in across or abs(across[0] - across[1]) > 2:
            out.append(f"{name}: its arrow doesn't point straight up the slope")
        whole = [t for t in np.linspace(-long, 2 * long, 601) if (up(a + n * t) or np.inf) < cut]
        if long < 0.6 * (max(whole) - min(whole)):
            out.append(f"{name}: its arrow covers only {long:.0f} of {max(whole) - min(whole):.0f} mm of the run on this plan")
        steep, says = long / (zb - za), found[guid]["says"]
        paper = float(np.linalg.norm(np.asarray(place(np.array([*a, 0]))) - np.asarray(place(np.array([*b, 0])))))
        if (says or paper > 24) and says != f"UP 1:{round(steep, 1):g}":
            out.append(f"{name}: its arrow says {says or 'nothing'!r}, the run rises 1:{round(steep, 1):g}")
    return out
