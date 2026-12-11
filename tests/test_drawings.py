"""Drawing helpers: SVG path parsing, view names, scale bars (blender/drawings.py) and sheet layout (blender_mcp/render.py)."""
import sys
from xml.dom import minidom

import pytest

from blender_mcp import render
from blender_mcp.state import ROOT

sys.path.insert(0, str(ROOT / "blender"))
import drawings  # noqa: E402


def group(cls, name, guid=""):
    return minidom.parseString(f'<g xmlns:ifc="x" class="{cls}" ifc:name="{name}" ifc:guid="{guid}"/>').documentElement


def test_path_points_lines_only():
    assert drawings.path_points("M1,2 L3.5,-4 L1e1,0 Z") == [(1, 2), (3.5, -4), (10, 0)]
    assert drawings.path_points("M0,0 A5,5 0 0 1 5,5") is None  # arcs are not measured


def test_view_names_follow_the_face_shown():
    # ifcopenshell.draw 0.9's "Elevation North" camera is south of the building: it shows the south face
    assert drawings.view_info(group("section", "Elevation North")) == ("elevation", "South elevation", None)
    assert drawings.view_info(group("section", "Elevation East")) == ("elevation", "East elevation", None)
    assert drawings.view_info(group("section", "Section East West")) == ("section", "Section East West", None)
    assert drawings.view_info(group("IfcBuildingStorey", "Level 1", "3Ixa")) == ("plan", "Plan Level 1", "3Ixa")
    assert drawings.view_info(group("projection", "")) is None


def test_scale_bar_length():
    assert drawings.nice_length_m(40, 100) == 2  # 2 m = 20 mm of paper at 1:100; 5 m would need 50 mm
    assert drawings.nice_length_m(40, 50) == 2
    assert drawings.nice_length_m(40, 500) == 20


def test_extent_counts_text():
    g = minidom.parseString('<g><path d="M0,0 L10,5"/><text x="50" y="50"><tspan>a</tspan></text></g>').documentElement
    x0, y0, x1, y1 = drawings.extent(g)
    assert (x0, y0) == (0, 0) and x1 > 50 and y1 > 50


def test_sheet_layout_wraps_rows():
    boxes, w, h = render.sheet_layout([(280, 200), (280, 200), (280, 200)])  # 840 px wide each at 3 px/mm
    assert boxes[0][:2] == (render.GAP, render.GAP)
    assert boxes[1][1] == boxes[0][1]  # 2 fit in 1800 px, the 3rd wraps
    assert boxes[2][1] > boxes[0][1] and w <= render.SHEET_MAX_W + render.GAP
    assert h == boxes[2][1] + 600 + render.GAP


def test_svg_size(tmp_path):
    p = tmp_path / "d.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="120.5mm" height="80mm"></svg>', encoding="utf-8")
    assert render.svg_size_mm(p) == pytest.approx((120.5, 80))
