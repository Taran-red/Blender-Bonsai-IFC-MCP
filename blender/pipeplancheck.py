"""The verifier's own check of pipes on drawings: the dashed outlines and the labels read back and compared with the pipes' meshes, point
by point; for elevations and sections with a picture of what is in front. Plain numpy; shares nothing with the generator (pipeplan.py, pipeviews.py)."""
import math
import re

import numpy as np

import pipecheck

NEAR = 0.15  # mm of paper: how far a drawn outline may be off
BESIDE = 5.0  # paper: a label without a line to its pipe stands no farther from it than this
NUM = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")


def _points(d):
    return np.array([float(n) for n in NUM.findall(d)]).reshape(-1, 2)


def read(root):
    """({a line's guid: its outline's closed rings}, [{"text", "box": (middle, half length, half height, way), "points_at", "line"}])."""
    outlines = {}
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") == "blender-mcp-overhead":
            for p in g.getElementsByTagName("path"):
                outlines.setdefault(g.getAttribute("data-line"), []).extend(_points(part) for part in p.getAttribute("d").split("M")[1:])
    return outlines, labels(root, "pipe")


def labels(root, kind):
    """The names of the pipes or the valves (kind) on a sheet, as read() gives them."""
    found = []
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") == f"blender-mcp-{kind}-label":
            t = g.getElementsByTagName("text")[0]
            said = "".join(c.data for c in t.childNodes)
            turn = re.search(r"rotate\(([-\d.]+)", t.getAttribute("transform"))
            a = math.radians(float(turn.group(1))) if turn else 0.0
            way = np.array([math.cos(a), math.sin(a)])
            foot = np.array([float(t.getAttribute("x")), float(t.getAttribute("y"))])
            leader = [_points(p.getAttribute("d"))[-1] for p in g.getElementsByTagName("path")]
            found.append({"text": said, "box": (foot + np.array([way[1], -way[0]]) * 0.72, 0.56 * len(said), 0.75, way),
                          "points_at": leader[0] if leader else None, "line": g.getAttribute("data-line")})
    return found


def beams(root):
    """{a beam's guid: its dashed outline's closed rings}."""
    out = {}
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") == "blender-mcp-overbeam":
            out.setdefault(g.getAttribute("data-beam"), []).extend(_points(part) for p in g.getElementsByTagName("path") for part in p.getAttribute("d").split("M")[1:])
    return out


def closed(mesh):
    """A pipe's mesh with a disc over each end that is open upwards or downwards: from above it reads as solid."""
    verts, faces = np.asarray(mesh[0], float), np.asarray(mesh[1], int)
    for m in pipecheck.mouths(verts, faces):
        if abs(m["facing"][2]) > 0.7:
            side = np.cross(m["facing"], (1.0, 0, 0))
            side /= np.linalg.norm(side)
            a = np.linspace(0, 2 * np.pi, 48, endpoint=False)
            rim = m["at"] + m["od"] / 2 * (np.outer(np.cos(a), side) + np.outer(np.sin(a), np.cross(m["facing"], side)))
            n = len(verts)
            faces = np.vstack([faces, [(n, n + 1 + i, n + 1 + (i + 1) % 48) for i in range(48)]])
            verts = np.vstack([verts, m["at"], rim])
    return verts, faces


def _paper(meshes, lo, hi, place):
    """The meshes' triangles that reach between two heights: (corners on paper n x 3 x 2, their heights n x 3)."""
    o = np.asarray(place(np.zeros(3)), float)
    m = np.stack([np.asarray(place(np.eye(3)[i] * 1000.0), float) - o for i in (0, 1)], 1) / 1000
    tri = np.concatenate([np.asarray(v, float)[np.asarray(f, int)] for v, f in meshes]) if meshes else np.zeros((0, 3, 3))
    tri = tri[(tri[:, :, 2].max(1) > lo) & (tri[:, :, 2].min(1) < hi)]
    return tri[:, :, :2] @ m.T + o, tri[:, :, 2]


