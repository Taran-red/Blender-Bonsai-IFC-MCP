"""The verifier's own reading of the door and window schedule: the printed tables, schedule.csv and the tags on the plans,
each compared with doors and windows measured in the saved model. Shares no code with schedule.py. Plain Python + numpy."""
import csv
import re

import numpy as np

SIZE_TOL = 2.0  # mm
OUTLINE = re.compile(r"-?\d+(?:\.\d+)?")


def read_csv(path):
    """schedule.csv as {mark: {"kind", "type", "width", "height", "sill", "quantity", "where", "guids"}}."""
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {r["Mark"]: {"kind": r["Kind"], "type": r["Type"], "width": r["Width_mm"], "height": r["Height_mm"], "sill": r["Sill_mm"],
                        "quantity": r["Quantity"], "where": r["Storeys"], "guids": r["GlobalIds"].split()} for r in rows}


def _said(node):
    return "".join(c.data for c in node.childNodes if c.nodeType == 3)


def printed(roots):
    """What the schedule sheets say: [(mark, {column: words})], in order."""
    return [(g.getAttribute("data-mark"), {t.getAttribute("data-col"): _said(t) for t in g.getElementsByTagName("text")})
            for root in roots for g in root.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-row"]


def _same(shown, whole):
    return shown == whole or shown.endswith("…") and len(shown) > 2 and whole.startswith(shown[:-1].rstrip())


def schedule_problems(shown, listed, model):
    """What is wrong with a schedule. shown: printed(); listed: read_csv(); model: {GlobalId: {"kind", "sizes": the (width, height)
    pairs that would be right, "sill", "storey"}}, measured."""
    problems, marks = [], [m for m, _ in shown]
    if sorted(marks) != sorted(listed):
        problems.append(f"the sheet lists {', '.join(marks) or 'nothing'}, schedule.csv {', '.join(listed) or 'nothing'}")
    for mark, said in shown:
        row = listed.get(mark)
        if not row:
            continue
        for column, key in (("mark", None), ("words", "type"), ("width", "width"), ("height", "height"), ("sills", "sill"),
                            ("where", "where"), ("quantity", "quantity")):
            whole = mark if key is None else row[key]
            if column in said and not _same(said[column], whole):
                problems.append(f"{mark}: the sheet says {key or 'mark'} {said[column]!r}, schedule.csv {whole!r}")
    home = {}
    for mark, row in listed.items():
        mine = [model[g] for g in row["guids"] if g in model]
        if len(mine) != len(row["guids"]):
            problems.append(f"{mark} lists {len(row['guids']) - len(mine)} that are not in the model")
        if row["quantity"] != str(len(row["guids"])):
            problems.append(f"{mark}: quantity {row['quantity']}, but it lists {len(row['guids'])}")
        if not mark.startswith({"door": "D", "window": "W"}.get(row["kind"], "?")) or any(m["kind"] != row["kind"] for m in mine):
            problems.append(f"{mark} mixes doors and windows")
        for g in row["guids"]:
            if g in home:
                problems.append(f"{g} is listed under {home[g]} and {mark}")
            home[g] = mark
        for m in mine:
            if not any(abs(float(row["width"]) - w) <= SIZE_TOL and abs(float(row["height"]) - h) <= SIZE_TOL for w, h in m["sizes"]):
                w, h = m["sizes"][0]
                problems.append(f"{mark} says {row['width']} x {row['height']}, one of them measures {w:.0f} x {h:.0f}")
                break
        if row["kind"] == "window" and mine:
            want = sorted({round(m["sill"]) for m in mine})
            got = sorted(int(v) for v in row["sill"].split(", ") if v)
            if len(got) != len({v for v in got}) or any(min(abs(v - x) for x in got or [1e9]) > SIZE_TOL for v in want) \
                    or any(min(abs(v - x) for x in want) > SIZE_TOL for v in got):
                problems.append(f"{mark}: sill {row['sill']}, measured {', '.join(map(str, want))}")
        storeys = {}
        for m in mine:
            storeys[m["storey"]] = storeys.get(m["storey"], 0) + 1
        if sorted(row["where"].split(", ")) != sorted(f"{s} {n}" for s, n in storeys.items()):
            problems.append(f"{mark}: where says {row['where']!r}, the model has " + ", ".join(f"{s} {n}" for s, n in storeys.items()))
    lost = [g for g in model if g not in home]
    if lost:
        problems.append(f"{len(lost)} door(s) or window(s) are not in the schedule: {', '.join(lost[:4])}")
    return problems


def tags(root):
    """Every tag on a sheet: {"mark", "at", "r", "points_at" (where its leader ends) or None, "high", "ring": points on its outline}."""
    out = []
    for g in root.getElementsByTagName("g"):
        kind = g.getAttribute("class").split()
        if "blender-mcp-tag" not in kind:
            continue
        leader, ring = None, None
        for p in g.getElementsByTagName("path"):
            pts = np.array([float(v) for v in OUTLINE.findall(p.getAttribute("d"))]).reshape(-1, 2)
            if p.getAttribute("class") == "leader":
                leader = pts[-1]
            else:
                ends = np.roll(pts, -1, axis=0)
                ring = np.concatenate([pts + (ends - pts) * k for k in (0.0, 0.25, 0.5, 0.75)])
                at, r = pts.mean(0), float(np.linalg.norm(pts - pts.mean(0), axis=1).max())
        for c in g.getElementsByTagName("circle"):
            at, r = np.array([float(c.getAttribute(k)) for k in ("cx", "cy")]), float(c.getAttribute("r"))
            a = np.linspace(0, 2 * np.pi, 24, endpoint=False)
            ring = at + r * np.stack([np.cos(a), np.sin(a)], 1)
        out.append({"mark": _said(g.getElementsByTagName("text")[0]), "at": at, "r": r, "points_at": leader, "high": "high" in kind, "ring": ring})
    return out


def _apart(point, corners):
    """Distance from a point to a convex outline, 0 inside."""
    best, sides = np.inf, []
    for a, b in zip(corners, np.roll(corners, -1, axis=0)):
        d = b - a
        t = np.clip((point - a) @ d / max(d @ d, 1e-12), 0, 1)
        best = min(best, float(np.linalg.norm(point - a - t * d)))
        sides.append(d[0] * (point - a)[1] - d[1] * (point - a)[0])
    return 0.0 if min(sides) >= 0 or max(sides) <= 0 else best


def tag_problems(found, openings, words):
    """(what is wrong with a plan's tags, the GlobalIds they name). openings: {GlobalId: (its mark, its corners on the paper)};
    words: boxes (middle, half length, half height, unit vector along the text) that a tag mustn't cover."""
    problems, seen, guids = [], set(), list(openings)
    middles = np.array([np.mean(openings[g][1], axis=0) for g in guids], float).reshape(-1, 2)
    sizes = np.array([np.linalg.norm(np.asarray(openings[g][1]) - m, axis=1).max() for g, m in zip(guids, middles)])
    for t in found:
        at = t["at"] if t["points_at"] is None else t["points_at"]
        if not guids:
            problems.append(f"the tag {t['mark']} stands beside nothing")
            continue
        least, best = np.linalg.norm(middles - at, axis=1) - sizes, (np.inf, -1)  # none is nearer than this
        for i in np.argsort(least, kind="stable"):
            if least[i] > best[0] + 1e-9:
                break
            best = min(best, (_apart(at, openings[guids[i]][1]), i))
        near = [guids[best[1]]]
        mark = openings[near[0]][0]
        if mark != t["mark"]:
            problems.append(f"the tag {t['mark']} stands beside {mark}")
        if near[0] in seen:
            problems.append(f"{mark} is tagged twice")
        seen.add(near[0])
    for i, t in enumerate(found):
        for o in found[i + 1:]:
            if np.linalg.norm(t["at"] - o["at"]) < t["r"] + o["r"]:
                problems.append(f"the tags {t['mark']} and {o['mark']} are drawn over each other")
        for middle, half, high, way in words:
            d = t["at"] - middle
            out = np.maximum(np.abs([d @ way, d @ np.array([-way[1], way[0]])]) - [half, high], 0)
            if np.linalg.norm(out) < t["r"] - 0.1:
                problems.append(f"the tag {t['mark']} is drawn over a number or a name")
                break
    lost = [openings[g][0] for g in openings if g not in seen]
    if lost:
        problems.append(f"no tag at {', '.join(lost[:6])}")
    return problems, seen


def ring_ink(gray, px, tag):
    """Share of a tag's outline that is visible on the rendered sheet."""
    seen = 0
    for p in tag["ring"]:
        x, y = (int(round(v)) for v in px(p))
        near = gray[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
        seen += near.size > 0 and near.min() < 0.85
    return seen / len(tag["ring"])
