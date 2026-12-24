"""Piping isometrics (blender/isometric.py) on made-up runs: pure numpy and SVG. The sheets are read back with the verifier's code (blender/isocheck.py)."""
import math
import re
import sys
from pathlib import Path
from xml.dom import minidom

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import isocheck  # noqa: E402
import isometric  # noqa: E402
import piping  # noqa: E402

X, Y, Z = np.eye(3)


def corner(p):
    a, b = np.asarray(p["start"], float), np.asarray(p["end"], float)
    s = np.linalg.lstsq(np.stack([p["way_in"], p["way_out"]], 1), b - a, rcond=None)[0]
    return a + s[0] * np.asarray(p["way_in"])


def two_lines(points, size="DN100", flanges=("PN16", "PN16"), valves=(), tees=(), supports=(), reducers=(None, None), to=("Tank T-1", "Pump A"), name="P-103"):
    """A run through these points as isometric.py takes it, and as the verifier would measure it."""
    pts, dn = [np.asarray(p, float) for p in points], piping.pipe_size(size)
    parts = piping.pieces(pts, dn, *flanges, ((0, 0, 1), (0, 0, 1)), reducers)
    for v in valves:
        i, new = piping.valve(parts, v, dn, "PN16")
        parts[i:i + 1] = new
    for near, facing, branch in tees:
        i, new, _ = piping.tee(parts, np.asarray(near, float), np.asarray(facing, float), dn, piping.pipe_size(branch))
        parts[i:i + 1] = new
    pieces, measured = [], {}
    for n, p in enumerate(parts):
        kind, mid, more = p["kind"], None, {}
        words = [size, kind] if kind != "pipe" else [size, "pipe", f"{dn['od']:g}", f"{dn['wall']:g}"]
        if kind == "flange":
            ends = [p["at"], p["at"] - p["facing"] * p["length"]]
            words, what = [p["size"]["name"], "PN16", "flange"], f"{p['size']['name']} PN16 weld neck flange"
        elif kind == "tee":
            mid = p["at"]
            ends = [mid - p["way"] * p["half"], mid + p["way"] * p["half"], mid + p["facing"] * p["up"]]
            what = f"{size} x {p['branch']['name']} tee"
        else:
            ends = [p["start"], p["end"]]
            what = f"{size} pipe {dn['od']:g} x {dn['wall']:g}"
        if kind == "bend":
            mid, what = corner(p), f"{size} bend {p['angle']:.0f} deg"
            words.append(f"{p['angle']:.0f}")
        if kind == "valve":
            what, more = f"{size} {p['valve']} valve PN16 {p['length']:g}", {"valve": p["valve"], "stem": p["stem"] if p["valve"] != "check" else None}
            words = [size, p["valve"], "valve", "PN16"]
        if kind == "reducer":
            big, small = sorted((s["name"] for s in p["sizes"]), key=lambda s: -int(s[2:]))
            what, words = f"{big} x {small} {p['style'].split('_')[0]} reducer", [big, small, p["style"].split("_")[0]]
            more = {"big": 0 if p["sizes"][0]["dn"] > p["sizes"][1]["dn"] else 1}
        called = p["name"] if kind == "valve" else f"{name} {kind} {n}"
        pieces.append({"guid": f"g{n}", "kind": kind, "what": what, "name": called, "ends": [np.asarray(e, float) for e in ends], "mid": mid, **more})
        measured[f"g{n}"] = {"name": called, "kind": kind, "ends": [np.asarray(e, float) for e in ends], "corner": mid, "words": words, "angle": p.get("angle"), "stem": more.get("stem"), "axis": p["way_in"] if kind == "reducer" else None}
    nodes = []
    for p in pieces:
        for e in p["ends"]:
            node = next((q for q in nodes if np.linalg.norm(q["at"] - e) < 0.5), None)
            if node is None:
                nodes.append(node := {"at": e, "guids": frozenset()})
            node["guids"] |= {p["guid"]}
    for q in nodes:
        kinds = [measured[g]["kind"] for g in q["guids"]]
        bolted = len(kinds) > 1 and set(kinds) <= {"flange", "valve"}
        q["weld"] = len(kinds) > 1 and not bolted
        q["stop"] = bolted or len(kinds) == 1 or "reducer" in kinds
    loose = [q["at"] for q in nodes if len(q["guids"]) == 1]
    ends = [{"at": e, "to": to[0] if np.linalg.norm(e - pts[0]) < 1 else to[1] if np.linalg.norm(e - pts[-1]) < 1 else "P-104"} for e in loose]
    held = [{"name": f"{name} support {i}", "at": np.asarray(at, float), "from": kind} for i, (at, kind) in enumerate(supports, 1)]
    return {"guid": "s", "name": name, "pieces": pieces, "supports": held, "ends": ends}, {"pieces": measured, "nodes": nodes, "ends": ends, "supports": held}


