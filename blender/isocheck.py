"""Reads a piping isometric back from its SVG and compares it with pipes measured in the model. Shares no code with isometric.py.

The drawing isn't to scale, so what is checked is what a pipe shop relies on: every piece is there and joined to the right ones, runs the
right way, every length, height and place written on the sheet is the model's, nothing is left out, and nothing covers a number."""
import math
import re

import numpy as np
from shapely.geometry import LineString, Point, Polygon

WAYS = np.array([[math.cos(math.pi / 6), 0.5], [math.cos(math.pi / 6), -0.5], [0.0, -1.0]])  # x, y and z on paper; y runs down it
NUM = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")
NEAR = 0.2  # mm of paper: the same place
LETTERS = {**{c: 0.56 for c in "0123456789"}, **{c: 0.28 for c in " .,:;-ilj|/"}, **{c: 0.67 for c in "ABCDEFGHKLMNOPQRSTUVXYZ"}}


def _numbers(d):
    return [float(n) for n in NUM.findall(d)]


def _points(d):
    return np.array(_numbers(d)).reshape(-1, 2)


def _is(node, *names):
    return bool(set(node.getAttribute("class").split()) & set(names))


def _said(t):
    return "".join(c.data for c in t.childNodes if c.nodeType == 3)


def _box(t):
    """The four corners of a text."""
    said, style = _said(t), t.getAttribute("style")
    size = float(re.search(r"font-size:\s*([\d.]+)", style).group(1))
    wide = size * sum(LETTERS.get(c, 0.53) for c in said)
    x, y = (float(t.getAttribute(k) or 0) for k in "xy")
    left = x - wide * {"middle": 0.5, "end": 1.0}.get(re.search(r"text-anchor:\s*(\w+)", style).group(1) if "text-anchor" in style else "", 0.0)
    corners = np.array([(left, y - 0.7 * size), (left + wide, y - 0.7 * size), (left + wide, y), (left, y)])
    if t.getAttribute("transform"):
        a, b, c, d, e, f = _numbers(t.getAttribute("transform"))
        corners = corners @ np.array([[a, b], [c, d]]) + [e, f]
    return corners


def read(root):
    """What is on the sheet."""
    groups = root.getElementsByTagName("g")
    of = lambda name: [g for g in groups if _is(g, name)]  # noqa: E731
    paths = lambda g, *cls: [_points(p.getAttribute("d")) for p in g.getElementsByTagName("path") if _is(p, *cls)]  # noqa: E731
    texts = lambda g: [{"said": _said(t), "box": _box(t), "col": t.getAttribute("data-col")} for t in g.getElementsByTagName("text")]  # noqa: E731
    sheet = {"pieces": {}, "twice": [], "dims": [], "witness": [], "balloons": [], "notes": [], "rows": [], "supports": [], "breaks": [], "welds": [], "north": None}
    for g in of("blender-mcp-iso-piece"):
        kind, guid, ways, corner, curve = g.getAttribute("data-kind"), g.getAttribute("data-guid"), [], None, None
        if kind == "bend":
            a, corner, b = paths(g, "run")[0]
            ends, ways = [a, b], [np.array([a, corner]), np.array([corner, b])]
            curve = np.array([(1 - t) ** 2 * a + 2 * t * (1 - t) * corner + t ** 2 * b for t in np.linspace(0, 1, 13)])
        elif kind == "tee":
            ways = paths(g, "run")
            corner, ends = ways[0][1], [w[0] for w in ways]
            if any(np.linalg.norm(w[1] - corner) > NEAR for w in ways):
                ends = []
        elif kind in ("valve", "reducer"):
            q = paths(g, "body")[0]
            ends = [(q[0] + q[1]) / 2, (q[2] + q[3]) / 2]
            ways = [np.array(ends)]
        else:
            ways = paths(g, "run")[:1]
            ends = [ways[0][0], ways[0][-1]]
        if guid in sheet["pieces"]:
            sheet["twice"].append(guid)
        sheet["pieces"][guid] = {"kind": kind, "ends": ends, "corner": corner, "ways": ways, "curve": curve, "stem": next(iter(paths(g, "stem")), None),
                                 "ink": paths(g, "run", "body", "stem", "bar", "wheel")}
    for g in of("blender-mcp-iso-dim"):
        sheet["dims"].append({"line": paths(g, "line")[0], "arrows": paths(g, "arrow"), "text": texts(g)[0]})
    sheet["witness"] = [w for g in of("blender-mcp-iso-witness") for w in paths(g, "line")]
    for g in of("blender-mcp-iso-balloon"):
        words, c = texts(g), g.getElementsByTagName("circle")[0]
        sheet["balloons"].append({"guid": g.getAttribute("data-guid"), "number": words[0]["said"], "tag": words[1]["said"] if len(words) > 1 else None,
                                  "at": np.array([float(c.getAttribute("cx")), float(c.getAttribute("cy"))]), "r": float(c.getAttribute("r")),
                                  "leader": next(iter(paths(g, "leader")), None), "texts": words})
    for g in of("blender-mcp-iso-note"):
        sheet["notes"].append({"about": g.getAttribute("data-about"), "texts": texts(g), "lines": paths(g, "leader"), "hatch": paths(g, "hatch")})
    for g in of("blender-mcp-iso-row"):
        sheet["rows"].append({t["col"]: t["said"] for t in texts(g)})
    for g in of("blender-mcp-iso-support"):
        sheet["supports"].append({t["col"]: t["said"] for t in texts(g)})
    for g in of("blender-mcp-iso-weld"):
        sheet["welds"] += [np.array([float(c.getAttribute("cx")), float(c.getAttribute("cy"))]) for c in g.getElementsByTagName("circle")]
    sheet["breaks"] = [w for g in of("blender-mcp-iso-break") for w in paths(g, "gap")]
    for g in of("blender-mcp-iso-north"):
        sheet["north"] = paths(g, "shaft")[0]
    sheet["table"] = [t["box"] for g in of("blender-mcp-iso-list") for t in texts(g)] + [w for g in of("blender-mcp-iso-list") for w in paths(g, "rule")]
    return sheet


