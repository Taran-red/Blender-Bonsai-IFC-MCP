"""Dimensions of openings in slanting and curved walls: blender/angled.py places them, blender/drawcheck.py reads them back."""
import math
import sys
from xml.dom import minidom

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "tests")]
import angled  # noqa: E402
import dimensions as dim  # noqa: E402
import drawcheck as dc  # noqa: E402

SCALE = 50
EX, EY = (1.0, 0.0), (0.0, -1.0)  # paper y runs down


def ring(*points):
    return [(*map(float, a), *map(float, b)) for a, b in zip(points, points[1:] + points[:1])]


def slanting(start, end, thick, gaps=()):
    """(the wall's outline, its openings' outlines): a straight wall with its body on the left of start -> end."""
    a, b = np.array(start, float), np.array(end, float)
    size = np.linalg.norm(b - a)
    d = (b - a) / size
    n = np.array([-d[1], d[0]])
    at = lambda s, o: tuple(a + d * s + n * o)  # noqa: E731
    stops = [0.0, *(v for g in gaps for v in g), size]
    body = [e for s, t in zip(stops[::2], stops[1::2]) for e in ring(at(s, 0), at(t, 0), at(t, thick), at(s, thick))]
    return body, [ring(at(s, -50), at(t, -50), at(t, thick + 50), at(s, thick + 50)) for s, t in gaps]


def curved(centre, inner, outer, first, last, gaps=()):
    """A wall round `centre` from angle first to last (degrees), its openings square boxes: gaps = [(angle of the middle, width)]."""
    c = np.array(centre, float)
    on = lambda r, a: tuple(c + r * np.array([math.cos(a), math.sin(a)]))  # noqa: E731
    half = lambda r, w: math.asin(w / 2 / r)  # noqa: E731
    first, last = math.radians(first), math.radians(last)
    cuts = [(first, first)] + [(math.radians(m) - 0, w) for m, w in gaps] + [(last, last)]
    sides = {r: [first, *(v for m, w in cuts[1:-1] for v in (m - half(r, w), m + half(r, w))), last] for r in (inner, outer)}
    body, holes = [], []
    for k in range(0, len(sides[inner]), 2):
        arc = {r: [on(r, a) for a in np.linspace(sides[r][k], sides[r][k + 1], 12)] for r in sides}
        body += ring(*arc[outer], *arc[inner][::-1])
    for m, w in cuts[1:-1]:
        o, t = np.array([math.cos(m), math.sin(m)]), np.array([-math.sin(m), math.cos(m)])
        holes.append(ring(*(tuple(c + o * r + t * s) for r, s in ((inner - 80, -w / 2), (outer + 80, -w / 2), (outer + 80, w / 2), (inner - 80, w / 2)))))
    return body, holes


def drawn(walls, holes, texts=(), lines=(), change=None):
    """A sheet with the rows as drawn. holes: [(wall number, outline)]."""
    every = [p for w in walls for e in w for p in (e[:2], e[2:])]
    rows = angled.rows(walls, holes, texts=texts, lines=lines, scale=SCALE, frame=(EX, EY), bounds=dim._bounds(every))
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    g = dim.group(doc)
    dim.beside(doc, g, rows, (0.0, 0.0), EX, EY, SCALE)
    doc.documentElement.appendChild(g)
    if change:
        change(g)
    return doc.documentElement


def sheet(*args, **kw):
    """The rows read back by the verifier's own reader."""
    return dc.dims(drawn(*args, **kw))


def paper(edges):
    return np.array(edges, float).reshape(-1, 2, 2) * [1, -1] / SCALE


def wrong(found, walls, holes, labels=()):
    return dc.angled_problems([d for d in found if d["angled"]], found, [paper(w) for w in walls], [(f"O{i}", n, paper(h)) for i, (n, h) in enumerate(holes)],
                              [(1.0, 0.0), (0.0, 1.0)], SCALE, list(labels))


SLANT, HOLES = slanting((0, 0), (4000, 3000), 200, [(1000, 1900), (3000, 4200)])
PAIR = [(0, h) for h in HOLES]


