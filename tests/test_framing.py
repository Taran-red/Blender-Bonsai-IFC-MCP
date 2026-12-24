"""Column and beam sections (blender/framing.py) and the verifier's own measuring of them (blender/framecheck.py). Pure numpy:
runs in the server's Python and in Blender's."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import framecheck as fc  # noqa: E402
import framing  # noqa: E402

HEA200 = {"depth": 190, "width": 200, "web": 6.5, "flange": 10, "radius": 18}


def outline(s):
    """A section's outline, anticlockwise, for the tests' own solids (holes come second)."""
    w, d = s["width"] / 2, s["depth"] / 2
    if s["shape"] == "i":
        r, x, y = s["radius"], s["web"] / 2, d - s["flange"]
        fillet = [(x + r - r * math.cos(a), y - r + r * math.sin(a)) for a in np.linspace(0, math.pi / 2, 17)] if r else [(x, y)]
        quarter = [*fillet, (w, y), (w, d)]  # from the web up into the top right flange
        right = [(a, -b) for a, b in quarter[::-1]] + quarter
        return [right + [(-a, -b) for a, b in right]]
    ring = lambda a, b: [(a, -b), (a, b), (-a, b), (-a, -b)]  # noqa: E731
    circle = lambda r: [(r * math.cos(t), r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 65)[:-1]]  # noqa: E731
    make = circle if s["shape"] in ("circle", "pipe") else None
    out = [make(w) if make else ring(w, d)]
    if s["shape"] in ("box", "pipe"):
        out.append((make(w - s["wall"]) if make else ring(w - s["wall"], d - s["wall"]))[::-1])
    return out


def solid(s, length):
    verts, faces = [], []
    for ring in outline(s):
        n, k = len(ring), len(verts)
        verts += [(x, y, 0) for x, y in ring] + [(x, y, length) for x, y in ring] + [(0, 0, 0), (0, 0, length)]
        for i in range(n):
            j = (i + 1) % n
            faces += [(k + i, k + j, k + n + j), (k + i, k + n + j, k + n + i), (k + 2 * n, k + j, k + i), (k + 2 * n + 1, k + n + i, k + n + j)]
    return np.array(verts, float), np.array(faces)


# ---- sections by name

def test_every_standard_section_has_its_published_area():
    assert len(framing.STANDARD) == 66 and set(framing.STANDARD) == set(fc.PUBLISHED)
    for name in framing.STANDARD:
        s = framing.section(name)
        area = 2 * s["width"] * s["flange"] + (s["depth"] - 2 * s["flange"]) * s["web"] + (4 - math.pi) * s["radius"] ** 2
        assert area / 100 == pytest.approx(fc.PUBLISHED[name][3], rel=0.006), name
        assert (s["depth"], s["width"], s["flange"]) == fc.PUBLISHED[name][:3], name


@pytest.mark.parametrize("said", ["HEA200", "HEA 200", "hea-200", "HE 200 A", "he200a"])
def test_a_name_may_be_written_in_the_usual_ways(said):
    s = framing.section(said)
    assert s["name"] == "HEA200" and {k: s[k] for k in HEA200} == HEA200
    assert fc.expected(said) == fc.expected("HEA200")


@pytest.mark.parametrize("said,answer", [("HEA210", "HEA200, HEA220"), ("IPE 310", "IPE300"), ("W12x26", "HEA100"), ("UB 203", "own sizes")])
def test_an_unknown_name_says_what_there_is(said, answer):
    with pytest.raises(ValueError, match=answer):
        framing.section(said)


@pytest.mark.parametrize("profile,name", [
    ({"shape": "rectangle", "width": 300, "depth": 500}, "300 x 500"), ({"shape": "circle", "diameter": 400}, "Round 400"),
    ({"shape": "box", "width": 200, "depth": 100, "wall": 8}, "Box 200 x 100 x 8"), ({"shape": "pipe", "diameter": 168.3, "wall": 7.1}, "Pipe 168.3 x 7.1"),
    ({"shape": "i", "width": 250, "depth": 600, "web": 10, "flange": 20}, "I 600 x 250 x 10 x 20")])
def test_own_sizes_get_a_name(profile, name):
    assert framing.section(profile)["name"] == name


@pytest.mark.parametrize("profile,says", [
    ({"shape": "rectangle", "width": 0, "depth": 500}, "positive"), ({"shape": "rectangle", "width": 300}, "depth"),
    ({"shape": "rectangle", "width": 300, "depth": 500, "wall": 5}, "wall is not"),
    ({"shape": "box", "width": 200, "depth": 100, "wall": 50}, "leaves no hollow"), ({"shape": "pipe", "diameter": 100, "wall": 60}, "leaves no hollow"),
    ({"shape": "i", "width": 200, "depth": 200, "web": 210, "flange": 10}, "web"), ({"shape": "i", "width": 200, "depth": 200, "web": 10, "flange": 100}, "flange"),
    ({"shape": "i", "width": 200, "depth": 200, "web": 10, "flange": 10, "radius": 96}, "radius")])
def test_sections_that_cannot_be(profile, says):
    with pytest.raises(ValueError, match=says):
        framing.section(profile)


# ---- the checker measures what was built

OWN = [{"shape": "rectangle", "width": 300, "depth": 500}, {"shape": "circle", "diameter": 400}, {"shape": "box", "width": 200, "depth": 100, "wall": 8},
       {"shape": "pipe", "diameter": 168.3, "wall": 7.1}, {"shape": "i", "width": 250, "depth": 600, "web": 10, "flange": 20}]


@pytest.mark.parametrize("profile", ["HEA200", "HEB300", "IPE300", *OWN], ids=str)
def test_a_right_member_passes(profile):
    m = fc.member(*solid(framing.section(profile), 3000), profile, 3000)
    assert m["problems"] == [] and m["length_mm"] == 3000


def turned(verts):
    return verts @ np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1]])


@pytest.mark.parametrize("built,asked,change,says", [
    ("HEA220", "HEA200", None, "across"), ("HEB200", "HEB200", turned, "turned"), ("IPE300", "IPE300", turned, "across"),
    ("HEA200", "HEA200", lambda v: v + [0, 0, 100], "starts"), ("HEA200", "HEA200", lambda v: v * [1, 1, 1.1], "long"),
    ("HEA200", "HEA200", lambda v: v + [30, 0, 0], "off its line"),
    ({"shape": "i", "width": 200, "depth": 190, "web": 9, "flange": 10}, "HEA200", None, "cross-section"),
    ({"shape": "rectangle", "width": 200, "depth": 100}, OWN[2], None, "cross-section")])
def test_wrong_members_are_caught(built, asked, change, says):
    v, f = solid(framing.section(built), 3000)
    m = fc.member(change(v) if change else v, f, asked, 3000)
    assert any(says in p for p in m["problems"]), m


def test_the_table_the_checker_uses_is_its_own():
    assert "framing" not in Path(fc.__file__).read_text(encoding="utf-8").split('"""', 2)[2]


