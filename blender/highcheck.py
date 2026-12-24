"""The verifier's own look at windows and doors above a plan's cut (highwindows.py draws them): where the wall is solid at the cut and open at the
height of the window, measured by slicing the wall's finished mesh. Plain numpy; shares no code with what draws them."""
import re

import numpy as np

import pipeplancheck as pk

EDGE = 0.15  # mm of paper either side of a line that aren't judged


def read(root):
    """{a window's guid: {"gap", "frame": closed rings on paper}} of a sheet."""
    out = {}
    for g in root.getElementsByTagName("g"):
        if g.getAttribute("class") == "blender-mcp-high":
            one = out.setdefault(g.getAttribute("data-window"), {"gap": [], "frame": []})
            for p in g.getElementsByTagName("path"):
                for run in p.getAttribute("d").split("M")[1:]:
                    one[p.getAttribute("class")].append(np.array(re.findall(r"-?[\d.]+", run), float).reshape(-1, 2))
    return out


def slice_at(mesh, z):
    """A mesh cut at a height: its outline as pieces of line, n x 2 x 2."""
    tri = np.asarray(mesh[0], float)[np.asarray(mesh[1], int)]
    d = tri[:, :, 2] - z
    d[d == 0] = 1e-7
    tri, d = (x[(d > 0).any(1) & (d < 0).any(1)] for x in (tri, d))
    out = []
    for t, h in zip(tri, d):
        ends = [t[i, :2] + (t[j, :2] - t[i, :2]) * h[i] / (h[i] - h[j]) for i, j in ((0, 1), (1, 2), (2, 0)) if (h[i] > 0) != (h[j] > 0)]
        out.append(ends)
    return np.array(out, float).reshape(-1, 2, 2)


def inside(points, pieces):
    """Is each point inside the outline these pieces make?"""
    if not len(pieces):
        return np.zeros(len(points), bool)
    p, q = pieces[:, 0], pieces[:, 1]
    x, y = points[:, :1], points[:, 1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        hit = ((p[:, 1] > y) != (q[:, 1] > y)) & (x < p[:, 0] + (q[:, 0] - p[:, 0]) * (y - p[:, 1]) / (q[:, 1] - p[:, 1]))
    return hit.sum(1) % 2 == 1


def problems(drawn, openings, lo, hi, place):
    """What is wrong with one plan. openings: {guid: {"name", "window": mesh, "wall": mesh or None}} of all windows and doors, world mm; lo, hi: the plan's
    cut and the next floor; place: world mm -> paper."""
    out, high = [], {}
    for guid, w in openings.items():
        low = w["window"][0][:, 2].min()
        if lo <= low < hi:
            high[guid] = w
    out += ["a dashed window belongs to no window above the cut" for g in drawn if g not in high]
    for guid, w in high.items():
        if guid not in drawn:
            out.append(f"{w['name']} is above the cut and isn't drawn")
            continue
        out += [f"{w['name']}: {p}" for p in pk.outline_problems(drawn[guid]["frame"], [w["window"]], lo, hi, place, cap=None)]
        if w["wall"] is None:
            continue
        z = w["window"][0][:, 2]
        heights = np.linspace(z.min(), min(z.max(), hi), 9)[1:-1]
        across = np.array([place(np.array([x, y, 0.0])) for x, y in w["window"][0][:, :2]])
        near = np.array([place(np.array([x, y, 0.0])) for x, y in w["wall"][0][:, :2]])
        middle, reach = (across.min(0) + across.max(0)) / 2, np.ptp(across, axis=0).max() / 2 + 1.5
        a, b = np.maximum(middle - reach, near.min(0) - 1), np.minimum(middle + reach, near.max(0) + 1)
        grid = np.stack(np.meshgrid(*(np.linspace(s, e, 60) for s, e in zip(a, b))), -1).reshape(-1, 2)
        flat = lambda mesh, h: np.array([[place(np.array([x, y, 0.0])) for x, y in s] for s in slice_at(mesh, h)]).reshape(-1, 2, 2)  # noqa: E731
        below, at = flat(w["wall"], lo), [flat(w["wall"], h) for h in heights]
        want = inside(grid, below) & ~np.all([inside(grid, s) for s in at], axis=0)
        others = [r for g, d in drawn.items() if g != guid for r in d["gap"]]
        rings = drawn[guid]["gap"]
        have = np.logical_xor.reduce([inside(grid, np.stack([r[:-1], r[1:]], 1)) for r in rings]) if rings else np.zeros(len(grid), bool)
        for r in others:  # a neighbour's gap is judged with the neighbour
            want &= ~inside(grid, np.stack([r[:-1], r[1:]], 1))
        edges = np.concatenate([below, *at, *(np.stack([r[:-1], r[1:]], 1) for r in rings)])
        clear = pk._off(grid, edges[:, 0], edges[:, 1]) > EDGE
        if not want.any():
            continue
        if not rings:
            out.append(f"{w['name']}: there is no gap in its wall")
            continue
        extra, missing = float((have & ~want & clear).sum()), float((want & ~have & clear).sum())
        if max(extra, missing) > 0.02 * want.sum():
            out.append(f"{w['name']}: its gap in the wall is in the wrong place or of the wrong size")
    return out


def unseen(d, gray, px):
    """What of one drawn window the rendered sheet doesn't show: its dashes dark, and the wall white between them."""
    out = []
    for what in ("gap", "frame"):
        if d[what] and pk.ink(gray, px, pk.along(d[what])[0]) < 0.4:
            out.append(f"the dashed {'edge of its gap' if what == 'gap' else 'outline'} is in the file but not visible on the rendered sheet")
    if d["gap"]:
        low, high = (f(np.concatenate(d["gap"]), axis=0) for f in (np.min, np.max))
        grid = np.stack(np.meshgrid(*(np.linspace(a, b, 40) for a, b in zip(low, high))), -1).reshape(-1, 2)
        edges = np.concatenate([np.stack([r[:-1], r[1:]], 1) for r in d["gap"] + d["frame"]])
        spots = grid[np.logical_xor.reduce([inside(grid, np.stack([r[:-1], r[1:]], 1)) for r in d["gap"]]) & (pk._off(grid, edges[:, 0], edges[:, 1]) > 0.3)]
        at = np.array([[int(round(float(v))) for v in px(p)] for p in spots], int).reshape(-1, 2)
        at = at[(at[:, 0] >= 0) & (at[:, 1] >= 0) & (at[:, 0] < gray.shape[1]) & (at[:, 1] < gray.shape[0])]
        if len(at) and float((gray[at[:, 1], at[:, 0]] < 0.5).mean()) > 0.3:
            out.append("its gap is filled in on the rendered sheet")
    return out