def test_a_slanting_wall_gets_a_row_along_its_face():
    found = sheet([SLANT], PAIR)
    assert [d["mm"] for d in found] == [1000, 900, 1100, 1200, 800] and all(d["angled"] for d in found)
    way = (found[0]["b"] - found[0]["a"]) / np.linalg.norm(found[0]["b"] - found[0]["a"])
    assert abs(way @ [0.8, -0.6]) == pytest.approx(1, abs=1e-6)
    assert wrong(found, [SLANT], PAIR) == []


BENT, GAP = curved((0, 0), 3900, 4100, 0, 110, [(45, 900)])
BOW = [(0, GAP[0])]


@pytest.mark.parametrize("middle", [45, 90, 20])  # at 90 degrees the opening is square to the plan, its wall still curved
def test_a_curved_wall_is_measured_round_its_face(middle):
    body, holes = curved((0, 0), 3900, 4100, 0, 110, [(middle, 900)])
    found = sheet([body], [(0, holes[0])])
    r = min((3900, 4100), key=lambda r: abs(sum(d["mm"] for d in found) - r * math.radians(110)))
    assert len(found) == 3 and all(d["curved"] and d["sign"] for d in found)
    assert sum(d["mm"] for d in found) == pytest.approx(r * math.radians(110), abs=2)
    assert round(2 * r * math.asin(450 / r)) in [d["mm"] for d in found]  # a little more than the 900 straight across
    assert wrong(found, [body], [(0, holes[0])]) == []


def test_its_line_follows_the_wall_with_an_arrow_at_every_end():
    root = drawn([BENT], BOW)
    for d in dc.dims(root):
        far = np.hypot(*(d["line"] * [1, -1]).T) * SCALE
        assert np.ptp(far) < 0.5 and len(d["line"]) > 5
    arrows = [dc.path_vertices(p.getAttribute("d")) for p in root.getElementsByTagName("path") if p.getAttribute("class") == "arrow"]
    assert len(arrows) == 2 * 3 + 1  # and the radius has one
    for tip, one, other, *_ in arrows:  # slim: three times as long as wide
        long, wide = np.hypot(*(np.array(tip) - (np.array(one) + other) / 2)), np.hypot(*(np.array(one) - other))
        assert long == pytest.approx(3 * wide, rel=0.05) and long <= 2.01
    assert not [p for p in root.getElementsByTagName("path") if p.getAttribute("class") == "tick"]


def test_a_curved_wall_says_its_radius():
    found = dc.radii(drawn([BENT], BOW))
    assert len(found) == 1 and found[0]["mm"] in (3900, 4100)
    tip, tail = found[0]["tip"], found[0]["tail"]
    assert np.hypot(*tip) * SCALE == pytest.approx(found[0]["mm"], abs=1)
    assert abs(tip[0] * tail[1] - tip[1] * tail[0]) / np.hypot(*tip) < 0.01  # its line points at the centre
    assert dc.radius_problems(found, [paper(BENT)], [0], SCALE, []) == []


def test_a_curve_with_uneven_sides_is_still_round():
    """As some meshes come: every other corner a little inside the true circle, the sides now long, now short."""
    c, turns = np.array([0.0, 0.0]), np.radians(np.arange(0, 75, 1.4))
    face = lambda r: [tuple(c + far * np.array([math.cos(a), math.sin(a)])) for t in turns  # noqa: E731
                      for a, far in ((t, r), (t + math.radians(0.61), r - 0.3))]
    body = ring(*face(4205.9), *face(4055.9)[::-1])
    found = angled.faces(body)
    assert found and sorted(round(f.radius / 2) for f in found) == [2028, 2103]
    assert dc._shape(paper(body) * SCALE)[0] == "round"


def test_a_wall_neither_straight_nor_round_is_left_alone():
    """One bent wall in a file from another tool: no row fits it, and that is no fault of the drawing."""
    body = ring((0, 0), (3000, 1000), (3000, 5000), (2800, 5000), (2800, 1150), (0, 217))
    hole = ring((2700, 2000), (3100, 2000), (3100, 2900), (2700, 2900))
    body = ring((0, 0), (3000, 1000), (3000, 2000), (2800, 2000), (2800, 1150), (0, 217)) + ring((3000, 2900), (3000, 5000), (2800, 5000), (2800, 2900))
    assert sheet([body], [(0, hole)]) == [] == wrong([], [body], [(0, hole)])