def _off(p, a, b):
    d = b - a
    t = min(1.0, max(0.0, float((p - a) @ d) / max(float(d @ d), 1e-12)))
    return float(np.linalg.norm(p - a - t * d))


def _turn(a, b):
    """Degrees between two directions on paper."""
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b) / max(1e-9, float(np.linalg.norm(a) * np.linalg.norm(b)))))))


def _wrong_way(real, drawn, ways=WAYS):
    """Doesn't this piece of paper run as the real one does? A slanting piece has to go the right way along each direction it moves in."""
    if np.linalg.norm(drawn) < 1.0:
        return True
    moves = [i for i in range(3) if abs(real[i]) > max(0.5, 0.002 * np.abs(real).max())]
    if len(moves) == 1:
        return _turn(drawn, np.sign(real[moves[0]]) * ways[moves[0]]) > 1.5
    if len(moves) == 2:
        return bool((np.linalg.solve((np.sign(real[moves])[:, None] * ways[moves]).T, drawn) < 0.2).any())
    return False


def _view(arrow, north):
    """Where x, y and z go on this sheet: from which of the four corners it looks is told by its north arrow, as it is to the reader."""
    ways = WAYS
    for _ in range(4 if arrow is not None else 0):
        if _turn(arrow[-1] - arrow[0], np.asarray(north) @ ways[:2]) < 0.5:
            return ways
        ways = np.array([ways[1], -ways[0], ways[2]])
    return None


def places(sheet, line):
    """[(on paper, in the model, does a dimension have to reach it)] for every joint, open end and corner, and what is wrong with them."""
    wrong, known, drawn = [], [], []
    for guid, p in sheet["pieces"].items():
        for e in p["ends"]:
            spot = next((s for s in drawn if np.linalg.norm(s["at"] - e) < NEAR), None)
            if spot is None:
                spot = {"at": e, "guids": set()}
                drawn.append(spot)
            spot["guids"].add(guid)
    left = list(drawn)
    name = lambda g: line["pieces"][g]["name"]  # noqa: E731
    for node in line["nodes"]:
        fits = [s for s in left if s["guids"] == set(node["guids"])]
        if len(fits) > 1:  # a piece with two free ends: the one on the right side of its middle
            g = next(iter(node["guids"]))
            middle = np.mean(line["pieces"][g]["ends"], axis=0)
            fits.sort(key=lambda s: _wrong_way(node["at"] - middle, s["at"] - np.mean(sheet["pieces"][g]["ends"], axis=0), sheet["ways"]))  # noqa: B023
        if not fits:
            wrong.append(f"{' and '.join(sorted(map(name, node['guids'])))} {'are not joined' if len(node['guids']) > 1 else 'has no free end'} on the sheet")
            continue
        left = [s for s in left if s is not fits[0]]
        known.append((fits[0]["at"], node["at"], node["stop"], node["guids"]))
    for guid, p in line["pieces"].items():
        d = sheet["pieces"].get(guid)
        if d is None:
            continue
        if p["corner"] is not None:
            if d["corner"] is None:
                wrong.append(f"{p['name']} has no corner on the sheet")
                continue
            known.append((d["corner"], p["corner"], True, frozenset([guid])))
        here = [(k[0], k[1]) for k in known if guid in k[3] and k[1] is not p["corner"]]
        legs = [(p["corner"], d["corner"], real, at) for at, real in here] if p["corner"] is not None else [(here[0][1], here[0][0], here[1][1], here[1][0])] if len(here) == 2 else []
        for r0, d0, r1, d1 in legs:
            if _wrong_way(np.asarray(r1) - r0, np.asarray(d1) - d0, sheet["ways"]):
                wrong.append(f"{p['name']} runs another way on the sheet than in the model")
                break
    return known, wrong


