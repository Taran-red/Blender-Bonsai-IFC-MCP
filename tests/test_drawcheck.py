"""The verifier's own drawing geometry (blender/drawcheck.py): pure numpy, so these run without Blender."""
import math
import sys

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "tests")]
import drawcheck as dc  # noqa: E402
import drawings  # noqa: E402

PX = 3.0  # pixels per mm of paper, as render.py draws the sheet


def sheet(arc=True, line=False, size=200):
    """A white sheet with (optionally) a door swing of radius 20 mm hinged at (10, 50) mm, closed along +x, opening
    towards -y (up the paper): drawn as one-pixel dark dots every half degree."""
    g = np.ones((size, size))
    hinge = np.array([10.0, 50.0])
    if arc:
        for t in np.arange(0, 90.01, 0.5):
            p = (hinge + 20 * np.array([math.cos(math.radians(t)), -math.sin(math.radians(t))])) * PX
            g[int(p[1]), int(p[0])] = 0.1
    if line:  # a stray straight line across the same area: not a swing
        g[int(40 * PX), :] = 0.1
    return g, hinge


def to_px(p):
    return (p[0] * PX, p[1] * PX)


def test_a_drawn_swing_is_seen():
    g, h = sheet()
    assert dc.swing_ink(g, to_px, h, (1, 0), (0, -1), 20) == 1.0


def test_an_invisible_swing_is_not():
    g, h = sheet(arc=False)
    assert dc.swing_ink(g, to_px, h, (1, 0), (0, -1), 20) == 0.0
    g, h = sheet(arc=False, line=True)
    assert dc.swing_ink(g, to_px, h, (1, 0), (0, -1), 20) < 0.7


def test_the_other_way_is_not_the_swing():
    g, h = sheet()
    assert dc.swing_ink(g, to_px, h, (1, 0), (0, 1), 20) < 0.7  # opens down instead of up: nothing drawn there


def test_too_small_to_measure():
    g, h = sheet()
    assert dc.swing_ink(g, to_px, h, (1, 0), (0, -1), 4) is None


@pytest.mark.parametrize("north", [22.5, -22.5, 67.5, 157.5, 0.0, 359.9999999])
def test_generator_and_checker_agree_on_names_at_ties(north):
    a = math.radians(north)
    tn = np.array([-math.sin(a), math.cos(a)])
    for face, side in drawings.FACADE_SIDE.items():
        assert drawings.face_name(face, north) == dc.compass_name(side[:2], tn)[0], (face, north)


def test_doors_have_a_visible_line():
    css = drawings.BLENDER_MCP_CSS.replace(" ", "")
    assert ".IfcDoorpath{stroke:#000;" in css  # ifcopenshell.draw's own style gives door paths no line at all


# ---- what a cut through a solid must look like (the verifier) and redrawing a tangled one (the generator)

def ring_prism(points, height=3000):
    from meshes import prism
    return prism(points, height)


L_SHAPE = [(0, 0), (6000, 0), (6000, 2000), (2000, 2000), (2000, 5000), (0, 5000)]


def test_a_cut_is_measured_where_the_plane_is():
    v, f = ring_prism(L_SHAPE)
    x, y, z = np.eye(3)
    cut = dc.cut(v, f, np.array([0, 0, 1200.0]), z, x, y)
    assert cut["lo"] == pytest.approx([0, 0]) and cut["hi"] == pytest.approx([6000, 5000])
    assert cut["area"] == pytest.approx(18e6)
    cut = dc.cut(v, f, np.array([4000.0, 0, 0]), x, y, z)  # past the wing: only the lower leg is there
    assert cut["lo"] == pytest.approx([0, 0]) and cut["hi"] == pytest.approx([2000, 3000]) and cut["area"] == pytest.approx(6e6)
    assert dc.cut(v, f, np.array([0, 0, 9000.0]), z, x, y) is None


def test_drawn_area_counts_holes_and_catches_a_tangle():
    square = "M0,0 L10,0 L10,10 L0,10 Z"
    assert dc.drawn_area([square]) == pytest.approx(100)
    assert dc.drawn_area([square + " M2,2 L4,2 L4,4 L2,4 Z"]) == pytest.approx(96)
    assert dc.drawn_area([square + " M20,0 L30,0 L30,10 L20,10 Z"]) == pytest.approx(200)
    assert abs(dc.drawn_area([ARC_WRONG]) / dc.drawn_area([ARC_RIGHT]) - 1) > 0.5


