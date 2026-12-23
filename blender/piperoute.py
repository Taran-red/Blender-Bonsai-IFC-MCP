"""A way round for a pipe run that hits something: the shortest line with few bends that keeps clear of everything, as `via` moves for the job.
Only a suggestion: the job's author decides, and the verifier measures the result like any other pipe. Pure numpy, in mm."""
import heapq
import itertools
import math

import numpy as np

import piping

GAP = 50.0  # kept free round the pipe, half of it on the inside of a bend
BEND = 500.0  # a bend is worth this much more pipe
HOLE = 5000.0  # and a hole in a wall, floor or roof this much
THICK = 1200.0  # the furthest through one of those, gaps included
ASIDE = 2500.0  # how far from the run as it is to look
EAGER = ((1.0, 1500), (1.5, 4000), (3.0, 12000))  # how much it heads straight for the end, and how many places it may look at: first for the best way, then for a good one
WAYS = np.concatenate([np.eye(3), -np.eye(3)])


def solid(verts, faces, host=False, near=None):
    """Something to keep clear of. host: a wall, floor or roof, which a straight may cross. near: 0 or 1 for what the run's start or end
    is fixed to, which doesn't count right at that end."""
    verts, faces = np.asarray(verts, float), np.asarray(faces, int)
    return {"tri": verts[faces], "lo": verts.min(0), "hi": verts.max(0), "host": host, "near": near}


def along(line, half):
    """A run's line as boxes to keep clear of, for the runs after it."""
    corner = np.array([[(i >> k & 1) * 2 - 1 for k in range(3)] for i in range(8)]) * half
    faces = np.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])
    return [solid((np.minimum(p, q) + np.maximum(p, q)) / 2 + corner + np.sign(corner) * np.abs(q - p) / 2, faces) for p, q in zip(line, line[1:])]


def touches(tri, lo, hi):
    """Whether any of these triangles comes into a box (separating axes)."""
    tri = tri[np.all(tri.min(1) < hi, 1) & np.all(tri.max(1) > lo, 1)]
    if not len(tri):
        return False
    half, t = (hi - lo) / 2, tri - (lo + hi) / 2
    edge = t[:, [1, 2, 0]] - t
    normal = np.cross(edge[:, 0], edge[:, 1])
    meets = np.abs((normal * t[:, 0]).sum(1)) <= np.abs(normal) @ half
    for e, k in itertools.product(range(3), range(3)):
        axis = np.cross(np.eye(3)[k], edge[:, e])
        at = (t * axis[:, None]).sum(2)
        reach = np.abs(axis) @ half
        meets &= (at.min(1) <= reach) & (at.max(1) >= -reach)
    return bool(meets.any())


