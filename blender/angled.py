"""Dimensions for the openings in walls that slant or curve on a plan, where a row along the plan's own directions would show
the cut and not the wall. Each such wall gets a row beside one of its faces, from corner to corner over its openings. A curved
wall's row follows the curve: thin, with slim arrows, an arc sign before each number, and lengths measured round the face
beside it; and the wall gets its radius, on a line that points at the centre. Everything is in mm in the walls' own frame (as in rooms.py)."""
import math

import numpy as np

TEXT, DIGIT, LIFT, STEP = 2.2, 0.556 * 2.2, 0.7, 2.6  # paper mm, as in dimensions.py
OFFS = (5, 4, 6.5, 8, 10)  # paper mm from the face to the row, the best first
SAME = 1.0  # mm: closer together is one point
ARROW, SIGN, GAP = 2.0, 1.9, 0.5  # paper mm: an arrow's length, the arc sign's width, sign to number
CHUNK = math.radians(4)  # how much of a curve is taken as one straight piece when looking for what it runs into


class Straight:
    """One face of a straight wall."""
    curved = False

    def __init__(self, origin, along, out, ends):
        self.origin, self.along, self.normal, self.ends = origin, along, out, ends

    def at(self, s):
        return self.origin + self.along * s

    def out(self, s):
        return self.normal

    def meets(self, p, q, off=0.0):
        """Where along the face the piece p-q crosses it, `off` mm in front of it."""
        a, b = ((v - self.origin) @ self.normal - off for v in (p, q))
        if (a > 0) == (b > 0):
            return []
        v = p + (q - p) * (a / (a - b))
        return [float((v - self.origin) @ self.along)]


class Curved:
    """One face of a wall round a centre."""
    curved = True

    def __init__(self, centre, radius, side, mid, ends):
        self.centre, self.radius, self.side, self.mid, self.ends = centre, radius, side, mid, ends

    def at(self, s):
        a = self.mid + s / self.radius
        return self.centre + self.radius * np.array([math.cos(a), math.sin(a)])

    def out(self, s):
        a = self.mid + s / self.radius
        return self.side * np.array([math.cos(a), math.sin(a)])

    def meets(self, p, q, off=0.0):
        d, f, r = q - p, p - self.centre, self.radius + self.side * off
        a, b, c = d @ d, 2 * f @ d, f @ f - r * r
        root = b * b - 4 * a * c
        if a < 1e-9 or root < 0:
            return []
        out = []
        for t in ((-b - math.sqrt(root)) / (2 * a), (-b + math.sqrt(root)) / (2 * a)):
            if 0 <= t <= 1:
                v = p + d * t - self.centre
                out.append(((math.atan2(v[1], v[0]) - self.mid + math.pi) % (2 * math.pi) - math.pi) * self.radius)
        return out


def _whole_sides(e):
    """An outline without the points in the middle of its straight sides, where a mesh's triangles meet the plan."""
    rings, out = [], []
    for a in e:
        if rings and np.hypot(*(rings[-1][-1][2:] - a[:2])) < 0.05:
            rings[-1].append(a)
        else:
            rings.append([a])
    for ring in rings:
        pts = [a[:2] for a in ring]
        closed = np.hypot(*(ring[-1][2:] - pts[0])) < 0.05
        if not closed:
            out += ring
            continue
        kept = []
        for i, p in enumerate(pts):
            a, b = kept[-1] if kept else pts[i - 1], pts[(i + 1) % len(pts)]
            run = b - a
            if abs(run[0] * (p - a)[1] - run[1] * (p - a)[0]) > 0.02 * max(np.hypot(*run), 1e-9):
                kept.append(p)
        out += [np.concatenate([p, q]) for p, q in zip(kept, kept[1:] + kept[:1])]
    return np.array(out).reshape(-1, 4)


def _straight(e):
    run = e[:, 2:] - e[:, :2]
    size = np.hypot(*run.T)
    turn = np.arctan2(run[:, 1], run[:, 0])
    best = max((float(size[np.abs(np.sin(turn - t)) < 1e-3].sum()), float(t)) for t in turn[np.argsort(-size)[:12]])[1]
    same = np.abs(np.sin(turn - best)) < 1e-3
    way = (run[same] * np.sign(run[same] @ [math.cos(best), math.sin(best)])[:, None]).sum(0)
    way /= np.linalg.norm(way)
    side = np.array([-way[1], way[0]])
    pts = np.concatenate([e[:, :2], e[:, 2:]])
    off = pts @ side
    lo, hi = off.min(), off.max()
    if np.minimum(off - lo, hi - off).max() > 0.5 or hi - lo < 1 or np.ptp(pts @ way) < hi - lo:
        return None
    faces = []
    for at, out in ((lo, -side), (hi, side)):
        s = pts[np.abs(off - at) < 0.5] @ way
        faces.append(Straight(side * at, way, out, (float(s.min()), float(s.max()))))
    return faces