def _arc(r, a0, a1, n=20):
    return [(50 + r * math.cos(a0 + (a1 - a0) * i / n), 50 + r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def _path(points):
    return "M" + " L".join(f"{x:.4f},{y:.4f}" for x, y in [*points, points[0]])


ARC_RIGHT = _path(_arc(42, 0, 1.3) + _arc(40, 1.3, 0))
ARC_WRONG = _path(_arc(42, 0, 1.3) + _arc(40, 0, 1.3))  # what the engine draws for a curved wall


def test_an_outline_that_comes_back_to_a_corner_is_tangled():
    """A piece of curved wall beside an opening: the engine draws its inner arc backwards, from the corner it has just left."""
    assert drawings.tangled("M0,0 L10,-2 L20,0 L18,5 L2,5 L10,3.5 L18,5 L0,0")
    assert not drawings.tangled("M0,0 L10,-2 L20,0 L18,5 L10,3.5 L2,5 L0,0")


def test_only_a_tangled_outline_is_tangled():
    assert drawings.tangled(ARC_WRONG) and not drawings.tangled(ARC_RIGHT)
    assert not drawings.tangled("M0,0 L10,0 L10,10 L0,10 L0,0 M2,2 L4,2 L4,4 L2,4 L2,2")
    assert not drawings.tangled("M0,0 A5,5 0 0 1 5,5")


def test_a_cut_is_redrawn_from_the_solid():
    v, f = ring_prism([(1000 * x, 1000 * y) for x, y in _arc(42, 0, 1.3) + _arc(40, 1.3, 0)])
    plane = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 1.2], [0, 0, 0, 1]]
    d = drawings.cut_path(v, f, plane, 1000, (100, 200))  # paper = 100 + x/1000, 200 - y/1000
    assert not drawings.tangled(d)
    assert dc.drawn_area([d]) == pytest.approx(dc.drawn_area([ARC_RIGHT]), rel=1e-3)
    pts = np.array(drawings.path_points(d))
    assert pts.min(0) == pytest.approx([100 + 50 + 40 * math.cos(1.3), 200 - 50 - 42 * math.sin(1.3)], abs=0.01)
    # the page offset is where the plane's own origin lies, which a section has in the middle of the building
    moved = drawings.cut_path(v, f, [[1, 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 1.2], [0, 0, 0, 1]], 1000, (100, 200))
    assert np.array(drawings.path_points(moved)).min(0) == pytest.approx(pts.min(0) - [5, 0])
    v2, f2 = ring_prism(L_SHAPE)
    assert drawings.cut_path(v2, f2, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 9], [0, 0, 0, 1]], 100, (0, 0)) is None


# ---- dimension lines that run along something drawn, where the two read as one line

def _dim(a, b):
    return {"mm": 100.0 * float(np.linalg.norm(np.subtract(b, a))), "a": np.array(a, float), "b": np.array(b, float)}


def test_a_dimension_line_along_a_drawn_edge_is_hidden():
    stair_edge = [(np.array([20.0, 5.0]), np.array([20.0, 45.0]))]
    assert dc.hidden_dims([_dim((20.3, 0), (20.3, 100))], stair_edge)
    assert dc.hidden_dims([_dim((20.3, 100), (20.3, 0))], stair_edge)  # whichever way it was drawn
    assert not dc.hidden_dims([_dim((22.0, 0), (22.0, 100))], stair_edge)


def test_an_edge_in_pieces_hides_a_line_too():
    pieces = [(np.array([20.0, 2.8 * i]), np.array([20.0, 2.8 * (i + 1)])) for i in range(14)]
    assert dc.hidden_dims([_dim((20.2, 0), (20.2, 100))], pieces)


def test_crossing_or_barely_meeting_an_edge_hides_nothing():
    across = [(np.array([10.0, 50.0]), np.array([30.0, 50.0]))]
    stub = [(np.array([20.0, 0.0]), np.array([20.0, 2.0]))]
    assert not dc.hidden_dims([_dim((20, 0), (20, 100))], across + stub)


def test_a_line_through_close_hatching_is_not_blamed():
    """Treads 1 mm of paper apart: there is no clear place between them."""
    treads = [(np.array([float(x), 0.0]), np.array([float(x), 40.0])) for x in range(10, 31)]
    assert not dc.hidden_dims([_dim((20.1, 0), (20.1, 40))], treads)


def test_two_dimension_lines_on_top_of_each_other():
    two = [_dim((0, 0), (0, 50)), _dim((0.2, 20), (0.2, 70))]
    assert dc.hidden_dims(two, [])
    assert not dc.hidden_dims([_dim((0, 0), (0, 50)), _dim((0, 50), (0, 90))], [])  # a row, end to end


def test_drawn_lines_are_read_per_outline():
    from xml.dom import minidom
    g = minidom.parseString('<g><g class="IfcStair"><path d="M0,0 L10,0 L10,5 Z M40,40 L50,40"/></g></g>').documentElement
    got = {tuple(map(float, (*p, *q))) for p, q in dc.drawn_lines(g)}
    assert got == {(0, 0, 10, 0), (10, 0, 10, 5), (10, 5, 0, 0), (40, 40, 50, 40)}