def _reached(end, along, witness, known):
    """The place a dimension's end stands for: back along the witness line that comes to it."""
    best = None
    for w in witness:
        a, b = w[0], w[-1]
        long = np.linalg.norm(b - a)
        if long < 0.5 or _off(end, a, b) > NEAR:
            continue
        way = (b - a) / long
        for at, real, *_ in known:
            before = float((a - at) @ way)
            if -NEAR < before < 4 and abs(way[0] * (a - at)[1] - way[1] * (a - at)[0]) < NEAR and (best is None or before < best[0]):
                best = (before, at, real)
    return best


def dimension_problems(sheet, known, line):
    """Every number is the model's length between the places its witness lines come from, and every straight is dimensioned throughout."""
    wrong, linked, steps = [], [], []
    for p in line["pieces"].values():
        if p["kind"] == "reducer":
            way, across = np.asarray(p["axis"], float), np.asarray(p["ends"][1], float) - p["ends"][0]
            if np.linalg.norm(across - (across @ way) * way) > 0.5:
                steps.append((way, across - (across @ way) * way))
    for d in sheet["dims"]:
        said, (a, b) = d["text"]["said"], d["line"][[0, -1]]
        ends = [_reached(e, b - a, sheet["witness"], known) for e in (a, b)]
        if None in ends or not re.fullmatch(r"\d+", said):
            wrong.append(f"the dimension {said!r} doesn't lead to two places on the pipe")
            continue
        real = np.asarray(ends[1][2]) - ends[0][2]
        for way, step in steps:  # through an eccentric reducer: along the pipe, whose middle line steps aside there
            aside = real - (real @ way) * way
            if np.linalg.norm(aside) > 1 and min(np.linalg.norm(aside - step), np.linalg.norm(aside + step)) < 1:
                real = (real @ way) * way
        if abs(np.linalg.norm(real) - float(said)) > 1.01:
            wrong.append(f"a dimension says {said}, the model has {np.linalg.norm(real):.0f}")
        if _wrong_way(real, b - a, sheet["ways"]):
            wrong.append(f"the dimension {said} runs another way than what it measures")
        middle = d["text"]["box"].mean(0)
        if _off(middle, a, b) > 4 or np.linalg.norm(middle - (a + b) / 2) > max(4.0, 0.3 * np.linalg.norm(b - a)):
            wrong.append(f"the number {said} isn't at the middle of its dimension")
        if len(d["arrows"]) != 2 or any(min(np.linalg.norm(r - e, axis=1).min() for r in d["arrows"]) > NEAR for e in (a, b)):
            wrong.append(f"the dimension {said} has no arrow at each end")
        linked.append((tuple(np.round(ends[0][2])), tuple(np.round(ends[1][2]))))
    stops = [np.asarray(k[1], float) for k in known if k[2]]
    for guid, p in line["pieces"].items():  # all the stops on the straight line this piece is part of hang together through dimensions
        legs = [(p["corner"], e) for e in p["ends"]] if p["corner"] is not None else [tuple(p["ends"][:2])]
        for a, b in legs:
            a, way = np.asarray(a, float), (np.asarray(b, float) - a) / np.linalg.norm(np.asarray(b, float) - a)
            lines = [a]
            if p["kind"] == "reducer":  # an eccentric one is part of the straight on both sides
                way, lines = np.asarray(p["axis"], float) * np.sign(way @ p["axis"]), [a, np.asarray(b, float)]
            on = sorted((s for s in stops if any(np.linalg.norm(np.cross(s - q, way)) < 1 for q in lines)), key=lambda s: s @ way)  # noqa: B023
            group = {tuple(np.round(s)): {tuple(np.round(s))} for s in on}
            for x, y in linked:
                if x in group and y in group:
                    whole = group[x] | group[y]
                    for k in whole:
                        group[k] = whole
            before = [s for s in on if s @ way <= a @ way + 1]
            after = [s for s in on if s @ way >= (np.asarray(b, float) @ way) - 1]
            if before and after and tuple(np.round(after[0])) not in group[tuple(np.round(before[-1]))]:
                wrong.append(f"no dimension gives the length at {p['name']}")
    return list(dict.fromkeys(wrong))