def sheet(line, first="A3", north=None):
    doc = minidom.getDOMImplementation().createDocument("http://www.w3.org/2000/svg", "svg", None)
    drawn = isometric.sheet(doc, line, first, north)
    root = doc.documentElement
    for g in drawn["groups"]:
        root.appendChild(g)
    return doc, drawn


def wrong_with(doc, drawn, measured, north=(0.0, 1.0)):
    root = minidom.parseString(doc.toxml()).documentElement
    return isocheck.problems(root, measured, *drawn["room"], north)


def valve(name, kind, near, stem=None):
    return {"name": name, "kind": kind, "near": np.asarray(near, float), "stem": stem}


RISER = [(0, 0, 720), (0, 0, 2600), (1640, 0, 2600), (1640, 340, 2600), (2160, 340, 2600), (2160, 0, 2600), (3900, 0, 2600)]
FULL = dict(valves=[valve("V-1", "check", (0, 0, 1100)), valve("V-2", "gate", (0, 0, 1700), X)], tees=[((900, 0, 2600), Y, "DN100")],
            supports=[((500, 0, 2600), "floor"), ((3000, 0, 2600), "wall")])
RUNS = {
    "straight": ([(0, 0, 1000), (2000, 0, 1000)], {}),
    "corner": ([(0, 0, 1000), (2000, 0, 1000), (2000, 1500, 1000)], {}),
    "detour": (RISER, FULL),
    "slant": ([(0, 0, 500), (1500, 0, 500), (2300, 800, 500), (4000, 800, 500), (4000, 800, 1500)], dict(valves=[valve("V-9", "ball", (1900, 400, 500), Z)])),
    "sloping up": ([(0, 0, 500), (0, 1500, 500), (0, 2300, 1300), (0, 4000, 1300)], {}),
    "over and back": ([(0, 0, 1000), (0, 0, 3000), (3000, 0, 3000), (3000, 2000, 3000), (3000, 2000, 1500), (1000, 2000, 1500), (1000, -1500, 1500)], dict(flanges=(None, None))),
}


@pytest.mark.parametrize("name", RUNS)
def test_a_sheet_says_what_the_model_has(name):
    points, more = RUNS[name]
    line, measured = two_lines(points, **more)
    doc, drawn = sheet(line)
    assert drawn["paper"] == "A3"
    assert wrong_with(doc, drawn, measured) == []


@pytest.mark.parametrize("style", ["concentric", "eccentric_flat_top", "eccentric_flat_bottom"])
def test_a_reducer_at_a_nozzle(style):
    red = piping.reducer(piping.pipe_size("DN100"), {"od": 168.3, "bolts": None}, style, -X)
    start = np.array([0, 0, 1000.0])
    line, measured = two_lines([start, (2000, 0, 1000), (2000, 0, 2200)], reducers=(red, None), flanges=(None, "PN16"))
    doc, drawn = sheet(line)
    assert wrong_with(doc, drawn, measured) == []