def _covered(points, tri, z, lo, hi):
    """Is each paper point under (or over) a triangle, at a place where that is between the two heights?"""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    flat = np.abs(d) > 1e-9
    a, b, c, d, z = a[flat], b[flat], c[flat], d[flat], z[flat]
    out = np.zeros(len(points), bool)
    for i in range(0, len(points), 100):
        p = points[i:i + 100, None]
        u = ((b[:, 1] - c[:, 1]) * (p[..., 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (p[..., 1] - c[:, 1])) / d
        v = ((c[:, 1] - a[:, 1]) * (p[..., 0] - c[:, 0]) + (a[:, 0] - c[:, 0]) * (p[..., 1] - c[:, 1])) / d
        w = 1 - u - v
        at = u * z[:, 0] + v * z[:, 1] + w * z[:, 2]
        out[i:i + 100] = ((u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6) & (at > lo) & (at < hi)).any(1)
    return out


def _off(points, p, q):
    """Distance from each point to the nearest of the pieces p-q."""
    out, d = np.full(len(points), np.inf), q - p
    for i in range(0, len(points), 100):
        s = points[i:i + 100, None]
        t = np.clip(((s - p) * d).sum(2) / np.maximum((d ** 2).sum(1), 1e-12), 0, 1)
        out[i:i + 100] = np.linalg.norm(s - p - t[..., None] * d, axis=2).min(1)
    return out


def _pieces(rings):
    return np.concatenate([r[:-1] for r in rings]), np.concatenate([r[1:] for r in rings])


def along(rings, step=0.5):
    """Points along drawn rings, with the way square to the line there."""
    points, square = [], []
    for a, b in zip(*_pieces(rings)):
        size = float(np.linalg.norm(b - a))
        if size < 1e-6:
            continue
        k = (np.arange(max(1, int(size / step))) + 0.5) / max(1, int(size / step))
        points.append(a + (b - a) * k[:, None])
        square.append(np.repeat([[-(b - a)[1] / size, (b - a)[0] / size]], len(k), 0))
    return np.concatenate(points), np.concatenate(square)


def outline_problems(rings, meshes, lo, hi, place, cap=closed):
    """What is wrong with the dashed outline of one line of pipe between two heights; of a beam without cap, which fills pipes' open ends."""
    tri, z = _paper([cap(m) for m in meshes] if cap else meshes, lo, hi, place)
    e, f = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    wide = np.abs(e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]) > 1e-5  # the side of a riser covers nothing
    tri, z = tri[wide], z[wide]
    seen = np.concatenate([tri.reshape(-1, 2), tri.mean(1)])
    height = np.concatenate([z.reshape(-1), z.mean(1)])
    seen = seen[(height > lo + 0.5) & (height < hi - 0.5)]
    if not rings:
        return ["isn't drawn above the cut"] if len(seen) else []
    if not len(seen):
        return ["is drawn above the cut, where it has nothing"]
    p, q = _pieces(rings)
    seen = np.unique(np.round(seen, 2), axis=0)
    x, y = seen[:, :1], seen[:, 1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        hit = ((p[:, 1] > y) != (q[:, 1] > y)) & (x < p[:, 0] + (q[:, 0] - p[:, 0]) * (y - p[:, 1]) / (q[:, 1] - p[:, 1]))
    outside = seen[hit.sum(1) % 2 == 0]
    problems = []
    if len(outside) and (_off(outside, p, q) > NEAR).any():
        problems.append(f"its dashed outline misses {(_off(outside, p, q) > NEAR).sum() / len(seen):.0%} of it")
    points, square = along(rings)
    one, two = (_covered(points + s * square * NEAR, tri, z, lo, hi) for s in (-1, 1))
    wrong = float((one == two).mean())  # an outline has the pipe on one side and nothing on the other
    if wrong > 0.05:
        problems.append(f"{wrong:.0%} of its dashed outline is in the wrong place")
    return problems


def meet(p, q):
    """Do two turned boxes (middle, half length, half height, way) overlap?"""
    turn = lambda w: np.array([-w[1], w[0]])  # noqa: E731
    for axis in (p[3], turn(p[3]), q[3], turn(q[3])):
        if abs((p[0] - q[0]) @ axis) >= sum(b[1] * abs(axis @ b[3]) + b[2] * abs(axis @ turn(b[3])) for b in (p, q)):
            return False
    return True


def label_problems(found, runs, lo, hi, place, words, lines=(), from_words=False):
    """What is wrong with a plan's pipe labels. runs: {guid: {"text": what its label should say, "meshes", "wanted": must it have one}},
    or for a view with "seen" (what sight() found of it, or None) instead of "meshes"; words: the boxes of other words and numbers; lines: other lines nobody may draw through the words, (point, point);
    from_words: a label stands as far off as the nearest of its words, not as their middle (names beside a tank, not along a pipe)."""
    problems, seen, on = [], set(), {}
    for g, r in runs.items():
        if "seen" in r:
            tri = np.zeros((0, 3, 2)) if r["seen"] is None else r["seen"]
            z = np.zeros((len(tri), 3))
        else:
            tri, z = _paper(r["meshes"], lo, hi, place)
        if len(tri):
            on[g] = (tri, z, np.concatenate([tri[:, 0], tri[:, 1]]), np.concatenate([tri[:, 1], tri[:, 2]]))
    for i, t in enumerate(found):
        at, near = (t["box"][0] if t["points_at"] is None else t["points_at"])[None], BESIDE if t["points_at"] is None else 0.5
        if from_words and t["points_at"] is None:
            at, near = t["box"][0] + np.linspace(-1, 1, 21)[:, None] * t["box"][1] * t["box"][3], BESIDE / 2
        far = {g: 0.0 if _covered(at, tri, z, -np.inf, np.inf).any() else float(_off(at, p, q).min()) for g, (tri, z, p, q) in on.items()}
        if not far or min(far.values()) > near:
            problems.append(f"the label {t['text']!r} stands beside nothing")
            continue
        least = min(far.values())
        mine = [g for g, d in far.items() if d <= least + 0.05]
        right = [g for g in mine if runs[g]["text"] == t["text"]]
        if not right:
            problems.append(f"the label {t['text']!r} stands beside {runs[mine[0]]['text']}")
        elif right[0] in seen:
            problems.append(f"{t['text']} is labelled twice")
        seen.update(right[:1])
        problems += [f"the labels {t['text']!r} and {o['text']!r} are drawn over each other" for o in found[i + 1:] if meet(t["box"], o["box"])]
        if any(meet(t["box"], w) for w in words):
            problems.append(f"the label {t['text']!r} is drawn over a number, a name or a tag")
        for a, b in lines:
            a, b = np.asarray(a, float), np.asarray(b, float)
            size = float(np.linalg.norm(b - a))
            if size > 1e-6 and meet((t["box"][0], 0.9 * t["box"][1], 0.7 * t["box"][2], t["box"][3]), ((a + b) / 2, size / 2, 0.01, (b - a) / size)):
                problems.append(f"a dimension line runs through the label {t['text']!r}")
                break
    problems += [f"no label at {r['text']} (without room for it, draw at a larger scale)" for g, r in runs.items() if r["wanted"] and g in on and g not in seen]
    return problems


def sight(parts, place, hi, step=0.15):
    """What a view shows of each part: {key: triangles on paper that cover its visible pixels}, without the keys that don't show. parts:
    {key: (verts, faces)}, the third axis towards the viewer; hi: where a section cuts, nothing beyond it counts. A picture of the
    view in pixels of `step` mm of paper, each pixel taken by the part nearest to the viewer."""
    keys = [k for k, (_, f) in parts.items() if len(f)]
    if not keys:
        return {}
    o = np.asarray(place(np.zeros(3)), float)
    m = np.stack([np.asarray(place(np.eye(3)[i] * 1000.0), float) - o for i in (0, 1)], 1) / 1000
    tri, owner = [], []
    for n, k in enumerate(keys):
        v, f = np.asarray(parts[k][0], float), np.asarray(parts[k][1], int)
        tri.append(np.concatenate([v[:, :2] @ m.T + o, v[:, 2:]], 1)[f])
        owner.append(np.full(len(f), n))
    tri, owner = np.concatenate(tri), np.concatenate(owner)
    near = tri[:, :, 2].min(1) < hi
    tri, owner = tri[near], owner[near]
    if not len(tri):
        return {}
    corner = tri[:, :, :2].min((0, 1)) - step
    tri[:, :, :2] = (tri[:, :, :2] - corner) / step
    wide, high = np.ceil(tri[:, :, :2].max((0, 1))).astype(int) + 1
    depth, who = np.full(wide * high, -np.inf), np.full(wide * high, -1)
    first = np.floor(tri[:, :, :2].min(1)).astype(int)
    size = np.ceil(tri[:, :, :2].max(1)).astype(int) - first + 1
    group = np.ceil(np.log2(np.maximum(size, 1))).astype(int)  # triangles of about the same size together
    for w, h in np.unique(group, axis=0):
        mine = np.flatnonzero((group == (w, h)).all(1))
        w, h = min(2 ** int(w), wide), min(2 ** int(h), high)
        gx, gy = (q.ravel() for q in np.meshgrid(np.arange(w), np.arange(h)))
        for i in range(0, len(mine), max(1, 2_000_000 // (w * h))):
            some = mine[i:i + max(1, 2_000_000 // (w * h))]
            x, y = first[some, :1] + gx, first[some, 1:] + gy
            a, b, c = (tri[some, j][:, :, None] for j in range(3))
            d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
            with np.errstate(divide="ignore", invalid="ignore"):
                s = ((b[:, 1] - c[:, 1]) * (x + 0.5 - c[:, 0]) + (c[:, 0] - b[:, 0]) * (y + 0.5 - c[:, 1])) / d
                t = ((c[:, 1] - a[:, 1]) * (x + 0.5 - c[:, 0]) + (a[:, 0] - c[:, 0]) * (y + 0.5 - c[:, 1])) / d
                z = s * a[:, 2] + t * b[:, 2] + (1 - s - t) * c[:, 2]
                hit = (s >= 0) & (t >= 0) & (s + t <= 1) & (z < hi) & (x < wide) & (y < high)
            at, z, of = (y * wide + x)[hit], z[hit], np.repeat(owner[some], hit.sum(1))
            order = np.argsort(z, kind="stable")
            at, z, of = at[order], z[order], of[order]
            better = z > depth[at]
            depth[at[better]], who[at[better]] = z[better], of[better]  # the last one written is the nearest
    who, out = who.reshape(high, wide), {}
    for n, k in enumerate(keys):
        mine = np.pad(who == n, ((0, 0), (1, 1))).astype(int)
        y, x0 = np.nonzero(np.diff(mine, axis=1) == 1)
        x1 = np.nonzero(np.diff(mine, axis=1) == -1)[1]
        if len(y):  # each row of pixels as two triangles
            p = np.stack([np.stack([x0, y], 1), np.stack([x1, y], 1), np.stack([x1, y + 1], 1), np.stack([x0, y + 1], 1)], 1) * step + corner
            out[k] = np.concatenate([p[:, [0, 1, 2]], p[:, [0, 2, 3]]])
    return out


def area(tri):
    e, f = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    return float(np.abs(e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]).sum() / 2)


def pointing_at_nothing(found, runs, lo, hi, place, lines):
    """The labels whose pipe isn't drawn where they stand: something hides it. lines: everything the plan draws, (point, point)."""
    out = []
    p, q = (np.array([ln[k] for ln in lines], float).reshape(-1, 2) for k in (0, 1))
    for t in found:
        r = next((r for r in runs.values() if r["text"] == t["text"]), None)
        tri = _paper(r["meshes"], lo, hi, place)[0] if r else ()
        if not len(tri):
            continue
        at = t["box"][0] if t["points_at"] is None else t["points_at"]
        corners = np.unique(np.round(tri.reshape(-1, 2), 1), axis=0)
        far = np.linalg.norm(corners - at, axis=1)
        near = corners[far < far.min() + 15]  # along the pipe there
        by = (np.maximum(p, q) > near.min(0) - 0.5).all(1) & (np.minimum(p, q) < near.max(0) + 0.5).all(1)
        if not by.any() or _off(near, p[by], q[by]).min() > 0.3:
            out.append(t["text"])
    return out


def ink(gray, px, points):
    """Share of these paper points that are dark on the rendered sheet."""
    dark = 0
    for p in points:
        x, y = (int(round(float(v))) for v in px(p))
        near = gray[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
        dark += near.size > 0 and near.min() < 0.85
    return dark / max(1, len(points))


def word_ink(gray, px, box):
    """Share of a label's box that is dark on the rendered sheet: about a fifth for words, nothing when they are missing, nearly all on
    something black."""
    middle, half, high, way = box
    side, dark = np.array([-way[1], way[0]]), []
    for i in np.linspace(-0.9, 0.9, 60):
        for j in np.linspace(-0.8, 0.8, 9):
            x, y = (int(round(float(v))) for v in px(middle + i * half * way + j * high * side))
            if 0 <= y < gray.shape[0] and 0 <= x < gray.shape[1]:
                dark.append(gray[y, x] < 0.7)
    return float(np.mean(dark)) if dark else 0.0


def levels(pieces):
    """The stretches of a line of pipe that stay at one height: [(height of the centre, [keys of its straight pieces])]. pieces: {key: (the piece's
    open mouths, is it a straight one)}. Pieces belong together when their measured mouths meet, unless something that climbs is between them."""
    import pipecheck as pc
    height, climbs = {}, set()
    for k, (mouths, straight) in pieces.items():
        if straight and len(mouths) >= 2:
            a, b = max(((m["at"], o["at"]) for m in mouths for o in mouths), key=lambda e: np.linalg.norm(e[0] - e[1]))
            if abs(a[2] - b[2]) < 1:
                height[k] = (a[2] + b[2]) / 2
            else:
                climbs.add(k)
    of = {k: k for k in pieces if k not in climbs}

    def root(k):
        while of[k] != k:
            k = of[k]
        return k
    for a, b in pc.joints({k: pieces[k][0] for k in of})[0]:
        of[root(a)] = root(b)
    out = []
    for k, z in height.items():
        mine = next((s for s in out if s[1] == root(k) and abs(s[0] - z) < 1), None)
        if mine:
            mine[2].append(k)
        else:
            out.append((z, root(k), [k]))
    return [(float(z), keys) for z, _, keys in out]
