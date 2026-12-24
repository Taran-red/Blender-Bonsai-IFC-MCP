"""The verifier's own reading of the equipment list: the printed table and equipment.csv against the tanks, pumps and other machines as
measured in the saved model. Shares no code with equipnames.py. Plain Python + numpy. The names on the drawings are read by pipeplancheck.py."""
import csv
import re

import numpy as np

TOL = 2.0  # mm
NUMBERS = {"size_x": "Size_x_mm", "size_y": "Size_y_mm", "size_z": "Size_z_mm", "x": "X_mm", "y": "Y_mm", "base": "Base_mm"}


def cut_outline(verts, faces, place):
    """Where the plane of a view (depth 0) cuts a mesh: segments [n, 2, 2] on paper."""
    tri = np.asarray(verts, float)[np.asarray(faces, int).reshape(-1, 3)]
    pieces = []
    for t in tri[(tri[:, :, 2].min(1) <= 0) & (tri[:, :, 2].max(1) > 0)]:
        ends = [p + (q - p) * (p[2] / (p[2] - q[2])) for p, q in zip(t, np.roll(t, -1, 0)) if (p[2] > 0) != (q[2] > 0)]
        pieces.append([place(e)[:2] for e in ends])
    return np.array(pieces, float).reshape(-1, 2, 2)


def within(points, pieces):
    """Is each point inside the outline the pieces make?"""
    if not len(pieces):
        return np.zeros(len(points), bool)
    (x0, y0), (x1, y1) = pieces[:, 0].T, pieces[:, 1].T
    x, y = points[:, :1], points[:, 1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        return (((y0 > y) != (y1 > y)) & (x < x0 + (x1 - x0) * (y - y0) / (y1 - y0))).sum(1) % 2 == 1


def uncovered(tri, own, others, step=0.15):
    """What of a piece's visible rows of pixels (triangles of pipeplancheck.sight()) isn't under the cut face of something else.
    own, others: outlines of what the view cuts of it and of other things."""
    rows = tri[: len(tri) // 2]
    x0, x1, y0, y1 = rows[:, :, 0].min(1), rows[:, :, 0].max(1), rows[:, :, 1].min(1), rows[:, :, 1].max(1)
    many = np.maximum(np.round((x1 - x0) / step).astype(int), 1)
    of = np.repeat(np.arange(len(rows)), many)
    nth = np.concatenate([np.arange(m) for m in many]) if len(many) else np.zeros(0)
    left = x0[of] + nth * (x1 - x0)[of] / many[of]
    right = left + (x1 - x0)[of] / many[of]
    middle = np.stack([(left + right) / 2, (y0 + y1)[of] / 2], 1)
    covered = np.zeros(len(middle), bool)
    for pieces in others:
        covered |= within(middle, pieces)
    for pieces in own:
        covered &= ~within(middle, pieces)
    a, b, c, d = (np.stack([x, y[of]], 1)[~covered] for x, y in ((left, y0), (right, y0), (right, y1), (left, y1)))
    return np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])


def read_csv(path):
    """equipment.csv: {GlobalId: its row}, and the GlobalIds listed more than once."""
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    ids = [r["GlobalId"] for r in rows]
    return {r["GlobalId"]: r for r in rows}, sorted({i for i in ids if ids.count(i) > 1})


def printed(roots):
    """What the sheets say: [(GlobalId, {column: words})], in order."""
    return [(g.getAttribute("data-item"), {t.getAttribute("data-col"): "".join(c.data for c in t.childNodes if c.nodeType == 3) for t in g.getElementsByTagName("text")})
            for root in roots for g in root.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-item"]


def _short(shown, whole):
    return shown == whole or shown.endswith("…") and len(shown) > 2 and whole.startswith(shown[:-1].rstrip())


def problems(shown, listed, twice, model):
    """What is wrong with the list. model: {GlobalId: {"name", "size": (x, y, z), "x", "y", "base" (above its floor), "storey", "parts"}}, measured."""
    out = [f"{model[g]['name'] if g in model else g} is listed twice" for g in twice]
    ids = [g for g, _ in shown]
    if sorted(ids) != sorted(listed):
        out.append(f"the sheet lists {len(ids)}, equipment.csv {len(listed)}: not the same ones")
    out += [f"{m['name']} is not in the list" for g, m in model.items() if g not in listed]
    out += [f"the list has {r['Name']!r}, which isn't equipment of this job" for g, r in listed.items() if g not in model]
    for g, r in listed.items():
        m = model.get(g)
        if not m:
            continue
        real = {"size_x": m["size"][0], "size_y": m["size"][1], "size_z": m["size"][2], "x": m["x"], "y": m["y"], "base": m["base"]}
        out += [f"{m['name']}: {column} says {r[column]}, measured {real[key]:.0f}" for key, column in NUMBERS.items() if abs(float(r[column]) - real[key]) > TOL]
        if r["Name"] != m["name"]:
            out.append(f"{m['name']} is listed as {r['Name']!r}")
        if r["Storey"] != m["storey"]:
            out.append(f"{m['name']}: listed on {r['Storey']!r}, the model has it on {m['storey']!r}")
        said = re.search(r"(\d+) parts?$", r["Kind"])
        if (int(said.group(1)) if said else None) != m["parts"]:
            out.append(f"{m['name']}: listed as {r['Kind']!r}, the model has {m['parts'] or 'no'} parts")
    for g, said in shown:
        r = listed.get(g)
        if r:
            whole = {"name": r["Name"], "kind": r["Kind"], "size": f"{r['Size_x_mm']} x {r['Size_y_mm']} x {r['Size_z_mm']}", "x": r["X_mm"], "y": r["Y_mm"],
                     "base": r["Base_mm"], "storey": r["Storey"]}
            out += [f"{r['Name']}: the sheet says {key} {said.get(key)!r}, equipment.csv {v!r}" for key, v in whole.items() if not _short(said.get(key, ""), v)]
    return out
