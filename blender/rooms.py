"""The clear sizes inside the rooms of a plan. Rooms come from the walls the plan cuts, with their openings closed, so a
model needs no room objects. Everything is in mm in the walls' own frame: x and y run along the walls. No Blender or IFC here.

A room gets one dimension each way for every pair of wall faces it runs clear between (an L-shaped room has two each way),
where it is least in the way of what is drawn there. Nothing is measured to a curved or slanting face, which has no one
distance. An opening between two rooms gets its width and its place from the nearer corner, on the side it doesn't open into.
"""
from bisect import bisect_right

import numpy as np

TEXT, DIGIT, LIFT = 2.2, 0.556 * 2.2, 0.7  # paper mm: a number's size, a digit's width, its height over the line (as in dimensions.py)
OFF_WALL = 2.0  # paper mm between a dimension line and a wall beside it
LEAST_ROOM = 1.0e6  # mm2: smaller is a duct
CELL, NARROW = 150.0, 50.0  # mm: how close to look; gaps between walls narrower than this don't join rooms


def _crossings(shapes, at, k):
    """Where the line at `at` meets the outlines, sorted: [(position, a face square to the line?, a wall's?)]. k: 0 for a line
    along x, 1 along y."""
    out = []
    for edges, square, wall in shapes:
        for e in edges:
            p0, q0, p1, q1 = e[k], e[1 - k], e[2 + k], e[3 - k]
            if (q0 > at) != (q1 > at):
                out.append((p0 + (p1 - p0) * (at - q0) / (q1 - q0), square and abs(p1 - p0) < 5e-4 * abs(q1 - q0) + 0.02, wall))
    return sorted(out)


def _inside(shapes, x, y):
    return any(sum(p > x for p, _, _ in _crossings([s], y, 0)) % 2 for s in shapes)


def _centres(shapes, k, least):
    """Middles of a grid's cells along x (k = 0) or y: between every corner, and no wider than `least`."""
    marks = []
    for v in sorted({v for edges, _, _ in shapes for e in edges for v in (e[k], e[2 + k])}):
        if not marks or v - marks[-1] >= NARROW:
            marks.append(v)
    out = []
    for a, b in zip(marks, marks[1:]):
        n = max(1, int((b - a) / least + 0.999))
        out += [(a + (b - a) * (i + 0.5) / n, (b - a) / n) for i in range(n)]
    return out


def find(shapes):
    """[[(column, row), ...]] of the rooms' cells, with the grid: (rooms, xs, ys), each of xs and ys [(middle, size)]."""
    every = [v for edges, _, _ in shapes for e in edges for v in e]
    if not every:
        return [], [], []
    least = max(CELL, (max(every) - min(every)) / 300)
    xs, ys = _centres(shapes, 0, least), _centres(shapes, 1, least)
    over = [[p for p, _, _ in _crossings(shapes, y, 0)] for y, _ in ys]
    up = [[p for p, _, _ in _crossings(shapes, x, 1)] for x, _ in xs]
    parent = {}

    def root(n):
        while parent.setdefault(n, n) != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n
    cells = {}
    for j, (y, _) in enumerate(ys):
        for i, (x, _) in enumerate(xs):
            run, rise = (0, j, bisect_right(over[j], x)), (1, i, bisect_right(up[i], y))  # clear stretches through this cell
            parent[root(run)] = root(rise)
            cells[i, j] = run
    outside = {root((0, j, k)) for j in range(len(ys)) for k in (0, len(over[j])) if (0, j, k) in parent}
    outside |= {root((1, i, k)) for i in range(len(xs)) for k in (0, len(up[i])) if (1, i, k) in parent}
    rooms = {}
    for cell, run in cells.items():
        rooms.setdefault(root(run), []).append(cell)
    out = []
    for key, own in rooms.items():
        i, j = own[0]
        if key not in outside and sum(xs[i][1] * ys[j][1] for i, j in own) >= LEAST_ROOM and not _inside(shapes, xs[i][0], ys[j][0]):
            out.append(own)
    return out, xs, ys


def _meets(line, box):
    """Does a segment (x0, y0, x1, y1) touch a box (x0, y0, x1, y1)?"""
    t0, t1 = 0.0, 1.0
    for k in (0, 1):
        a, d = line[k], line[k + 2] - line[k]
        if abs(d) < 1e-9:
            if not box[k] <= a <= box[k + 2]:
                return False
            continue
        lo, hi = sorted(((box[k] - a) / d, (box[k + 2] - a) / d))
        t0, t1 = max(t0, lo), min(t1, hi)
    return t0 <= t1


