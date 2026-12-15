"""The verifier's own drawing geometry (blender/drawcheck.py): pure numpy, so these run without Blender."""
import math
import sys

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path.insert(0, str(ROOT / "blender"))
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