def split(edges):
    """As a mesh's cut gives it: every side in two pieces, where a triangle's edge crosses the plan."""
    out = []
    for x0, y0, x1, y1 in edges:
        mx, my = x0 + (x1 - x0) * 0.37, y0 + (y1 - y0) * 0.37
        out += [(x0, y0, mx, my), (mx, my, x1, y1)]
    return out


def test_points_in_the_middle_of_a_side_are_no_corners():
    bent, holes = curved((0, 0), 3900, 4100, 0, 110, [(45, 900)])
    for walls, own in (([SLANT], PAIR), ([bent], [(0, holes[0])])):
        assert [d["mm"] for d in sheet([split(w) for w in walls], own)] == [d["mm"] for d in sheet(walls, own)] != []
    assert angled.along_plan(split(slanting((0, 0), (5000, 0), 200)[0]))


def test_a_wall_along_the_plan_is_left_to_the_other_rows():
    body, holes = slanting((0, 0), (5000, 0), 200, [(1000, 1900)])
    assert sheet([body], [(0, holes[0])]) == [] == wrong([], [body], [(0, holes[0])])


def test_it_measures_from_the_corner_that_can_be_seen():
    """The slanting wall runs into two others: its row starts at their faces, not at its own hidden ends."""
    left, right = slanting((300, -3000), (300, 3000), 300)[0], slanting((3400, 6000), (3400, -1000), 200)[0]  # x 0..300 and 3400..3600
    found = sheet([SLANT, left, right], PAIR[:1])
    assert wrong(found, [SLANT, left, right], PAIR[:1]) == []
    below = 300 / 0.8, 3400 / 0.8  # along the lower face
    above = (300 + 120) / 0.8, (3400 + 120) / 0.8  # along the upper one
    ends = {round(1000 - below[0]), round(1000 - above[0]), round(below[1] - 1900), round(above[1] - 1900)}
    assert {d["mm"] for d in found} - {900} and {d["mm"] for d in found} - {900} <= ends


def test_no_row_runs_into_a_sharp_corner():
    """A wall at 35 degrees to the slanting one leaves no space at that end on that side: the row keeps to where there is."""
    d = np.array([math.cos(math.radians(36.87 + 35)), math.sin(math.radians(36.87 + 35))])
    sharp = slanting((0, 0), tuple(d * 5000), 150)[0]
    found = sheet([SLANT, sharp], PAIR)
    assert found and wrong(found, [SLANT, sharp], PAIR) == []


def test_it_keeps_off_the_words_on_the_plan():
    clear = sheet([SLANT], PAIR)
    c = np.mean([d["box"][0] for d in clear], axis=0) * [SCALE, -SCALE]
    word = (c[0] - 500, c[1] - 200, c[0] + 500, c[1] + 200)
    moved = sheet([SLANT], PAIR, texts=[word])
    assert np.linalg.norm(moved[2]["a"] - clear[2]["a"]) > 1
    label = (np.array([c[0], -c[1]]) / SCALE, 10.0, 4.0, np.array([1.0, 0.0]))
    assert wrong(moved, [SLANT], PAIR, [label]) == [] != wrong(clear, [SLANT], PAIR, [label])


def _number(g, i, text):
    g.getElementsByTagName("text")[i].firstChild.data = text


def _drop(g, *which):
    groups = [n for n in g.getElementsByTagName("g") if "blender-mcp-dim" in n.getAttribute("class").split()]
    for i in which:
        groups[i].parentNode.removeChild(groups[i])


def _slide(g):
    """Every line 40 mm further along the wall, its numbers still right."""
    for p in g.getElementsByTagName("path"):
        if p.getAttribute("class") == "line":
            pts = [np.array(q) + np.array([0.8, -0.6]) * 40 / SCALE for q in dc.path_vertices(p.getAttribute("d"))]
            p.setAttribute("d", "M" + " L".join(f"{x:.4f},{y:.4f}" for x, y in pts))


@pytest.mark.parametrize("change,says", [
    (lambda g: _drop(g, 1), "O0 has no dimension of its width, 900"),
    (lambda g: _drop(g, 0, 2, 4), "nothing says where O0 is"),
    (lambda g: _drop(g, 0, 1, 2, 3, 4), "O1 has no dimension of its width, 1200"),
    (_slide, "isn't between two corners or openings")])