def _curved(e):
    run = e[:, 2:] - e[:, :2]
    joined = np.hypot(*(e[1:, :2] - e[:-1, 2:]).T) < 0.05
    bend = np.arctan2(run[:-1, 0] * run[1:, 1] - run[:-1, 1] * run[1:, 0], (run[:-1] * run[1:]).sum(1))
    arcs, first = [], 0  # stretches without a corner: (how far it turns, its first side, its last)
    for i in range(len(e)):
        if i == len(e) - 1 or not joined[i] or abs(bend[i]) > math.radians(15):
            arcs.append((abs(float(bend[first:i].sum())), first, i))
            first = i + 1
    turned, i, j = max(arcs)
    if turned < math.radians(3) or j - i < 3:
        return None
    a, b, c = e[i, :2], e[(i + j) // 2, 2:], e[j, 2:]  # far apart: a mesh's corners are not exactly on the circle
    m = 2 * np.array([b - a, c - b])
    if abs(np.linalg.det(m)) < 1e-6:
        return None
    centre = np.linalg.solve(m, [b @ b - a @ a, c @ c - b @ b])
    pts = np.concatenate([e[:, :2], e[:, 2:]])
    for _ in range(2):  # both faces' corners together give the centre better than any three points
        far = np.hypot(*(pts - centre).T)
        order = np.sort(far)
        cut = int(np.argmax(np.diff(order)))
        outer = far > (order[cut] + order[cut + 1]) / 2
        mean = pts.mean(0)
        p = pts - mean
        m = np.column_stack([2 * p, ~outer, outer]).astype(float)
        fit = np.linalg.lstsq(m, (p ** 2).sum(1), rcond=None)[0]
        centre = fit[:2] + mean
    far = np.hypot(*(pts - centre).T)
    radii = [float(far[~outer].mean()), float(far[outer].mean())]
    if radii[1] - radii[0] < 20 or max(np.abs(far[~outer] - radii[0]).max(), np.abs(far[outer] - radii[1]).max()) > 1:
        return None
    way = ((pts - centre) / far[:, None]).mean(0)
    mid = math.atan2(way[1], way[0])
    turn = (np.arctan2(*(pts - centre).T[::-1]) - mid + math.pi) % (2 * math.pi) - math.pi
    return [Curved(centre, r, side, mid, (float(turn[own].min()) * r, float(turn[own].max()) * r))
            for r, side, own in ((radii[0], -1, ~outer), (radii[1], 1, outer))]


def faces(edges):
    """The two faces of a wall from the outline a plan cuts, or None when it is neither straight nor round one centre."""
    e = np.array(edges, float).reshape(-1, 4)
    e = _whole_sides(e[np.hypot(*(e[:, 2:] - e[:, :2]).T) > 0.01])
    return (_straight(e) or _curved(e)) if len(e) > 3 else None


def along_plan(edges):
    """Is this a straight wall along x or y? The other rows measure those."""
    f = faces(edges)
    return bool(f) and not f[0].curved and min(abs(f[0].along)) < 2e-4


def _inside(e, p):
    """Is a point within an outline (n x 4)?"""
    x0, y0, x1, y1 = e.T
    over = (y0 > p[1]) != (y1 > p[1])
    return bool(np.count_nonzero(x0[over] + (p[1] - y0[over]) * (x1[over] - x0[over]) / (y1[over] - y0[over]) > p[0]) % 2)


def _stretches(face, others):
    """The parts of a face that can be seen, between its ends and the walls that meet it: [(from, to)]."""
    lo, hi = face.ends
    stops = [lo, hi]
    for e in others:
        for p, q in zip(e[:, :2], e[:, 2:]):
            for s in face.meets(p, q, 2.0):  # just in front, so that a wall that only touches the face counts
                far = (q - p) / max(np.linalg.norm(q - p), 1e-9) * 20
                back = [t for t in face.meets(p - far, q + far) if abs(t - s) < 20]  # and where its side meets the face
                s = min(back, key=lambda t: abs(t - s)) if back else s
                if lo < s < hi:
                    stops.append(s)
    stops = sorted(stops)
    stops = [s for i, s in enumerate(stops) if not i or s - stops[i - 1] > SAME]
    out = []
    for a, b in zip(stops, stops[1:]):
        mid = (a + b) / 2
        if not any(_inside(e, face.at(mid) + 2 * face.out(mid)) for e in others):
            out.append((a, b))
    return out


def _box(centre, way, half, tall):
    side = np.array([-way[1], way[0]])
    return np.array([centre + way * i * half + side * j * tall for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def _corners(box):
    return np.array([(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])], float)


def _touch(shape, segments):
    """Which of the segments (n x 4) touch a convex shape (its corners; two for a line)? Separating axes."""
    if not len(segments):
        return np.zeros(0, bool)
    p, q = segments[:, :2], segments[:, 2:]
    sides = np.roll(shape, -1, axis=0) - shape
    apart = np.zeros(len(segments), bool)
    for d in sides[: 1 if len(shape) == 2 else len(shape) // 2]:
        for n in (np.array([-d[1], d[0]]), d) if len(shape) == 2 else (np.array([-d[1], d[0]]),):
            own, a, b = shape @ n, p @ n, q @ n
            apart |= (np.minimum(a, b) > own.max()) | (np.maximum(a, b) < own.min())
    n = np.stack([p[:, 1] - q[:, 1], q[:, 0] - p[:, 0]], 1)
    own, at = n @ shape.T, (p * n).sum(1)
    return ~(apart | (own.min(1) > at) | (own.max(1) < at))


def _over(p, q):
    """Do two convex shapes overlap?"""
    segments = np.concatenate([q, np.roll(q, -1, axis=0)], 1)
    return bool(_touch(p, segments).any()) or _inside(segments, p[0]) or _inside(np.concatenate([p, np.roll(p, -1, axis=0)], 1), q[0])


def number_width(length, curved):
    """Paper mm that a dimension's number takes, its arc sign included."""
    return len(f"{length:.0f}") * DIGIT + (SIGN + GAP if curved else 0.0)


def arc_levels(face, stops, at, scale):
    """How many steps up each number of a curved row goes, so that no two overlap."""
    import dimensions
    k = (face.radius + face.side * at * scale) / face.radius  # the row is longer or shorter than the face it measures
    return dimensions.levels([s * k for s in stops], scale, SIGN + GAP)


def arc_lift(face, at, scale, length, level, over):
    """How far a curved row's number stands from its line (paper mm, along the number's own up). over: does that up point
    away from the wall (positive) or at it?"""
    lift = LIFT + STEP * level
    if over * face.side < 0:  # the line bends up at the number's ends
        lift += (number_width(length, True) / 2) ** 2 / (2 * (face.radius / scale + face.side * at))
    return -(lift + TEXT * 0.72) if level and over < 0 else lift


def _drawn(row, scale, up):
    """What a row puts on the plan: ([its line's pieces], extension lines, numbers' boxes)."""
    if "radius" in row:
        face, s = row["radius"], row["s"]
        out, tip = face.out(s), face.at(s)
        above, wide = up(out), len(f"R {face.radius:.0f}") * DIGIT
        p = lambda o: tip + out * o * scale  # noqa: E731
        return ([np.array([tip, p(row["long"])])], [], [_box(p(row["long"] - 0.8 - wide / 2) + above * (LIFT + 0.36 * TEXT) * scale, np.array([above[1], -above[0]]),
                                                             (wide / 2 + 0.3) * scale, (0.36 * TEXT + 0.3) * scale)])
    if "face" in row:
        face, stops, at = row["face"], row["stops"], row["at"]
        p = lambda s, o: face.at(s) + face.out(s) * o * scale  # noqa: E731
        n = max(1, math.ceil((stops[-1] - stops[0]) / face.radius / CHUNK))
        pts = [p(stops[0] + (stops[-1] - stops[0]) * i / n, at) for i in range(n + 1)]
        ties = [np.array([p(s, 1.5), p(s, at + 1.2)]) for s in stops]
        boxes = []
        for a, b, level in zip(stops, stops[1:], arc_levels(face, stops, at, scale)):
            m = (a + b) / 2
            above = up(np.array([-face.out(m)[1], face.out(m)[0]]))
            boxes.append(_box(p(m, at) + above * (arc_lift(face, at, scale, b - a, level, above @ face.out(m)) + 0.36 * TEXT) * scale,
                              np.array([above[1], -above[0]]), (number_width(b - a, True) / 2 + 0.4) * scale, (0.36 * TEXT + 0.3) * scale))
        return [np.array(q) for q in zip(pts, pts[1:])], ties, boxes
    import dimensions
    at = row["at"] * scale
    p = lambda x, o: row["origin"] + row["along"] * x + row["out"] * o  # noqa: E731
    line = np.array([p(row["breaks"][0], at), p(row["breaks"][-1], at)])
    ties = [np.array([p(x, 1.5 * scale), p(x, at + 1.2 * scale)]) for x in row["breaks"]]
    above = up(row["along"])
    way, inward, boxes = np.array([above[1], -above[0]]), above @ row["out"] < 0, []
    for a, b, level in zip(row["breaks"], row["breaks"][1:], dimensions.levels(row["breaks"], scale)):
        lift = LIFT + STEP * level
        lift = -(lift + TEXT * 0.72) if level and inward else lift
        boxes.append(_box(p((a + b) / 2, at) + above * (lift + 0.36 * TEXT) * scale, way,
                          (number_width(b - a, False) / 2 + 0.5) * scale, (0.36 * TEXT + 0.3) * scale))
    return [line], ties, boxes


def _beside(line, segments, scale):
    """Does a line run along a drawn one, so close that the two read as one?"""
    if not len(segments):
        return False
    size = np.linalg.norm(line[1] - line[0])
    way = (line[1] - line[0]) / max(size, 1e-9)
    a, b = segments[:, :2] - line[0], segments[:, 2:] - line[0]
    s, t, o, r = a @ way, b @ way, a @ [-way[1], way[0]], b @ [-way[1], way[0]]
    both = np.minimum(np.maximum(s, t), size) - np.maximum(np.minimum(s, t), 0)
    return bool(np.any((np.abs(o - r) < 0.02 * np.abs(s - t)) & (np.abs(o + r) / 2 < 1.5 * scale) & (both > min(1.5 * scale, 0.6 * size))))


def _cost(row, scale, up, solid, texts, lines, taken, bounds):
    """How much a row gets in the way of what is drawn; None where it would run into a wall, a word or another dimension."""
    line, ties, boxes = _drawn(row, scale, up)
    bodies = []
    for i, piece in enumerate(line):
        way = piece[1] - piece[0]
        size = np.linalg.norm(way)
        way = way / max(size, 1e-9)
        first = 1.0 * scale if i == 0 else 0.0  # a row ends at a wall that stands square to it
        last = 1.0 * scale if i == len(line) - 1 and "radius" not in row else 0.0
        if size > first + last:
            bodies.append(_box(piece[0] + way * (first + size - last) / 2, way, (size - first - last) / 2, (0.5 if "radius" in row else 1.2) * scale))
    if len(ties) > 1:  # the outer ones may stand along a wall
        inward = [(ties[1][0] - ties[0][0]), (ties[-2][0] - ties[-1][0])]
        for k, v in ((0, inward[0]), (-1, inward[1])):
            ties[k] = ties[k] + v / max(np.linalg.norm(v), 1e-9) * 2
    if any(_touch(s, solid).any() for s in (*bodies, *ties, *boxes)):
        return None
    if any(_beside(piece, lines, scale) for piece in line):
        return None
    if any(_over(s, t) for t in texts for s in (*line, *boxes)):
        return None
    for old_line, _, old_boxes in taken:
        if any(_over(s, b) for b in old_boxes for s in (*line, *boxes)) or any(_over(s, b) for b in boxes for s in old_line):
            return None
        if "radius" in row and any(_touch(line[0], np.array([p.ravel() for p in old_line]))):
            return None
    cost = min(3, sum(int(_touch(piece, lines).sum()) for piece in line)) + min(12, 6 * sum(bool(_touch(b, lines).any()) for b in boxes))
    low, high = np.array(bounds[:2]) - 7 * scale, np.array(bounds[2:]) + 7 * scale
    return cost + 30 * any((s.min(0) < low).any() or (s.max(0) > high).any() for s in (*line, *boxes))


def _upward(frame):
    """The way "up" of a number that runs along a direction, both in the walls' frame."""
    import dimensions
    ex, ey = np.array(frame[0]), np.array(frame[1])

    def up(along):
        v = dimensions._above(dimensions._upright(ex * along[0] + ey * along[1]))
        return np.array([v @ ex, v @ ey])
    return up


def _spots(face, holes):
    """{opening: where along a face its two sides are}."""
    spots = {}
    for i, hole in enumerate(holes):
        met = [s for e in hole for s in face.meets(e[:2], e[2:])]
        if len(met) > 1 and max(met) - min(met) > SAME:
            spots[i] = (min(met), max(met))
    return spots


def rows(walls, holes, columns=(), texts=(), lines=(), scale=100, frame=((1.0, 0.0), (0.0, -1.0)), bounds=None):
    """What to draw (dimensions.beside), in mm and directions of the walls' frame, "at" in paper mm from the wall's face:
    {"origin", "along", "out", "at", "breaks"} along a straight face, {"face", "stops", "at"} round a curved one, and
    {"radius": the face, "s": where on it, "long": paper mm}.

    walls, columns: outlines as edges (x0, y0, x1, y1); holes: [(number of its wall, its outline)]; texts: boxes of words;
    lines: what else is drawn; frame: the paper directions of x and y; bounds: the building's box."""
    outlines = [np.array(w, float).reshape(-1, 4) for w in walls]
    every = [*outlines, *(np.array(c, float).reshape(-1, 4) for c in columns)]
    if not any(len(e) for e in every):
        return []
    solid, texts = np.concatenate(every), [_corners(t) for t in texts]
    lines = np.array(lines, float).reshape(-1, 4)
    bounds = bounds or (*solid.reshape(-1, 2).min(0), *solid.reshape(-1, 2).max(0))
    up = _upward(frame)
    price = lambda row: _cost(row, scale, up, solid, texts, lines, taken, bounds)  # noqa: E731
    out, taken, round_ones = [], [], []
    for n, wall in enumerate(outlines):
        mine = [np.array(e, float).reshape(-1, 4) for k, e in holes if k == n]
        sides = faces(wall)
        if not sides or not sides[0].curved and (not mine or along_plan(wall)):
            continue
        others = [e for i, e in enumerate(every) if i != n and len(e)]
        parts = [(face, stretch, _spots(face, mine)) for face in sides for stretch in _stretches(face, others)]
        if sides[0].curved:
            round_ones.append((n, parts))
        chains = []  # (face, stretch, {opening: its two sides})
        for face, (a, b), spots in parts:
            held = {i: v for i, v in spots.items() if v[0] > a - SAME and v[1] < b + SAME}
            if held:
                chains.append((face, (a, b), held))
        done = set()
        while True:
            best = None
            for face, (a, b), held in chains:
                left = {i: v for i, v in held.items() if i not in done}
                if not left:
                    continue
                inner = sorted(v for s in left.values() for v in s)
                for first, last in ((True, True), (True, False), (False, True)):
                    stops = []
                    for s in [*([a] if first else []), *inner, *([b] if last else [])]:
                        if not stops or s - stops[-1] > SAME:
                            stops.append(s)
                    for off in OFFS:
                        if face.curved:
                            if face.radius + face.side * off * scale < 5 * scale:
                                continue  # no room for a row inside so tight a curve
                            row = {"face": face, "stops": stops, "at": off}
                        else:
                            row = {"origin": face.at(stops[0]), "along": face.along, "out": face.normal, "at": off, "breaks": [s - stops[0] for s in stops]}
                        cost = price(row)
                        if cost is None:
                            continue
                        cost += 0.3 * abs(off - 5) + 5 * (not (first and last)) - 40 * len(left)
                        if best is None or cost < best[0] - 1e-9:
                            best = (cost, row, left)
            if best is None:  # no place where it could be read
                break
            out.append(best[1])
            taken.append(_drawn(best[1], scale, up))
            done.update(best[2])
    for n, parts in round_ones:
        measured, best = [r["face"] for r in out if "face" in r], None
        for face, (a, b), spots in parts:
            long = ARROW + 0.8 + len(f"R {face.radius:.0f}") * DIGIT + 1.6
            if face.side < 0 and face.radius < (long + 2) * scale:
                continue
            for i in range(1, 24):
                s = a + (b - a) * i / 24
                if any(v[0] - scale < s < v[1] + scale for v in spots.values()):
                    continue  # its arrow stands on the wall, not in an opening
                row = {"radius": face, "s": s, "long": long}
                cost = price(row)
                if cost is not None:
                    cost += abs(i - 12) / 12 + 2 * any(face is not f and f.centre is face.centre for f in measured)
                    if best is None or cost < best[0] - 1e-9:
                        best = (cost, row)
        if best:
            out.append(best[1])
            taken.append(_drawn(best[1], scale, up))
    return out


def in_the_way(found, scale, frame):
    """(boxes of the numbers, lines) of these rows, for what is placed after them (rooms.dimension)."""
    texts, lines, up = [], [], _upward(frame)
    for r in found:
        line, _, boxes = _drawn(r, scale, up)
        lines += [tuple(piece.ravel()) for piece in line]
        texts += [(*b.min(0), *b.max(0)) for b in boxes]
    return texts, lines