def list_problems(sheet, line):
    """The bill of materials against the pieces: each has a balloon whose row describes it, and the rows' quantities add up."""
    wrong, rows, mine = [], {}, {}
    for r in sheet["rows"]:
        if r.get("no") in rows:
            wrong.append(f"the list has two rows {r.get('no')}")
        rows[r.get("no")] = r
    for b in sheet["balloons"]:
        p = line["pieces"].get(b["guid"])
        if p is None:
            wrong.append(f"the balloon {b['number']} is for a piece that isn't in the line")
            continue
        if b["guid"] in [g for gs in mine.values() for g in gs]:
            wrong.append(f"{p['name']} has two balloons")
        mine.setdefault(b["number"], []).append(b["guid"])
        said = rows.get(b["number"], {}).get("what", "").lower()
        missing = [w for w in p["words"] if w.lower() not in re.split(r"[\s,()]+", said)]
        if missing:
            wrong.append(f"{p['name']} is numbered {b['number']}, which the list describes as {said!r} ({', '.join(missing)} expected)")
        drawn = sheet["pieces"].get(b["guid"], {})
        ways = drawn.get("ways", []) if drawn.get("curve") is None else np.stack([drawn["curve"][:-1], drawn["curve"][1:]], 1)
        if b["leader"] is None or not len(ways) or min(_off(e, w[0], w[1]) for w in ways for e in b["leader"][[0, -1]]) > 1.6:
            wrong.append(f"the balloon of {p['name']} doesn't point at it")
        elif min(np.linalg.norm(e - b["at"]) for e in b["leader"][[0, -1]]) > b["r"] + 0.3:
            wrong.append(f"the balloon of {p['name']} isn't joined to its line")
        if p["kind"] == "valve" and b["tag"] != p["name"]:
            wrong.append(f"the valve {p['name']} is called {b['tag']!r} on the sheet")
    have = {g for gs in mine.values() for g in gs}
    wrong += [f"{p['name']} has no balloon" for g, p in line["pieces"].items() if g not in have]
    for n, r in rows.items():
        its = [line["pieces"][g] for g in mine.get(n, [])]
        quantity = r.get("quantity", "")
        if its and its[0]["kind"] == "pipe":
            cuts = sorted((float(np.linalg.norm(np.subtract(*p["ends"][:2]))) for p in its), reverse=True)
            said = [float(x) for c in sorted((c for c in r if c.startswith("cuts")), key=lambda c: int(c[4:] or 0)) for x in NUM.findall(r[c])]
            if not quantity.endswith(" m") or abs(float(quantity[:-2]) * 1000 - sum(cuts)) > 1.5:
                wrong.append(f"the list has {quantity} of row {n}, the model {sum(cuts) / 1000:.3f} m")
            if len(said) != len(cuts) or any(abs(a - b) > 1.01 for a, b in zip(sorted(said, reverse=True), cuts)):
                wrong.append(f"the cut lengths in row {n} aren't the model's: {', '.join(f'{c:.0f}' for c in cuts)}")
        elif quantity != str(len(its)):
            wrong.append(f"the list has {quantity} of row {n}, the model {len(its)}")
    return wrong


def _metres(z):
    return f"EL {'-' if round(z) < 0 else '+'}{abs(round(z)) / 1000:.3f}"