def _number(way, mid, at, length, scale, left, under=False):
    """The box a dimension's number takes: above its line, or beside it (on the left or the right) when it runs along y.
    under: on the line's other side."""
    half = (len(f"{length:.0f}") * DIGIT / 2 + 0.5) * scale
    near, far = 0.3 * scale, (LIFT + TEXT) * scale
    lo, hi = (at - far, at - near) if (left if way == "y" else False) != under else (at + near, at + far)
    return (mid - half, lo, mid + half, hi) if way == "x" else (lo, mid - half, hi, mid + half)


def _over(p, q):
    return p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]


def _line(d):
    return (d["a"], d["at"], d["b"], d["at"]) if d["way"] == "x" else (d["at"], d["a"], d["at"], d["b"])


def _hidden(line, k, lines, near):
    """Does a dimension line along way k run beside a drawn line, where the two read as one?"""
    return any(abs(e[1 - k] - e[3 - k]) < 0.02 * abs(e[k] - e[k + 2]) and abs((e[1 - k] + e[3 - k]) / 2 - line[1 - k]) < near
               and min(max(e[k], e[k + 2]), line[k + 2]) - max(min(e[k], e[k + 2]), line[k]) > 2 * near for e in lines)


class Segments:
    """Many drawn lines, each asked the same thing at once: a curved STEP part draws thousands on a plan."""

    def __init__(self, lines):
        self.e = np.array(lines, float).reshape(-1, 4)
        a, b = self.e[:, :2], self.e[:, 2:]
        self.lo, self.hi, self.d = np.minimum(a, b), np.maximum(a, b), b - a

    def __len__(self):
        return len(self.e)

    def meet(self, box):
        """_meets(line, box) for every line."""
        t0, t1, ok = np.zeros(len(self.e)), np.ones(len(self.e)), np.ones(len(self.e), bool)
        for k in (0, 1):
            a, d = self.e[:, k], self.d[:, k]
            flat = np.abs(d) < 1e-9
            by = np.where(flat, 1.0, d)
            p, q = (box[k] - a) / by, (box[k + 2] - a) / by
            ok &= ~flat | (box[k] <= a) & (a <= box[k + 2])
            t0 = np.where(flat, t0, np.maximum(t0, np.minimum(p, q)))
            t1 = np.where(flat, t1, np.minimum(t1, np.maximum(p, q)))
        return ok & (t0 <= t1)

    def boxes_met(self, line):
        """_meets(line, the box round it) for every line; the one asked about is level or upright."""
        lo, hi = np.minimum(line[:2], line[2:]), np.maximum(line[:2], line[2:])
        return ((self.lo <= hi) & (lo <= self.hi)).all(axis=1)

    def hide(self, line, k, near):
        """_hidden, asked of all of them."""
        e, o = self.e, 1 - k
        return bool(((np.abs(self.d[:, o]) < 0.02 * np.abs(self.d[:, k])) & (np.abs((e[:, o] + e[:, o + 2]) / 2 - line[o]) < near)
                     & (np.minimum(self.hi[:, k], line[k + 2]) - np.maximum(self.lo[:, k], line[k]) > 2 * near)).any())


class Boxes:
    """The boxes of a plan's words, and those of them that a dimension could touch."""

    def __init__(self, boxes):
        self.given, self.e = boxes, np.array([b[:4] for b in boxes], float).reshape(-1, 4)

    def near(self, d):
        line, box = _line(d), d["box"]
        lo = np.minimum(np.minimum(line[:2], line[2:]), box[:2])
        hi = np.maximum(np.maximum(line[:2], line[2:]), box[2:])
        return [self.given[i] for i in np.flatnonzero(((self.e[:, :2] <= hi) & (self.e[:, 2:] >= lo)).all(1))]


def _clash(d, mine, texts):
    """What it costs for a dimension to touch another or a word on the plan: nothing if it touches none."""
    cost = 30 * sum(_meets(_line(d), t) for t in texts) + 100 * sum(_over(d["box"], t) for t in texts)
    return cost + sum(30 * _meets(_line(d), o["box"]) + 30 * _meets(_line(o), d["box"]) + 100 * _over(d["box"], o["box"]) for o in mine)


def _crowded(way, a, b, at, mine, scale, room=3):
    """What it costs to run within `room` mm of paper beside another dimension's line; None where the two would read as one."""
    near = min((abs(d["at"] - at) for d in mine if d["way"] == way and a < d["b"] and d["a"] < b), default=9 * scale)
    return None if near < 1.5 * scale else 10 * (near < room * scale)