def test_what_the_check_finds(change, says):
    assert any(says in p for p in wrong(sheet([SLANT], PAIR, change=change), [SLANT], PAIR))


def test_a_false_number_is_found():
    found = sheet([SLANT], PAIR, change=lambda g: _number(g, 1, "950"))
    assert dc.dim_problems(found, SCALE, {}) == ["a dimension says 950.0 but its line is 900 mm long"]


def _curve(g, change):
    """Change the first curved line's points (n x 2, paper)."""
    p = next(p for p in g.getElementsByTagName("path") if p.getAttribute("class") == "line")
    pts = change(np.array(dc.path_vertices(p.getAttribute("d"))))
    p.setAttribute("d", "M" + " L".join(f"{x:.4f},{y:.4f}" for x, y in pts))


def _around(pts, deg):
    a = math.radians(deg)
    return pts @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])


@pytest.mark.parametrize("change,says", [
    (lambda g: _number(g, 0, "1234"), "a dimension says 1234"),
    (lambda g: _curve(g, lambda pts: _around(pts, 0.7)), "isn't between two corners or openings"),
    (lambda g: _curve(g, lambda pts: pts + [0.5, 0.5]), "isn't between two corners or openings"),
    (lambda g: _curve(g, lambda pts: pts[[0, -1]]), "is drawn as a straight line"),
    (lambda g: [p.parentNode.removeChild(p) for p in list(g.getElementsByTagName("path")) if p.getAttribute("class") == "sign"], "without the arc sign"),
    (lambda g: _drop(g, 1), "O0 has no dimension of its width")])
def test_what_the_check_finds_on_a_curve(change, says):
    assert any(says in p for p in wrong(sheet([BENT], BOW, change=change), [BENT], BOW))


def test_a_curved_line_is_looked_for_along_its_whole_length():
    line = next(d["line"] for d in sheet([BENT], BOW))
    low = line.min(0) - 2
    px = lambda p: (np.array(p) - low) * 10  # noqa: E731
    gray = np.ones(tuple(int(v) for v in ((line.max(0) - low + 2) * 10)[::-1]))
    assert dc.path_ink(gray, px, line) == 0
    for p, q in zip(line, line[1:]):
        for k in np.linspace(0, 1, 60):
            x, y = np.round(px(p + (q - p) * k)).astype(int)
            gray[y, x] = 0
    assert dc.path_ink(gray, px, line) == pytest.approx(1)
    x, y = px(line[len(line) // 2]).astype(int)
    gray[y - 12:y + 12, x - 12:x + 12] = 1
    assert dc.path_ink(gray, px, line) < 0.97  # the gap is some 5 % of it
    assert 0 <= dc.path_ink(gray, px, line[[0, -1]]) < 0.9  # one that was drawn straight


def _radius(g, change):
    change(next(n for n in g.getElementsByTagName("g") if n.getAttribute("class") == "blender-mcp-radius"))


def _aside(n):
    p = next(p for p in n.getElementsByTagName("path") if p.getAttribute("class") == "line")
    a, b = dc.path_vertices(p.getAttribute("d"))
    p.setAttribute("d", f"M{a[0]:.4f},{a[1]:.4f} L{b[0] + 3:.4f},{b[1] + 3:.4f}")


@pytest.mark.parametrize("change,says", [
    (lambda n: _number(n, 0, "R 3950"), "the radius 3950"),
    (_aside, "doesn't point"),
    (lambda n: n.parentNode.removeChild(n), "nothing says what radius")])
def test_what_the_check_finds_on_a_radius(change, says):
    found = dc.radii(drawn([BENT], BOW, change=lambda g: _radius(g, change)))
    assert any(says in p for p in dc.radius_problems(found, [paper(BENT)], [0], SCALE, []))


def test_a_row_moved_square_to_its_wall_still_measures_it():
    found = sheet([SLANT], PAIR)
    way = (found[0]["b"] - found[0]["a"]) / np.linalg.norm(found[0]["b"] - found[0]["a"])
    for d in found:
        d["a"], d["b"] = (p + np.array([-way[1], way[0]]) * 0.5 for p in (d["a"], d["b"]))
        d["line"] = np.array([d["a"], d["b"]])
    assert wrong(found, [SLANT], PAIR) == []