def note_problems(sheet, known, line):
    """Heights, ends and supports: what is written there is true of the place its line leads to, and none is missing."""
    wrong, levels = [], set()
    place = lambda note, among: next((k for k in among for w in note["lines"] for e in w[[0, -1]] if np.linalg.norm(e - k[0]) < 0.4), None)  # noqa: E731
    ends = [k for k in known if any(np.linalg.norm(np.asarray(k[1]) - e["at"]) < 1 for e in line["ends"])]
    told = set()
    for note in sheet["notes"]:
        said = [t["said"] for t in note["texts"]]
        if note["about"] in ("height", "end"):
            k = place(note, ends if note["about"] == "end" else known)
            if k is None:
                wrong.append(f"the note {' / '.join(said)!r} doesn't lead to {'an end of the pipe' if note['about'] == 'end' else 'the pipe'}")
                continue
            x, y, z = (round(float(c)) + 0.0 for c in k[1])
            level = re.fullmatch(r"EL ([+-]\d+\.\d{3})", said[-1])
            if level is None or abs(float(level.group(1)) * 1000 - k[1][2]) > 1.01:
                wrong.append(f"the note {said[-1]!r} stands at a height of {_metres(z)}")
            levels.add(round(float(k[1][2])))
            if note["about"] == "end":
                e = next(e for e in line["ends"] if np.linalg.norm(np.asarray(k[1]) - e["at"]) < 1)
                told.add(tuple(np.round(e["at"])))
                got = NUM.findall(said[-2]) if len(said) > 1 else []
                if len(got) != 2 or abs(float(got[0]) - k[1][0]) > 1.01 or abs(float(got[1]) - k[1][1]) > 1.01:
                    wrong.append(f"the end at x {x:.0f}, y {y:.0f} is said to be at {said[-2] if len(said) > 1 else 'nowhere'!r}")
                if said[0].rstrip("…").strip() not in e["to"] or len(said[0]) < min(3, len(e["to"])):
                    wrong.append(f"the end at {e['to']} is said to be at {said[0]!r}")
        elif note["about"] == "slant":
            k = [p for p in line["pieces"].values() if p["kind"] == "bend"]
            if not re.fullmatch(r"\d+(\.\d+)?°|x -?\d+, y -?\d+, z -?\d+", said[0]) or not k or not note["hatch"]:
                wrong.append(f"the note {said[0]!r} doesn't explain a slanting pipe")
            elif said[0].endswith("°") and min(abs(p["angle"] - float(said[0][:-1])) for p in k) > 0.2:
                wrong.append(f"no bend of the line turns by {said[0]}")
    wrong += [f"nothing says where the end at {e['to']} is" for e in line["ends"] if tuple(np.round(e["at"])) not in told]
    need = {round(float(k[1][2])) for k in known if k[2]}
    wrong += [f"no note gives the height {_metres(z)}" for z in sorted(need) if min((abs(z - v) for v in levels), default=9) > 1]
    slants = [p for p in line["pieces"].values() if p["kind"] == "pipe" and np.abs(np.subtract(*p["ends"][:2])).max() < 0.9999 * np.linalg.norm(np.subtract(*p["ends"][:2]))]
    if slants and not any(n["about"] == "slant" for n in sheet["notes"]):
        wrong.append("nothing says how a slanting pipe runs")
    rows = {r.get("no"): r for r in sheet["supports"]}
    marks = {n["texts"][0]["said"]: n for n in sheet["notes"] if n["about"] == "support"}
    if len(rows) != len(line["supports"]) or len(marks) != len(line["supports"]):
        wrong.append(f"{len(rows)} supports are listed and {len(marks)} marked, the model has {len(line['supports'])}")
    for s in line["supports"]:
        row = next((r for r in rows.values() if [abs(float(r.get(c, "nan")) - s["at"][i]) <= 1.01 for i, c in enumerate("xy")] == [True, True]
                    and r.get("level", "") == _metres(s["at"][2])), None)
        if row is None:
            wrong.append(f"{s['name']} isn't in the list at its place")
            continue
        if s["from"] and row.get("from") != s["from"]:
            wrong.append(f"{s['name']} is listed as held from {row.get('from')}, it is {s['from']}")
        note, on = marks.get(row["no"]), min(line["pieces"], key=lambda g: _off(np.asarray(s["at"], float), *map(np.asarray, line["pieces"][g]["ends"][:2])) if line["pieces"][g]["kind"] == "pipe" else 1e9)
        ways = sheet["pieces"].get(on, {}).get("ways")
        if note is None or not ways or not any(_off(e, *ways[0]) < 0.4 for w in note["lines"] for e in w[[0, -1]]):
            wrong.append(f"the mark {row['no']} isn't on {line['pieces'][on]['name']}, which {s['name']} holds")
    return wrong


def _along(a, b, c, e):
    """How long two lines on paper run on top of each other."""
    u = (b - a) / max(1e-9, np.linalg.norm(b - a))
    if max(abs(u[0] * (q - a)[1] - u[1] * (q - a)[0]) for q in (c, e)) > 0.5:
        return 0.0
    s, t = sorted(((c - a) @ u, (e - a) @ u))
    return max(0.0, min(t, float(np.linalg.norm(b - a))) - max(s, 0.0))


def hidden_problems(sheet):
    """No dimension or witness line hides on a pipe, and no dimension on another."""
    wrong = []
    pipes = [w[[i, i + 1]] for p in sheet["pieces"].values() for w in p["ways"] for i in range(len(w) - 1)]
    for i, d in enumerate(sheet["dims"]):
        others = pipes + [o["line"] for o in sheet["dims"][:i]]
        if any(_along(*d["line"][[0, -1]], *w[[0, -1]]) > 0.5 for w in others):
            wrong.append(f"the dimension line of {d['text']['said']} lies along another line")
    wrong += [f"a witness line lies along a pipe at {np.round(w[0]).tolist()} mm on the sheet" for w in sheet["witness"] if any(_along(w[0], w[-1], *p) > 0.5 for p in pipes)]
    return wrong


