"""The clear sizes inside the rooms of a plan. Rooms come from the walls the plan cuts, with their openings closed, so a
model needs no room objects. Everything is in mm in the walls' own frame: x and y run along the walls. Pure Python.

A room gets one dimension each way: the longest that runs clear from wall face to wall face, where it is least in the way of
what is drawn there. Nothing is measured to a curved or slanting face, which has no one distance.
"""
from bisect import bisect_right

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


def _number(way, mid, at, length, scale, left):
    """The box a dimension's number takes: above its line, or beside it (on the left or the right) when it runs along y."""
    half = (len(f"{length:.0f}") * DIGIT / 2 + 0.5) * scale
    near, far = 0.3 * scale, (LIFT + TEXT) * scale
    if way == "x":
        return mid - half, at + near, mid + half, at + far
    return (at - far, mid - half, at - near, mid + half) if left else (at + near, mid - half, at + far, mid + half)


def dimension(walls, holes, columns=(), texts=(), lines=(), scale=100, left=True):
    """[{"way": "x" or "y", "a", "b" (its ends), "at" (where it runs), "mid" (its number's middle), "box" (the number)}].

    walls: every wall's outline as edges (x0, y0, x1, y1); holes: {"edges": the opening's outline, "true": do its faces lie in the
    wall's?}; texts: boxes of words already on the plan; lines: what else is drawn there; left: which side of an upright
    line its number stands."""
    shapes = [(w, True, True) for w in walls] + [(h["edges"], h["true"], False) for h in holes] + [(c, False, False) for c in columns]
    rooms, xs, ys = find(shapes)
    out = []
    meets = {}
    for own in rooms:
        mine, (ci, cj) = [], zip(*own)
        around = (xs[min(ci)][0] - xs[min(ci)][1] - CELL, ys[min(cj)][0] - ys[min(cj)][1] - CELL,
                  xs[max(ci)][0] + xs[max(ci)][1] + CELL, ys[max(cj)][0] + ys[max(cj)][1] + CELL)
        faces = [e for w in walls for e in w if _meets(e, around)]  # only what is near this room can be in its way
        drawn = [e for e in lines if _meets(e, around)]
        for way, k in (("x", 0), ("y", 1)):
            along, across = (xs, ys) if k == 0 else (ys, xs)
            ways = {}
            for cell in own:
                ways.setdefault(cell[1 - k], []).append(along[cell[k]][0])
            tries = []
            for j, spots in ways.items():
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
                        tries.append((met[n][0] - met[n - 1][0], met[n - 1][0], met[n][0], at, not all(any(m[2] for m in e) for e in ends)))
            if not tries:
                continue
            longest = max(t[0] for t in tries)
            if longest / scale < len(f"{longest:.0f}") * DIGIT + 1.4:
                continue
            lo, hi = min(across[j][0] for j in ways), max(across[j][0] for j in ways)
            best = None
            for length, a, b, at, doorway in tries:
                if longest - length > 1:
                    continue
                f = (at - lo) / (hi - lo) if hi > lo else 0.5
                line = (a, at, b, at) if k == 0 else (at, a, at, b)
                off, tip = OFF_WALL * scale, min(1.0 * scale, length / 4)
                beside = (a + tip, at - off, b - tip, at + off) if k == 0 else (at - off, a + tip, at + off, b - tip)
                if any(_meets(e, beside) for e in faces):
                    continue
                base = 4 * min(abs(f - 0.28), abs(f - 0.72) + 0.05) + 2 * doorway
                base += min(3, sum(_meets(e, line) or _meets(line, (min(e[0], e[2]), min(e[1], e[3]), max(e[0], e[2]), max(e[1], e[3])))
                                   for e in drawn)) + 30 * sum(_meets(line, t) for t in texts)
                base += sum(30 * _meets(line, d["box"]) for d in mine)
                for share in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
                    mid = a + (b - a) * share
                    box = _number(way, mid, at, length, scale, left)
                    if box[k] < a or box[k + 2] > b or any(_meets(e, box) for e in faces):
                        continue
                    cost = base + 2 * abs(share - 0.5) + 6 * any(_meets(e, box) for e in drawn)
                    cost += 100 * sum(t[0] < box[2] and box[0] < t[2] and t[1] < box[3] and box[1] < t[3] for t in [*texts, *(d["box"] for d in mine)])
                    cost += sum(30 * _meets((d["a"], d["at"], d["b"], d["at"]) if d["way"] == "x" else (d["at"], d["a"], d["at"], d["b"]), box) for d in mine)
                    if best is None or cost < best[0] - 1e-9:
                        best = (cost, {"way": way, "a": a, "b": b, "at": at, "mid": mid, "box": box})
            if best:
                mine.append(best[1])
        out += mine
    return out