# ---- what a beam's ends rest on

def block(lo, hi):
    lo, hi = np.array(lo, float), np.array(hi, float)
    s = {"shape": "rectangle", "width": hi[0] - lo[0], "depth": hi[1] - lo[1]}
    v, f = solid(s, hi[2] - lo[2])
    return v + [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]], f


BEAM = {"start": np.array([0., 0., 3000.]), "along": np.array([1., 0., 0.]), "length": 6000., "width": 150., "depth": 300.}  # top at 3000


@pytest.mark.parametrize("post,held", [
    (((-100, -100, 0), (100, 100, 2700)), True),  # stands on the post
    (((-100, -100, 0), (100, 100, 3000)), True),  # runs into the middle of the post, its end inside
    (((-200, -100, 0), (0, 100, 3000)), True),  # butts against its face
    (((-100, -100, 0), (100, 100, 2600)), False),  # the post is 100 mm too short
    (((-400, -100, 0), (-150, 100, 3000)), False)])  # and here the beam is
def test_an_end_is_held_or_not(post, held):
    other = {"post": block(*post), "far": block((5900, -100, 0), (6100, 100, 2700))}
    assert fc.ends(BEAM, other) == ["post" if held else None, "far"]


def test_the_ends_of_a_sloping_beam():
    """From 3 m up to 6 m over 4 m: its section leans with it when cut square, and is upright and taller when cut plumb."""
    up = {"start": np.array([0., 0., 3000.]), "along": np.array([0.8, 0., 0.6]), "length": 5000., "width": 100., "depth": 200.}
    ridge = {"ridge": block((4000, -100, 5700), (4100, 100, 6000))}
    assert fc.ends({**up, "down": np.array([0., 0., -250.])}, ridge) == [None, "ridge"]
    foot = {"pad": block((90, -100, 2700), (150, 100, 2845))}  # under the leaning lower corner at (120, 2840)
    assert fc.ends({**up, "down": np.array([120., 0., -160.])}, foot) == ["pad", None]
    assert fc.ends({**up, "down": np.array([0., 0., -250.])}, foot) == [None, None]


def test_an_end_rests_on_what_is_nearest():
    others = {"opposite": block((-60, -50, 2800), (-7, 50, 3000)), "touching": block((-7, -500, 2700), (0, 500, 3000)), "far": block((5900, -100, 0), (6100, 100, 2700))}
    assert fc.ends(BEAM, others) == ["touching", "far"]