def cover_problems(sheet, inside, block):
    """Nothing lies over a number or a word, pipes that pass behind another are broken, and all of it is on the sheet and clear of the list and the title block."""
    wrong = []
    words = [(d["text"]["said"], d["text"]["box"], ("dim", i)) for i, d in enumerate(sheet["dims"])]
    words += [(t["said"], t["box"], ("balloon", i)) for i, b in enumerate(sheet["balloons"]) for t in b["texts"]]
    words += [(t["said"], t["box"], ("note", i)) for i, n in enumerate(sheet["notes"]) for t in n["texts"]]
    shapes = [Polygon(box).buffer(-0.12) for _, box, _ in words]
    lines = [(LineString(w).buffer(0.4), None, p["kind"]) for p in sheet["pieces"].values() for w in p["ink"] if len(w) > 1]
    lines += [(LineString(d["line"]), ("dim", i), "a dimension line") for i, d in enumerate(sheet["dims"])]
    lines += [(LineString(w), None, "a witness line") for w in sheet["witness"]]
    lines += [(LineString(b["leader"]), ("balloon", i), "a leader") for i, b in enumerate(sheet["balloons"]) if b["leader"] is not None]
    lines += [(Point(b["at"]).buffer(b["r"]), ("balloon", i), "a balloon") for i, b in enumerate(sheet["balloons"])]
    lines += [(LineString(w), ("note", i), "a leader") for i, n in enumerate(sheet["notes"]) for w in n["lines"] + n["hatch"]]
    for i, (said, _, owner) in enumerate(words):
        for j in range(i):
            if shapes[i].intersects(shapes[j]):
                wrong.append(f"{said!r} and {words[j][0]!r} are on top of each other")
        for shape, whose, what in lines:
            if whose != owner and shapes[i].intersects(shape):
                wrong.append(f"{said!r} is crossed by {what}")
                break
    pieces = list(sheet["pieces"].items())
    for i, (g, p) in enumerate(pieces):
        for h, q in pieces[:i]:
            if any(np.linalg.norm(a - b) < NEAR for a in p["ends"] for b in q["ends"]):
                continue
            for v in p["ways"]:
                for w in q["ways"]:
                    hit = LineString(v).intersection(LineString(w))
                    if hit.is_empty:
                        continue
                    at = np.array(hit.centroid.coords[0])
                    if hit.length > 0.1:
                        wrong.append(f"two pipes lie on top of each other at {np.round(at).tolist()} mm on the sheet")
                    elif not any(np.linalg.norm(b.mean(0) - at) < 0.5 for b in sheet["breaks"]):
                        wrong.append(f"two pipes cross at {np.round(at).tolist()} mm on the sheet and neither is broken there")
    everything = np.concatenate([np.concatenate([*(w for p in sheet["pieces"].values() for w in p["ink"]), *(b for _, b, _ in words), *(d["line"] for d in sheet["dims"]), *sheet["witness"]])])
    if sheet["table"]:
        table = np.concatenate(sheet["table"])
        lo, hi = table.min(0), table.max(0)
        if ((everything > lo) & (everything < hi)).all(1).any():
            wrong.append("the drawing runs into its list")
        everything = np.concatenate([everything, table])
    if (everything < np.array(inside[0]) - 0.1).any() or (everything > np.array(inside[1]) + 0.1).any():
        wrong.append("the drawing runs out of its frame")
    if ((everything > block[0]) & (everything < block[1])).all(1).any():
        wrong.append("the drawing runs into the title block")
    return wrong


def problems(root, line, inside, block, north=(0.0, 1.0)):
    """Everything that is wrong with one sheet. line: {"pieces": {guid: {"name", "kind", "ends", "corner", "words", "angle"}}, "nodes": [{"at",
    "guids", "stop", "weld"}], "ends": [{"at", "to"}], "supports": [{"name", "at", "from"}]}; inside: the frame's corners; block: the title block's."""
    sheet = read(root)
    wrong = [f"{p['name']} is missing from the sheet" for g, p in line["pieces"].items() if g not in sheet["pieces"]]
    wrong += ["a piece is drawn that isn't in the line" for g in sheet["pieces"] if g not in line["pieces"]] + ["a piece is drawn twice" for _ in sheet["twice"]]
    wrong += [f"{line['pieces'][g]['name']} is drawn as a {p['kind']}" for g, p in sheet["pieces"].items() if g in line["pieces"] and p["kind"] != line["pieces"][g]["kind"]]
    if wrong:
        return wrong
    sheet["ways"] = _view(sheet["north"], north)
    if sheet["ways"] is None:
        sheet["ways"] = WAYS
        wrong.append("the north arrow is missing or points another way")
    known, more = places(sheet, line)
    wrong += more
    for g, p in line["pieces"].items():
        stem = sheet["pieces"][g]["stem"]
        if p.get("stem") is not None and (stem is None or _wrong_way(np.where(np.abs(p["stem"]) > 0.02, p["stem"], 0) * 100, stem[-1] - stem[0], sheet["ways"])):
            wrong.append(f"the stem of {p['name']} doesn't point as in the model")
    welds = [k[0] for k in known for n in line["nodes"] if n["weld"] and n["at"] is k[1]]
    if len(welds) != len(sheet["welds"]) or any(min((np.linalg.norm(w - s) for s in sheet["welds"]), default=9) > NEAR for w in welds):
        wrong.append(f"{len(sheet['welds'])} welds are marked, the line has {len(welds)}, or they are elsewhere")
    wrong += hidden_problems(sheet) + dimension_problems(sheet, known, line) + list_problems(sheet, line) + note_problems(sheet, known, line) + cover_problems(sheet, inside, block)
    return wrong


