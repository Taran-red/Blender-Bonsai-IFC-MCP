"""What an elevation or a section shows of the pipes, so that only what can be seen gets a name there.

A view here is a model turned so that its first axis runs right, its second up and its third towards the viewer, world mm. Points along
each pipe are tested against every triangle in front of them. The verifier paints its own picture of the view instead (sight() in
pipeplancheck.py) and shares no code with this."""
import numpy as np

import pipeplan

LEAST = 1.5  # mm of paper: a shorter piece of pipe is named like a pipe seen on its end, with a line to it
GLIMPSE = 2.5  # paper: a line that shows no more than this, through a gap in what hides it, has no name
STEP = 0.5  # paper: between the points tested along a pipe


def turned(verts, plane):
    """World points (mm) as the view with this plane (4 x 4, metres) sees them; what a section cuts away is above 0 on the third axis."""
    plane = np.asarray(plane, float)
    return (np.asarray(verts, float).reshape(-1, 3) - plane[:3, 3] * 1000) @ plane[:3, :3]


class Blockers:
    """Everything that can stand in front of a pipe. parts: [(key, verts, faces)], as the view sees them."""

    def __init__(self, parts):
        parts = [(k, np.asarray(v, float), np.asarray(f, int)) for k, v, f in parts if len(f)]
        self.tri = np.concatenate([v[f] for _, v, f in parts]) if parts else np.zeros((0, 3, 3))
        self.key = np.concatenate([np.full(len(f), k, object) for k, _, f in parts]) if parts else np.zeros(0, object)
        self.lo, self.hi = self.tri.min(1), self.tri.max(1)

    def hidden(self, points, own, hi):
        """Does anything but its own parts stand in front of each point, behind the plane at height hi?"""
        points = np.asarray(points, float).reshape(-1, 3)
        out = np.zeros(len(points), bool)
        if not len(points) or not len(self.tri):
            return out
        near = (self.lo[:, :2] <= points[:, :2].max(0)).all(1) & (self.hi[:, :2] >= points[:, :2].min(0)).all(1) & (self.hi[:, 2] > points[:, 2].min() + 1)
        near &= (self.lo[:, 2] < hi) & ~np.isin(self.key, list(own))
        a, b, c = (self.tri[near, i] for i in range(3))
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        a, b, c, d = (x[np.abs(d) > 1e-6] for x in (a, b, c, d))
        for i in range(0, len(points), 50):
            p = points[i:i + 50, None]
            u = ((b[:, 1] - c[:, 1]) * (p[..., 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (p[..., 1] - c[:, 1])) / d
            v = ((c[:, 1] - a[:, 1]) * (p[..., 0] - c[:, 0]) + (a[:, 0] - c[:, 0]) * (p[..., 1] - c[:, 1])) / d
            w = 1 - u - v
            at = u * a[:, 2] + v * b[:, 2] + w * c[:, 2]
            out[i:i + 50] = ((u >= 0) & (v >= 0) & (w >= 0) & (at > p[..., 2] + 1) & (at < hi)).any(1)
        return out

    def buried(self, points, own, hi):
        """Is each point inside something that the plane at height hi cuts there? The cut face then covers it, unless its own parts are cut there too."""
        points = np.asarray(points, float).reshape(-1, 3) + (0.0137, 0.0071, 0)  # off the edges that two triangles share
        out = np.zeros(len(points), bool)
        near = (self.lo[:, 2] < hi) & (self.lo[:, :2] <= points[:, :2].max(0)).all(1) & (self.hi[:, :2] >= points[:, :2].min(0)).all(1) if len(points) and len(self.tri) else np.zeros(0, bool)
        if not near.any():
            return out
        tri, keys = self.tri[near], self.key[near]
        a, b, c = (tri[:, i] for i in range(3))
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        ok = np.abs(d) > 1e-6
        a, b, c, d, keys = a[ok], b[ok], c[ok], d[ok], keys[ok]
        for i, p in enumerate(points):
            u = ((b[:, 1] - c[:, 1]) * (p[0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (p[1] - c[:, 1])) / d
            v = ((c[:, 1] - a[:, 1]) * (p[0] - c[:, 0]) + (a[:, 0] - c[:, 0]) * (p[1] - c[:, 1])) / d
            hit = (u >= 0) & (v >= 0) & (u + v <= 1)
            hit &= u * a[:, 2] + v * b[:, 2] + (1 - u - v) * c[:, 2] < hi
            turns = {}  # a closed solid whose faces below the plane don't cancel out is cut here
            for k, s in zip(keys[hit], np.sign(d[hit])):
                turns[k] = turns.get(k, 0) + s
            cut = {k for k, n in turns.items() if n}
            out[i] = bool(cut) and not cut & set(own)
        return out


def _some(verts, faces, most=60):
    """Points spread over a part's surface."""
    middles = np.asarray(verts, float)[np.asarray(faces, int)].mean(1)
    return middles[::max(1, len(middles) // most)]


def _shows(verts, faces, blockers, own, spot, hi):
    """How far what can be seen of a part reaches on paper: points all over its triangles, which can be as long as the part."""
    tri = np.asarray(verts, float)[np.asarray(faces, int)]
    size = max(np.linalg.norm(np.subtract(spot(t[i]), spot(t[i - 1]))) for t in tri[::max(1, len(tri) // 200)] for i in range(3))
    n = int(np.clip(np.ceil(size / STEP), 1, 40))
    tri = tri[::max(1, len(tri) // max(8, 6000 // ((n + 1) * (n + 2) // 2)))]
    share = np.array([(i, j, n - i - j) for i in range(n + 1) for j in range(n + 1 - i)]) / n
    points = np.einsum("pc,tcx->tpx", share, tri).reshape(-1, 3)
    points = points[points[:, 2] < hi - 1]
    points = points[~blockers.hidden(points, own, hi)]
    return float(np.ptp([spot(p) for p in points], axis=0).max()) if len(points) else 0.0


def places(line, blockers, spot, hi):
    """Where a line of pipe can be named in a view: {"straights": [(end, end, half its width)], "spots": [(point, half)]} on paper, as
    pipeplan.place() takes them. line: one of pipeplan.collect(), turned; spot: view mm -> paper; hi: 0 for a section, else infinite."""
    scale, own = 1000 / np.linalg.norm(np.subtract(spot((1000.0, 0, 0)), spot((0.0, 0, 0)))), set(line["ids"])
    straights, spots, rest, ends, covered, thick = [], [], [], False, False, 0.0
    for verts, faces, straight in line["parts"]:
        if verts[:, 2].min() >= hi - 1:
            continue
        if not straight:
            rest.append((verts, faces))
            continue
        middle = (verts.max(0) + verts.min(0)) / 2
        way = np.linalg.svd(verts - verts.mean(0), full_matrices=False)[2][0]
        along = (verts - middle) @ way
        half = float(np.linalg.norm((verts - middle) - along[:, None] * way, axis=1).max())
        a, b = middle + way * along.min(), middle + way * along.max()
        size = float(np.linalg.norm((b - a)[:2]))
        if np.ptp(along) < 2 * half or size < 2 * half:  # a stub, or a pipe seen on its end
            front = np.array([*middle[:2], min(verts[:, 2].max(), hi) - 1])
            if not blockers.hidden(front, own, hi)[0]:
                spots.append((tuple(spot(middle)), half / scale))
                ends = True
            continue
        n = max(2, int(size / scale / STEP))
        k = (np.arange(n) + 0.5) / n
        points = a + (b - a) * k[:, None]
        there = points[:, 2] - half < hi - 1  # the rest of it a section cuts away
        points[:, 2] = np.minimum(points[:, 2], hi - 1)
        seen = np.concatenate([[False], there & ~blockers.hidden(points, own, hi), [False]])
        covered |= not seen[1:-1].all()
        thick = max(thick, 2 * half / scale * seen.any())
        change = np.flatnonzero(seen[1:] != seen[:-1])
        for i, j in zip(change[::2], change[1::2]):
            p, q = (tuple(spot(a + (b - a) * x / n)) for x in (i, j))
            if np.linalg.norm(np.subtract(p, q)) >= LEAST:
                straights.append((p, q, half / scale))
            else:
                spots.append((tuple(np.add(p, q) / 2), half / scale))
    lengths = np.array([q for a, b, _ in straights for q in (a, b)] + [q for q, _ in spots])
    if len(lengths) and covered and not ends and max(thick, np.ptp(lengths, axis=0).max()) < GLIMPSE:
        return {"straights": [], "spots": []}
    for verts, faces in rest if not straights and not spots else ():  # only a bend, a flange or a tee of it shows
        points = _some(verts, faces)
        points = points[points[:, 2] < hi - 1]
        hidden = blockers.hidden(points, own, hi)
        points = points[~hidden]
        if len(points) and not (hidden.any() and _shows(verts, faces, blockers, own, spot, hi) < GLIMPSE):
            best = points[np.argmin(np.linalg.norm(points[:, :2] - points[:, :2].mean(0), axis=1))]
            spots.append((tuple(spot(best)), 0.2))
            break
    return {"straights": straights, "spots": spots}


def box_of(key, mesh, blockers, spot, hi, cut=False):
    """What a view shows of one part (or of several: key is then the set of theirs), on paper: (its corners (x0, y0, x1, y1), a point of it), or None when that is less than a fifth of it.
    cut: a fifth of what the plane at hi leaves of it, and what is inside something cut there doesn't show."""
    points = _some(*mesh, most=150)
    seen = points[:, 2] < hi - 1
    own, left = key if isinstance(key, set) else {key}, seen.sum() if cut else len(seen)
    seen[seen] = ~blockers.hidden(points[seen], own, hi)
    if cut and seen.any() and np.isfinite(hi):
        seen[seen] = ~blockers.buried(points[seen], own, hi)
    if not left or seen.sum() < 0.2 * left:
        return None
    show = np.array([spot(p) for p in points[seen]])
    paper = np.array([spot(p) for p in mesh[0]]) if seen.all() else show
    return (*map(float, paper.min(0)), *map(float, paper.max(0))), pipeplan.nearest_middle(show)