def test_what_lines_up_in_the_model_lines_up_on_paper():
    line, _ = two_lines(RISER, **FULL)
    place = isometric.spread(line, (1, 1, 1))
    on = [isometric.on_paper(place(np.array(p, float))) for p in ((0, 0, 2600), (1640, 0, 2600), (2160, 0, 2600), (3900, 0, 2600))]
    assert max(abs(isometric.turn(p - on[0], on[-1] - on[0])) for p in on) < 1e-6
    assert abs(isometric.turn(on[-1] - on[0], isometric.on_paper(X))) < 1e-6


def test_long_and_short_pipes_both_fit():
    line, measured = two_lines([(0, 0, 0), (90000, 0, 0), (90000, 400, 0), (90000, 400, 30000)])
    doc, drawn = sheet(line)
    assert drawn["paper"] == "A3" and wrong_with(doc, drawn, measured) == []


def test_a_line_too_long_for_the_paper_gets_a_larger_sheet_and_one_too_long_for_any_says_so():
    stairs = [(0, 0, 0)]
    for i in range(24):
        stairs += [tuple(np.array(stairs[-1]) + (700, 0, 0)), tuple(np.array(stairs[-1]) + (700, 0, 700))]
    line, measured = two_lines(stairs[:32])
    doc, drawn = sheet(line)
    assert drawn["paper"] in ("A2", "A1", "A0") and wrong_with(doc, drawn, measured) == []
    longer = [tuple(np.array((0, 0, 0)) + (700 * ((i + 1) // 2), 0, 700 * (i // 2))) for i in range(400)]
    with pytest.raises(isometric.TooLong, match="A0"):
        sheet(two_lines(longer)[0])


def test_a_small_sheet_is_used_when_it_was_asked_for_and_is_enough():
    line, measured = two_lines(RUNS["straight"][0])
    doc, drawn = sheet(line, "A4")
    assert drawn["paper"] == "A4" and wrong_with(doc, drawn, measured) == []


def test_north_is_the_models():
    line, measured = two_lines(RUNS["corner"][0])
    doc, drawn = sheet(line, north=30.0)
    assert wrong_with(doc, drawn, measured, (-0.5, 3 ** 0.5 / 2)) == []
    assert any("north" in p for p in wrong_with(doc, drawn, measured))


def edit(doc, old, new, count=1):
    said = doc.toxml()
    assert re.search(old, said), old
    return minidom.parseString(re.sub(old, new, said, count=count))


FAULTS = {
    "a wrong length": (lambda d: edit(d, r">1740<", ">1470<"), "1470"),
    "a wrong height": (lambda d: edit(d, r"EL \+2\.600<", "EL +2.900<"), "EL"),
    "a wrong quantity": (lambda d: edit(d, r'(data-col="quantity"[^>]*>)5<', r"\g<1>6<"), "the list has 6"),
    "a wrong balloon": (lambda d: edit(d, r'(balloon" data-guid="g1".*?<circle.*?<text[^>]*>)\d+<', r"\g<1>4<"), "numbered 4"),
    "a wrong valve name": (lambda d: edit(d, r">V-2<", ">V-3<"), "V-3"),
    "a wrong end": (lambda d: edit(d, r">Tank T-1<", ">Tank T-2<"), "T-2"),
    "a wrong cut length": (lambda d: edit(d, r"(Cut[^<]*?)\d{3,}", r"\g<1>999"), "cut lengths"),
    "a support elsewhere": (lambda d: edit(d, r'(data-col="x"[^>]*>)\d+<', r"\g<1>77<"), "support"),
}


@pytest.mark.parametrize("fault", FAULTS)
def test_the_check_finds(fault):
    line, measured = two_lines(RISER, **FULL)
    doc, drawn = sheet(line)
    spoil, says = FAULTS[fault]
    assert any(says in p for p in wrong_with(spoil(doc), drawn, measured)), wrong_with(spoil(doc), drawn, measured)


def drop(doc, cls, which=0):
    doc = minidom.parseString(doc.toxml())
    g = [n for n in doc.getElementsByTagName("g") if n.getAttribute("class").split()[:1] == [cls]][which]
    g.parentNode.removeChild(g)
    return doc


@pytest.mark.parametrize("cls,says", [("blender-mcp-iso-piece", "missing"), ("blender-mcp-iso-balloon", "no balloon"), ("blender-mcp-iso-note", ""), ("blender-mcp-iso-north", "north")])
def test_the_check_finds_what_was_left_out(cls, says):
    line, measured = two_lines(RISER, **FULL)
    doc, drawn = sheet(line)
    assert any(says in p for p in wrong_with(drop(doc, cls), drawn, measured))


def test_the_check_misses_no_dimension_that_was_left_out():
    line, measured = two_lines(RUNS["corner"][0])
    doc, drawn = sheet(line)
    for i in range(sum(n.getAttribute("class") == "blender-mcp-iso-dim" for n in doc.getElementsByTagName("g"))):
        assert any("no dimension" in p for p in wrong_with(drop(doc, "blender-mcp-iso-dim", i), drawn, measured))


def test_a_pipe_drawn_the_wrong_way_is_found():
    line, _ = two_lines([(0, 0, 1000), (2000, 0, 1000), (2000, 1500, 1000)])
    _, measured = two_lines([(0, 0, 1000), (2000, 0, 1000), (2000, -1500, 1000)])
    doc, drawn = sheet(line)
    assert any("another way" in p for p in wrong_with(doc, drawn, measured))


def test_what_cannot_be_seen_on_the_picture_is_found():
    line, _ = two_lines(RUNS["corner"][0])
    root = sheet(line)[0].documentElement
    seen = lambda ink=1.0, words=0.4, shade=0.6: isocheck.unseen(root, lambda pts: ink, lambda box: words, lambda box: shade)  # noqa: E731
    assert seen() == [] and seen(words=0.72) == [], "small leaning print blurs to a lot of grey, and is still print"
    assert any("pipe" in p for p in seen(ink=0.0))
    assert any("2000" in p and "read" in p for p in seen(words=0.0))
    assert any("read" in p for p in seen(shade=0.1)), "words on something black"


@pytest.mark.parametrize("lean", [0, 30])
def test_print_is_greyer_than_what_lies_on_it(lean):
    way = np.array([math.cos(math.radians(lean)), math.sin(math.radians(lean))])
    box, px = (np.array([20.0, 20.0]), 4.0, 0.9, way), lambda p: np.asarray(p) * 3
    page = np.ones((120, 120))
    ys, xs = np.mgrid[0:120, 0:120]
    at = np.stack([xs / 3 - 20, ys / 3 - 20], -1)
    along, off = at @ way, at @ np.array([-way[1], way[0]])
    print_ = np.where((np.abs(along) < 4) & (np.abs(off) < 0.9) & (np.floor(along / 0.45) % 2 == 0), 0.2, page)
    assert isocheck.shade(print_, px, box) > 0.45
    assert isocheck.shade(np.where((np.abs(along) < 5) & (np.abs(off) < 1.2), 0.0, page), px, box) < 0.1, "a black patch"
    assert isocheck.shade(np.where(np.abs(off) < 0.45, 0.0, print_), px, box) < 0.4, "a pipe through it"


def test_the_frame_and_the_title_block_of_a_sheet():
    import drawcheck
    page = """<svg xmlns="http://www.w3.org/2000/svg"><g class="blender-mcp-title"><path class="frame" d="M10,10 L410,10 L410,287 L10,287 Z"/>
              <path class="frame" d="M133,287 L133,267 L410,267"/></g></svg>"""
    inside, block = drawcheck.frame_and_block(minidom.parseString(page).documentElement)
    assert [list(c) for c in (*inside, *block)] == [[10, 10], [410, 287], [133, 267], [410, 287]]


ACROSS = [(0, 0, 500), (1500, 0, 500), (2300, -800, 500), (4000, -800, 500)]  # towards the back right: straight up on paper, like a stem


def test_a_slanting_pipe_that_hides_its_valve_is_seen_from_another_side():
    line, measured = two_lines(ACROSS, valves=[valve("V-101", "gate", (1900, -400, 500), Z)])
    doc, drawn = sheet(line)
    assert wrong_with(doc, drawn, measured) == []
    shaft = isocheck.read(minidom.parseString(doc.toxml()).documentElement)["north"]
    assert shaft[-1][0] < shaft[0][0], "the arrow shows the reader that the view has turned: north is to the left now"
    assert {"x 4000  y -800", "x 0  y 0"} <= {t.firstChild.data for t in doc.getElementsByTagName("text")}, "places are still the model's"


def test_an_arrow_that_doesnt_match_the_view_is_found():
    line, measured = two_lines(RUNS["corner"][0])
    doc, drawn = sheet(line)
    turned = isometric._north(doc, np.array([40.0, 40.0]), -90.0)
    old = next(g for g in doc.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-iso-north")
    old.parentNode.replaceChild(turned, old)
    assert any("another way" in p for p in wrong_with(doc, drawn, measured))


def test_a_line_no_side_shows_says_why():
    both = [(0, 0, 500), (1500, 0, 500), (2300, -800, 500), (4000, -800, 500), (4800, 0, 500), (6500, 0, 500)]
    line, _ = two_lines(both, valves=[valve("V-1", "gate", (1900, -400, 500), Z), valve("V-2", "gate", (4400, -400, 500), Z)])
    with pytest.raises(isometric.TooLong, match="V-[12]"):
        sheet(line)


def numbers(doc):
    return [t.firstChild.data for g in doc.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-iso-dim" for t in g.getElementsByTagName("text")]


@pytest.mark.parametrize("style", ["eccentric_flat_top", "eccentric_flat_bottom"])
@pytest.mark.parametrize("then", [(2000, 0, 2200), (2000, 0, -200)])
def test_an_eccentric_reducer_is_in_the_row_of_lengths(style, then):
    red = piping.reducer(piping.pipe_size("DN100"), {"od": 168.3, "bolts": None}, style, -X)
    start = np.array([0, 0, 1000.0])
    line, measured = two_lines([start, (2000, 0, 1000), then], reducers=(red, None), flanges=(None, "PN16"))
    one = next(p for p in line["pieces"] if p["kind"] == "reducer")
    long = round(abs(one["ends"][1][0] - one["ends"][0][0]))
    doc, drawn = sheet(line)
    assert wrong_with(doc, drawn, measured) == []
    assert str(long) in numbers(doc) and str(round(2000 - min(e[0] for e in one["ends"]))) in numbers(doc), "its length, and the whole straight with it"
    whole = str(round(2000 - min(e[0] for e in one["ends"])))
    for g in [g for g in doc.getElementsByTagName("g") if g.getAttribute("class") == "blender-mcp-iso-dim"]:
        if g.getElementsByTagName("text")[0].firstChild.data in (str(long), whole):  # with one of the two left it can still be worked out
            g.parentNode.removeChild(g)
    assert any("no dimension gives the length at P-103 reducer" in p for p in wrong_with(doc, drawn, measured))


def test_an_eccentric_reducer_between_risers_still_gets_its_length():
    red = piping.reducer(piping.pipe_size("DN100"), {"od": 168.3, "bolts": None}, "eccentric_flat_top", -X)
    line, measured = two_lines([(0, 0, 1000), (900, 0, 1000), (900, 0, 2400), (1900, 0, 2400), (1900, 0, 1000), (3000, 0, 1000)], reducers=(red, None), flanges=(None, "PN16"))
    doc, drawn = sheet(line)
    assert wrong_with(doc, drawn, measured) == []