# --- the line, measured from its solids

def _size(od):
    import pipecheck as pc
    return next((f"DN{dn}" for dn, (d, _) in pc.PIPES.items() if abs(d - od) <= 0.5 + 0.003 * od), f"{od:.0f} mm")


def whose(mouth, elements, mesh, box):
    """What the thing an open end is joined to is called: the whole it is part of, a line of pipe, or "open end". mesh(el) -> (verts, faces),
    box(el) -> (lowest, highest) corner, in mm."""
    import ifcopenshell.util.element as ue
    import pipecheck as pc
    for el in elements:
        lo, hi = box(el)
        if (mouth["at"] < np.asarray(lo) - 5).any() or (mouth["at"] > np.asarray(hi) + 5).any() or pc.meets(mouth, pc.mouths(*mesh(el)))["problems"]:
            continue
        for r in el.HasAssignments:
            if r.is_a("IfcRelAssignsToGroup") and r.RelatingGroup.is_a("IfcSystem"):
                return " ".join((r.RelatingGroup.Name or "pipe").split())
        while (whole := ue.get_aggregate(el)) is not None and whole.is_a("IfcElement"):
            el = whole
        return " ".join((el.Name or el.is_a()[3:]).split())
    return "open end"


def measure(els, held, valves, mesh, ends_at):
    """One line for problems(), from its solids alone. els: its pieces; held: its supports; valves: {name: kind} as the job has them;
    mesh(el) -> (verts, faces) in mm; ends_at(mouth) -> what an open end is joined to."""
    import ifcopenshell.util.element as ue
    import pipecheck as pc
    pieces, open_at, straights = {}, [], []
    for el in els:
        ms, name = pc.mouths(*mesh(el)), " ".join((el.Name or "").split())
        at, corner, more = [m["at"] for m in ms], None, {}
        bolted, sizes = [bool(m["bolts"]) for m in ms], [_size(m["od"]) for m in ms]
        if len(ms) == 3:
            i, j = min(((i, j) for i in range(3) for j in range(i)), key=lambda q: ms[q[0]]["facing"] @ ms[q[1]]["facing"])  # noqa: B023
            k = 3 - i - j
            corner, at = (at[i] + at[j]) / 2, [at[i], at[j], at[k]]
            kind, words = "tee", [sizes[i], sizes[k], "tee"]
        elif len(ms) != 2:
            raise ValueError(f"{name} is open {len(ms)} ways")
        elif all(bolted):
            kind, words = "valve", ["valve"]
            if name in valves:
                words.append(valves[name])
                verts, way, off = np.asarray(mesh(el)[0], float), ms[0]["facing"], None
                off = verts - (at[0] + at[1]) / 2
                off = off - (off @ way)[:, None] * way
                far = np.linalg.norm(off, axis=1)
                stem = off[far > far.max() - 1].mean(0)
                more["stem"] = stem / np.linalg.norm(stem) if valves[name] != "check" else None
        elif any(bolted):
            neck = sizes[bolted.index(False)]
            face = ms[bolted.index(True)]
            dn = int(re.sub(r"\D", "", neck) or 0)
            standard = next((n for n, t in pc.FACES.items() if dn in t and abs(t[dn][0] - face["od"]) < 1 and abs(t[dn][1] - face["bolts"][0]) < 1.5), "?")
            kind, words = "flange", [neck, standard, "flange"]
        elif sizes[0] != sizes[1]:
            off = np.linalg.norm(np.cross(at[1] - at[0], ms[0]["facing"]))
            kind, words, more = "reducer", [*sizes, "concentric" if off < 0.5 else "eccentric", "reducer"], {"axis": ms[0]["facing"]}
        elif ms[0]["facing"] @ ms[1]["facing"] > -0.99999:
            angle = math.degrees(math.acos(max(-1.0, min(1.0, float(-ms[0]["facing"] @ ms[1]["facing"])))))
            a, b, u, v = at[0], at[1], ms[0]["facing"], ms[1]["facing"]
            corner = a + u * np.linalg.lstsq(np.stack([u, -v], 1), b - a, rcond=None)[0][0]
            kind, words, more = "bend", [sizes[0], "bend", f"{angle:.0f}"], {"angle": angle}
        else:
            od = ms[0]["od"]
            kind, words = "pipe", [sizes[0], "pipe", f"{round(od, 1):g}", f"{round((od - ms[0]['bore']) / 2, 1):g}"]
            straights.append((at, od))
        if kind != "valve":
            words += [w for m in ue.get_materials(el) if m.Name for w in m.Name.split()]
        pieces[el.GlobalId] = {"name": name, "kind": kind, "ends": at, "corner": corner, "words": words, "angle": None, "stem": None, **more}
        open_at += [(el.GlobalId, m) for m in ms]
    nodes = []
    for guid, m in open_at:
        node = next((n for n in nodes if np.linalg.norm(n["at"] - m["at"]) < 1), None)
        if node is None:
            nodes.append(node := {"at": m["at"], "guids": frozenset(), "mouth": m})
        node["guids"] |= {guid}
    for n in nodes:
        kinds = [pieces[g]["kind"] for g in n["guids"]]
        bolted = len(kinds) > 1 and set(kinds) <= {"flange", "valve"}
        n["weld"] = len(kinds) > 1 and not bolted
        n["stop"] = bolted or len(kinds) == 1 or "reducer" in kinds
    supports = []
    for el in held:
        verts, faces = mesh(el)
        od = max(o for _, o in straights)
        got = pc.support(verts, faces, [s for s, _ in straights], od)
        reach = np.abs(np.asarray(verts, float) - got["at"])
        supports.append({"name": el.Name, "at": np.asarray(got["at"], float), "from": "above" if got["over"] else "floor" if reach[:, 2].max() > reach[:, :2].max() else "wall"})
    return {"pieces": pieces, "nodes": nodes, "ends": [{"at": n["at"], "to": ends_at(n["mouth"])} for n in nodes if len(n["guids"]) == 1], "supports": supports}