def _doorways(shapes, faces, holes, rooms, xs, ys, texts, lines, scale, left):
    """{room: [dimensions]} of the openings between two rooms, in rows beside their walls."""
    home = {cell: n for n, own in enumerate(rooms) for cell in own}
    starts = [[m - s / 2 for m, s in v] for v in (xs, ys)]
    row_of, found = {}, []
    for h in holes:
        if not h["true"]:
            continue
        ex, ey = [v for e in h["edges"] for v in (e[0], e[2])], [v for e in h["edges"] for v in (e[1], e[3])]
        box = (min(ex), min(ey), max(ex), max(ey))
        for k in (0, 1):  # the way its wall runs: there is a room on both sides of that
            mid, sides = (box[k] + box[k + 2]) / 2, []
            for face, out in ((box[1 - k], -1), (box[3 - k], 1)):
                spot = (mid, face + out * 60) if k == 0 else (face + out * 60, mid)
                room = home.get(tuple(bisect_right(starts[i], spot[i]) - 1 for i in (0, 1)))
                if room is not None:
                    sides.append((k, round(face), out, room, face))
            if len(sides) == 2:
                found.append((box[k], box[k + 2], sides))
                for s in sides:
                    row_of.setdefault(s[:4], []).append(len(found) - 1)
                break
    done, out, walled, words = set(), {}, Segments(faces), Boxes(texts)
    for i in sorted(range(len(found)), key=lambda i: -max(len(row_of[s[:4]]) for s in found[i][2])):
        if i in done:
            continue
        best, middle = None, (found[i][0] + found[i][1]) / 2
        for side in found[i][2]:
            k, _, outward, room, face = side
            way = "xy"[k]
            for off in (5, 4, 6.5, 8, 10):
                at = face + outward * off * scale
                met = _crossings(shapes, at, k)
                n = bisect_right([p for p, _, _ in met], middle)
                if not 0 < n < len(met):
                    continue
                ends = [[m for m in met if abs(m[0] - met[j][0]) < 0.5 and m[1]] for j in (n - 1, n)]
                lo, hi = met[n - 1][0], met[n][0]
                row = [j for j in row_of[side[:4]] if j not in done and lo - 1 < found[j][0] and found[j][1] < hi + 1]
                if i not in row:
                    continue
                edges = sorted(v for j in row for v in found[j][:2])
                for corner, square in ((lo, ends[0]), (hi, ends[1])):
                    if not square:
                        continue
                    stops = []
                    for v in sorted([corner, *edges]):
                        if not stops or v - stops[-1] > 1:
                            stops.append(v)
                    pieces, cost = [], 0.3 * abs(off - 5) + 0.05 * (stops[-1] - stops[0]) / scale - 8 * len(row)
                    whole = (stops[0], at, stops[-1], at) if k == 0 else (at, stops[0], at, stops[-1])
                    tip, clear = min(1.0 * scale, (stops[-1] - stops[0]) / 4), OFF_WALL * scale
                    beside = (stops[0] + tip, at - clear, stops[-1] - tip, at + clear)
                    if walled.meet(beside if k == 0 else (beside[1], beside[0], beside[3], beside[2])).any():
                        continue
                    crowd = _crowded(way, stops[0], stops[-1], at, out.get(room, ()), scale, 6)  # the room's own size goes between two rows
                    if crowd is None:
                        continue
                    cost += crowd
                    if lines:
                        cost += min(3, int(lines.boxes_met(whole).sum())) + 8 * lines.hide(whole, k, 1.5 * scale)
                    for a, b in zip(stops, stops[1:]):
                        half = (len(f"{b - a:.0f}") * DIGIT / 2 + 0.5) * scale
                        under = b - a < 2 * half  # its number doesn't fit between the ticks: on the other side, off the walls
                        mid = min(max((a + b) / 2, lo + half + 0.3 * scale), hi - half - 0.3 * scale) if under else (a + b) / 2
                        d = {"way": way, "a": a, "b": b, "at": at, "mid": mid, "under": under,
                             "box": _number(way, mid, at, b - a, scale, left, under)}
                        cost += _clash(d, [*out.get(room, ()), *pieces], words.near(d)) + 3 * bool(lines and lines.meet(d["box"]).any())
                        cost += 100 * bool(walled.meet(d["box"]).any())
                        pieces.append(d)
                    if best is None or cost < best[0] - 1e-9:
                        best = (cost, room, pieces, row)
        if best and best[0] < 20:  # else there is no place where it could be read
            out.setdefault(best[1], []).extend(best[2])
            done.update(best[3])
    return out