def middle(line, radius, step=25.0):
    """Places along a run's middle line, round its bends."""
    out, here = [], line[0]
    for a, b, c in zip(line, line[1:], line[2:]):
        one, two = (b - a) / np.linalg.norm(b - a), (c - b) / np.linalg.norm(c - b)
        angle = math.acos(max(-1.0, min(1.0, float(one @ two))))
        cut = radius * math.tan(angle / 2)
        begin, side = b - one * cut, two - one * (one @ two)
        out += list(np.linspace(here, begin, int(np.linalg.norm(begin - here) // step) + 2))
        if angle > 1e-6:
            side = side / np.linalg.norm(side)
            out += [begin + radius * (one * math.sin(t) + side * (1 - math.cos(t))) for t in np.linspace(0, angle, int(radius * angle // step) + 2)]
        here = b + two * cut
    return np.array(out + list(np.linspace(here, line[-1], int(np.linalg.norm(line[-1] - here) // step) + 2)))


def runs_into(line, size, one):
    """Whether a run, as thick as its pipe, comes into a solid or a space to keep free."""
    half = 0.8 * size["od"] / 2  # a square inside the round pipe, more or less
    at = middle(line, size["radius"])
    at = at[np.all(at + half > one["lo"], 1) & np.all(at - half < one["hi"], 1)]
    return any(touches(one["tri"], p - half, p + half) for p in at)


def half_width(size):
    """Half the side of the square that has to be free round the middle line: wide enough for a bend that cuts its corner too."""
    od, r = size["od"], size["radius"]
    return max(od / 2 + GAP, r - (r - od / 2 - GAP / 2) / math.sqrt(2))


def _axis(way):
    """Which of WAYS a direction is, or None."""
    k = int(np.argmax(WAYS @ way))
    return k if WAYS[k] @ way > 1 - 1e-6 else None


def way_round(a, da, b, db, size, hold, out, solids, limits, open_below=0.0):
    """Corner points of a run from `a` (leaving along da) to `b` (whose open end faces db), clear of the solids, or None. hold: what sits on
    each end before the first bend may start; out: how far straight out of each end, or None. limits: the corners of the room to look in.
    open_below: what a level mm costs extra where something is below it, so that no support can stand there."""
    r, w = size["radius"], half_width(size)
    least = [hold[k] + r + piping.STUB if out[k] is None else float(out[k]) for k in (0, 1)]
    low, high = (np.asarray(v, float) for v in limits)
    solids = [s for s in solids if np.all(s["lo"] < high + w) and np.all(s["hi"] > low - w)]
    los, his = (np.array([s[k] for s in solids]).reshape(-1, 3) for k in ("lo", "hi"))
    ends = [np.asarray(a, float) + da * least[0], np.asarray(b, float) + db * least[1]]
    lines = []
    for k in range(3):  # every place where something begins or ends, and the ends' own
        at = [e[k] for e in (a, b, *ends)] + [v for s in solids for v in (math.floor((s["lo"][k] - w - 1) / 10) * 10, math.ceil((s["hi"][k] + w + 1) / 10) * 10)
                                             if low[k] <= v <= high[k]]
        lines.append(np.unique(np.round(at, 3)))
    known = {}

    def free(p, q, pad=None, but=None):
        """None when something is in the way from p to q, otherwise whether a wall, floor or roof is."""
        lo, hi = np.minimum(p, q) - (w if pad is None else pad), np.maximum(p, q) + (w if pad is None else pad)
        key = (*lo, *hi, but)
        if key not in known:
            known[key], hit = False, np.nonzero(np.all(los < hi, 1) & np.all(his > lo, 1))[0]
            for s in sorted((solids[i] for i in hit), key=lambda s: s["host"]):
                if (but is None or s["near"] != but) and touches(s["tri"], lo, hi):
                    known[key] = True if s["host"] else None
                    break
        return known[key]

    under = [s for s in solids if not s["host"]] if open_below else []

    def covered(p, i, sign):
        """The stretches of a level straight from p that have something below them: [from, to] in mm along it."""
        out, j = [], 1 - i
        for s in under if i < 2 else ():
            if s["lo"][j] - w < p[j] < s["hi"][j] + w and s["lo"][2] < p[2]:
                one, two = sorted(((s["lo"][i] - p[i]) * sign, (s["hi"][i] - p[i]) * sign))
                if two > 0:
                    out.append([max(one, 0.0), two])
        merged = []
        for one, two in sorted(out):
            if merged and one <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], two)
            else:
                merged.append([one, two])
        return merged

    def leg(p, k, start, but=None):
        """The places a straight from p along WAYS[k] can reach: (place, length, what it costs on top). start: none of it may be in a wall
        before this."""
        i, sign = k % 3, 1 if k < 3 else -1
        shade = covered(p, i, sign)
        stops = [v for v in (lines[i] if sign > 0 else lines[i][::-1]) if (v - p[i]) * sign > 0.01]
        here, holes, since, last = p, 0, None, 0.0
        for v in stops:
            nxt = p.copy()
            nxt[i] = v
            far, was = abs(v - p[i]), abs(here[i] - p[i])
            wall = free(here, nxt, but=but if far <= start + 0.01 else None)
            if wall is None:
                return
            if wall:
                if since is None:
                    since, holes = was, holes + 1
                    if was < start - w:
                        return
                last = far
                if far - since > THICK:
                    return
            else:
                since = None
            if not wall and (not holes or far - last >= r - w):
                yield nxt, far, holes * HOLE + open_below * sum(max(0.0, min(two, far) - one) for one, two in shade)
            here = nxt

    aims = {}
    kb = _axis(-np.asarray(db, float))
    if kb is None:
        if free(b, ends[1], but=1) is not None:
            aims[tuple(np.round(ends[1], 3))] = least[1]
    else:  # anywhere straight out from the end, as far as that is free
        if free(b, ends[1], but=1) is not None:
            aims[tuple(np.round(ends[1], 3))] = least[1]
            if out[1] is None:
                for p, far, extra in leg(ends[1], (kb + 3) % 6, 0.0):
                    aims[tuple(np.round(p, 3))] = least[1] + far + extra
    if not aims or free(a, ends[0], but=0) is None:
        return None
    toll = min(cost - (least[1] if kb is None else float(np.abs(np.array(p) - b).sum())) for p, cost in aims.items())  # holes the end needs anyway

    def guess(p, k):
        """The least that is still to come: the way there, that toll, and the bends it can't do without."""
        if kb is None:
            return float(np.linalg.norm(p - b)) + toll
        off = np.abs(p - b)
        turns = {i for i in range(3) if off[i] > 0.01 and i != k % 3} if k < 6 else set()
        if k < 6:
            turns = len(turns) + (1 if turns or k % 3 != kb % 3 else 0) if k % 3 == kb % 3 else len(turns | {kb % 3})
        return float(off.sum()) + toll + BEND * (turns or 0)
    for eager, tries in EAGER:
        line, over = _search(np.asarray(a, float), np.asarray(da, float), np.asarray(b, float), np.asarray(db, float), ends[0], least[0],
                             out[0] is None, r, aims, leg, lambda p, k: eager * guess(p, k), tries)  # noqa: B023
        if line is not None:
            return None if piping._trouble(line, r, hold) else line
        if over:
            return None  # it has seen everything there is
    return None


def _search(a, da, b, db, begin, first, longer, r, aims, leg, guess, tries):
    """The cheapest line by A*: (its corner points or None, whether there was nothing left to look at)."""
    queue, tick, best, back, ka = [], itertools.count(), {}, {}, _axis(da)

    def push(p, k, cost, came):
        key = (tuple(np.round(p, 3)), k)
        if cost < best.get(key, math.inf) - 1e-6:
            best[key], back[key] = cost, came
            heapq.heappush(queue, (cost + (0 if k == 7 else guess(p, k)), -cost, next(tick), key, p, cost))

    push(begin, 6 if ka is None else ka, first, None)
    if ka is not None and longer:
        for p, far, extra in leg(begin, ka, 0.0):
            push(p, ka, first + far + extra, None)
    done = None
    for _ in range(tries):
        if not queue:
            return None, True
        *_, key, p, cost = heapq.heappop(queue)
        if cost > best[key] + 1e-6:
            continue
        if key[1] == 7:
            done = key
            break
        way = da if key[1] == 6 else WAYS[key[1]]
        if key[0] in aims:
            turn = float(way @ -db)
            if turn > -1e-6:
                push(p, 7, cost + aims[key[0]] + (0 if turn > 1 - 1e-6 else BEND), key)
        for k in range(6):
            if (k % 3 != key[1] % 3) if key[1] < 6 else WAYS[k] @ way > -1e-6:
                for q, far, extra in leg(p, k, r):
                    if far >= 2 * r:
                        push(q, k, cost + far + BEND + extra, key)
    if done is None:
        return None, False
    pts, key = [b], back[done]
    while key is not None:
        pts.append(np.array(key[0]))
        key = back[key]
    if ka is None:
        pts[-1] = begin
    return piping._tidy([a, *pts[::-1]]), False


def as_moves(line, a, da, b, db, radius, hold, out):
    """The fewest `via` moves that make piping.route draw this line."""
    def same(moves):
        try:
            got = piping.route(a, da, b, db, moves, radius, hold, out)
        except ValueError:
            return False
        return len(got) == len(line) and np.allclose(got, line, atol=0.01)

    moves, first = [], out[0] is not None or _axis(np.asarray(da, float)) is None
    for i, (p, q) in enumerate(zip(line, line[1:-1])):
        if i == 0 and first:
            continue  # straight out of the end, by itself
        k = int(np.argmax(np.abs(q - p)))
        moves.append({"xyz"[k]: float(q[k])} if np.abs(np.delete(q - p, k)).max() < 0.01 else {"at": q})
    if not same(moves):
        moves = [{"at": q} for q in line[1:-1]]
        if not same(moves):
            return None
    for n in range(len(moves)):  # what the rest makes by itself can go
        for some in itertools.combinations(moves, n):
            if same(list(some)):
                return list(some)
    return moves