def shade(gray, px, box):
    """How light the middle of a word's box is on the rendered sheet, 0 to 1. Small slanting print blurs until most of it counts as dark, but it
    stays grey: 0.5 and lighter on real sheets, against 0.3 and darker on something black."""
    middle, half, high, way = box
    i, j = (v.ravel()[:, None] for v in np.meshgrid(np.linspace(-0.7, 0.7, 41), np.linspace(-0.45, 0.45, 9)))
    at = middle + i * half * way + j * high * np.array([-way[1], way[0]])
    x, y = np.round(np.array([px(p) for p in at], float)).astype(int).T
    on = (y >= 0) & (y < gray.shape[0]) & (x >= 0) & (x < gray.shape[1])
    return float(gray[y[on], x[on]].mean()) if on.any() else 1.0


def unseen(root, ink, word_ink, light):
    """What is in the file but can't be made out on the rendered picture. ink(points) and word_ink(box): shares of dark there; light(box): shade."""
    sheet, wrong = read(root), []
    for p in sheet["pieces"].values():
        for w in [p["curve"]] if p["curve"] is not None else p["ways"] if p["kind"] in ("pipe", "tee") else p["ink"]:
            if len(w) > 1 and ink(np.concatenate([a + (b - a) * np.linspace(0.05, 0.95, 7)[:, None] for a, b in zip(w, w[1:])])) < 0.8:
                wrong.append(f"a {p['kind']} is in the file but not visible on the rendered sheet")
    for d in sheet["dims"]:
        a, b = d["line"][[0, -1]]
        if ink(a + (b - a) * np.linspace(0.05, 0.95, 20)[:, None]) < 0.4:
            wrong.append(f"the dimension line of {d['text']['said']} is not visible on the rendered sheet")
    texts = [d["text"] for d in sheet["dims"]] + [t for b in sheet["balloons"] for t in b["texts"]] + [t for n in sheet["notes"] for t in n["texts"]]
    for t in texts:
        q = t["box"]
        half = (q[1] - q[0]) / 2
        box = (q.mean(0), float(np.linalg.norm(half)), float(np.linalg.norm(q[3] - q[0])) / 2, half / np.linalg.norm(half))
        if word_ink(box) <= 0.03 or light(box) < 0.4:
            wrong.append(f"{t['said']!r} can't be read on the rendered sheet")
    return list(dict.fromkeys(wrong))