def dimension(walls, holes, columns=(), texts=(), lines=(), scale=100, left=True):
    """[{"way": "x" or "y", "a", "b" (its ends), "at" (where it runs), "mid" (its number's middle), "box" (the number),
    "under" (is the number on the line's other side?)}].

    walls: every wall's outline as edges (x0, y0, x1, y1); holes: {"edges": the opening's outline, "true": do its faces lie in the
    wall's?}; texts: boxes of words already on the plan; lines: what else is drawn there; left: which side of an upright
    line its number stands."""
    shapes = [(w, True, True) for w in walls] + [(h["edges"], h["true"], False) for h in holes] + [(c, False, False) for c in columns]
    rooms, xs, ys = find(shapes)
    out = []
    meets, every, words = {}, Segments(lines), Boxes(texts)
    edges = [e for w in walls for e in w]
    walled = Segments(edges)
    doors = _doorways(shapes, [e for s in (*walls, *columns) for e in s], holes, rooms, xs, ys, texts, every, scale, left)
    for number, own in enumerate(rooms):
        mine, (ci, cj) = list(doors.get(number, ())), zip(*own)
        around = (xs[min(ci)][0] - xs[min(ci)][1] - CELL, ys[min(cj)][0] - ys[min(cj)][1] - CELL,
                  xs[max(ci)][0] + xs[max(ci)][1] + CELL, ys[max(cj)][0] + ys[max(cj)][1] + CELL)
        faces = [edges[i] for i in np.flatnonzero(walled.meet(around))]  # only what is near this room can be in its way
        drawn, solid = Segments(every.e[every.meet(around)]), Segments(faces)
        for way, k in (("x", 0), ("y", 1)):
            along, across = (xs, ys) if k == 0 else (ys, xs)
            ways = {}
            for cell in own:
                ways.setdefault(cell[1 - k], []).append(along[cell[k]][0])
            groups = []  # [[a, b], how wide a strip runs between them, [(where, through a doorway?)]]
            for j, spots in sorted(ways.items()):
                at = across[j][0]
                if (k, j) not in meets:
                    meets[k, j] = _crossings(shapes, at, k)
                met = meets[k, j]
                places = [p for p, _, _ in met]
                for n in {bisect_right(places, s) for s in spots}:
                    if not 0 < n < len(met):
                        continue
                    ends = [[m for m in met if abs(m[0] - met[i][0]) < 0.5 and m[1]] for i in (n - 1, n)]
                    if all(ends):
                        a, b = met[n - 1][0], met[n][0]
                        same = next((g for g in groups if abs(g[0][0] - a) < 1 and abs(g[0][1] - b) < 1), None)
                        if same is None:
                            groups.append(same := [(a, b), 0.0, []])
                        same[1] += across[j][1]
                        same[2].append((at, not all(any(m[2] for m in e) for e in ends)))
            groups.sort(key=lambda g: g[0][0] - g[0][1])
            for first, ((a, b), strip, spots) in enumerate(groups):
                length = b - a
                if length / scale < len(f"{length:.0f}") * DIGIT + 1.4 or first and strip < max(500, 6 * scale):
                    continue  # no room for its number, or only a nook
                lo, hi = min(at for at, _ in spots), max(at for at, _ in spots)
                best = None
                for at, doorway in spots:
                    f = (at - lo) / (hi - lo) if hi > lo else 0.5
                    line = (a, at, b, at) if k == 0 else (at, a, at, b)
                    off, tip = OFF_WALL * scale, min(1.0 * scale, length / 4)
                    beside = (a + tip, at - off, b - tip, at + off) if k == 0 else (at - off, a + tip, at + off, b - tip)
                    if solid.meet(beside).any():
                        continue
                    crowd = _crowded(way, a, b, at, mine, scale)
                    if crowd is None:
                        continue
                    base = 4 * min(abs(f - 0.28), abs(f - 0.72) + 0.05) + 2 * doorway + crowd
                    if drawn:
                        base += min(3, int((drawn.meet(line) | drawn.boxes_met(line)).sum())) + 8 * drawn.hide(line, k, 1.5 * scale)
                    for share in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
                        mid = a + length * share
                        d = {"way": way, "a": a, "b": b, "at": at, "mid": mid, "box": _number(way, mid, at, length, scale, left)}
                        if d["box"][k] < a or d["box"][k + 2] > b or solid.meet(d["box"]).any():
                            continue
                        cost = base + 2 * abs(share - 0.5) + 6 * bool(drawn and drawn.meet(d["box"]).any()) + _clash(d, mine, words.near(d))
                        if best is None or cost < best[0] - 1e-9:
                            best = (cost, d)
                if best and (not first or best[0] < 30):
                    mine.append(best[1])
        out += mine
    return out
