"""Dimension lines (blender/dimensions.py) and the verifier's reading of them (blender/drawcheck.py), without IFC."""
import sys
from xml.dom import minidom

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "tests")]
import dimensions as dim  # noqa: E402
import drawcheck as dc  # noqa: E402


def edges(*points):
    return [(*a, *b) for a, b in zip(points, points[1:] + points[:1])]


def rect(x0, y0, x1, y1):
    return edges((x0, y0), (x1, y0), (x1, y1), (x0, y1))


# a 10 x 6 m room of 200 mm walls with a 1 m door 2 m along the front, seen from the front (y = 0)
ROOM = rect(0, 0, 2000, 200) + rect(3000, 0, 10000, 200) + rect(0, 200, 200, 6000) + rect(9800, 200, 10000, 6000) + rect(200, 5800, 9800, 6000)
DOOR = [{"lo": 2000, "hi": 3000, "near": 0}]


def test_a_front_is_split_at_its_openings():
    assert [x for x, _ in dim.front(ROOM, DOOR)] == [0, 2000, 3000, 10000]
    assert [x for x, _ in dim.front(ROOM, [])] == [0, 2000, 3000, 10000]  # an unnamed gap still shows the wall behind it
    assert [x for x, _ in dim.front(rect(0, 0, 10000, 200), [])] == [0, 10000]


def test_an_opening_behind_another_wall_is_not_on_this_side():
    hidden = [{"lo": 4000, "hi": 5000, "near": 5800}]
    assert [x for x, _ in dim.front(rect(0, 0, 10000, 200) + rect(0, 5800, 10000, 6000), hidden)] == [0, 10000]


def test_an_l_shape_steps_back():
    walls = rect(0, 0, 4000, 200) + rect(3800, 200, 4000, 3000) + rect(4000, 3000, 9000, 3200)
    assert dim.front(walls, []) == [(0, 0), (4000, 0), (9000, 3000)]


def test_a_slanted_or_curved_front_is_one_piece():
    bow = [(1000 * i, 300 * (i - 4) ** 2) for i in range(9)]
    walls = [(*a, *b) for a, b in zip(bow, bow[1:])]
    assert [x for x, _ in dim.front(walls, [])] == [0, 8000]


def test_cross_walls_are_placed():
    walls = [ROOM[8:12], ROOM[12:16], rect(4000, 200, 4100, 5800)]
    assert dim.cross_walls(walls) == [0, 200, 4000, 4100, 9800, 10000]
    assert dim.cross_walls([rect(0, 0, 10000, 200)]) == []  # runs along, not across


@pytest.mark.parametrize("turn", [0, 30, -20])
def test_the_frame_follows_the_walls(turn):
    a = np.radians(turn)
    r = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    segs = [(*(r @ s[:2]), *(r @ s[2:])) for s in map(np.array, ROOM)]
    assert dim.main_angle(segs) == pytest.approx(turn, abs=0.01)


def test_short_labels_do_not_overlap():
    levels = dim.levels([0, 200, 350, 500, 9000], 100)
    assert levels[-1] == 0 and len(set(levels[:3])) == 3
    assert dim.levels([0, 3000, 6000], 100) == [0, 0]


def dims_svg(rows, scale=100):
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    g = dim.group(doc)
    for r in rows:
        dim.row(doc, g, scale=scale, **r)
    doc.documentElement.appendChild(g)
    return doc


FLAT = {"origin": (50, 80), "along": (1, 0), "out": (0, 1)}  # x to the right, rows below the drawing (paper y is down)


def test_rows_read_back_as_the_model_says():
    doc = dims_svg([{"breaks": [(0, 0), (2000, 0), (3000, 0), (10000, 0)], "at": 10, **FLAT}])
    dims = dc.dims(doc.documentElement)
    assert [d["mm"] for d in dims] == [2000, 1000, 7000]
    assert dims[1]["a"] == pytest.approx([70, 90]) and dims[1]["b"] == pytest.approx([80, 90])
    assert dc.dim_problems(dims, 100, {(1, 0): [50, 70, 80, 150]}) == []


def test_wrong_dimensions_are_caught():
    doc = dims_svg([{"breaks": [(0, 0), (2000, 0), (3000, 0)], "at": 10, **FLAT}])
    dims = dc.dims(doc.documentElement)
    assert dc.dim_problems([{**dims[0], "mm": 2100}], 100, {(1, 0): [50, 70, 80]})  # says 2100 over 20 mm of paper
    assert dc.dim_problems(dims, 100, {(1, 0): [50, 71, 80]})  # true to its own length, but not at a real edge
    assert dc.dim_problems([dims[0], dims[0]], 100, {(1, 0): [50, 70, 80]})  # two labels on top of each other


def test_dims_beside_the_drawing_read_from_the_right():
    doc = dims_svg([{"breaks": [(0, 0), (3000, 0)], "at": 10, "origin": (20, 100), "along": (0, -1), "out": (-1, 0)}])
    text = doc.getElementsByTagName("text")[0]
    assert "rotate(-90" in text.getAttribute("transform")
    d = dc.dims(doc.documentElement)[0]
    assert d["mm"] == 3000 and d["a"] == pytest.approx([10, 100]) and d["b"] == pytest.approx([10, 70])


def test_level_marks():
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    g = dim.group(doc)
    dim.level(doc, g, 40, 100, 3.0, "Upper")
    dim.level(doc, g, 40, 130, 0.0, "Ground")
    dim.level(doc, g, 40, 160, -2.75, "Cellar")
    doc.documentElement.appendChild(g)
    assert dc.level_marks(doc.documentElement) == [("Upper", 3.0, 100.0), ("Ground", 0.0, 130.0), ("Cellar", -2.75, 160.0)]
    assert "±0.000" in doc.toxml() and "+3.000" in doc.toxml()


def test_a_wall_cut_at_an_angle_is_not_dimensioned():
    from meshes import prism, turned
    v, f = prism([(-3000, -75), (3000, -75), (3000, 75), (-3000, 75)], 2700)
    across = [[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1]]  # looks along x, sees y to the right and z up
    assert dim.cut_square(v.tolist(), f.tolist(), across)
    assert not dim.cut_square(turned(v, 30).tolist(), f.tolist(), across)


def test_wall_tops():
    assert dim.wall_top([2800, 2800, 5800, 5800, 5800, 7900], 3000) == 5800
    assert dim.wall_top([2800, 2800], 3000) is None and dim.wall_top([5800, 6100], 3000) is None


# ---- the title block

FIELDS = [("project", "Project", "Corner house"), ("client", "Client", "Smith & Sons Ltd"), ("scale", "Scale", "1:100"),
          ("sheet", "Sheet", "1 of 8"), ("date", "Date", "2026-12-22"), ("revision", "Revision", "A"), ("drawn_by", "Drawn by", "TR")]


def titled(fields, title="Plan Ground", width=170):
    import drawings
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    doc.documentElement.appendChild(drawings.title_block(doc, 0, 0, width, 100, title, fields, "house.ifc   job t-r1", 100))
    return minidom.parseString(doc.toxml()).documentElement


def test_a_title_block_reads_back():
    root = titled(FIELDS)
    assert dc.title_fields(root) == {k: v for k, _, v in FIELDS}
    assert dc.title_problems(root, {k: v for k, _, v in FIELDS}) == []
    assert "client" in str(dc.title_problems(root, {"client": "Somebody else"}))
    assert "revision" in str(dc.title_problems(titled(FIELDS[:5]), {"revision": "A"}))


def test_long_words_stay_in_their_cell():
    long = [(k, label, v * 6 if k in ("project", "revision") else v) for k, label, v in FIELDS]
    root = titled(long, "Section through the very long building with a name that never seems to end, north to south")
    assert dc.title_problems(root, {k: v for k, _, v in long}) == []


def test_every_field_at_once_fits_the_narrowest_sheet():
    every = [*FIELDS, ("status", "Status", "Preliminary"), ("checked_by", "Checked by", "AB")]
    assert dc.title_problems(titled(every), {k: v for k, _, v in every}) == []


def test_lines_must_show_on_the_rendered_sheet():
    gray = np.ones((100, 100))
    gray[50, 10:90] = 0.6
    px = lambda p: p  # noqa: E731
    assert dc.line_ink(gray, px, (12, 50), (88, 50)) == 1.0 and dc.line_ink(gray, px, (12, 70), (88, 70)) == 0.0


def test_a_curve_does_not_pull_the_frame_off_the_walls():
    a = np.radians(30)
    r = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    walls = [(*(r @ s[:2]), *(r @ s[2:])) for s in map(np.array, ROOM)]
    way = np.radians(30.4)
    facets = [(0, 0, 900 * np.cos(way), 900 * np.sin(way))] * 4
    assert dim.main_angle(walls + facets) == pytest.approx(30, abs=0.001)


def test_slivers_are_not_dimensioned():
    breaks = [(0, 0), (7000, 0), (9400, 0), (13148, 900), (13153, 3000)]
    assert [x for x, _ in dim.without_slivers(breaks, [7000, 9400])] == [0, 7000, 9400, 13153]
    assert [x for x, _ in dim.without_slivers([(0, 0), (4, 0), (2000, 0), (3000, 0)], [2000, 3000])] == [0, 2000, 3000]
    assert [x for x, _ in dim.without_slivers([(0, 0), (1990, 0), (2000, 0), (3000, 0)], [2000, 3000])] == [0, 2000, 3000]


def test_a_row_ends_with_the_building_not_with_a_cutting_box():
    wall = rect(0, 0, 10000, 200)
    poking = [{"lo": 9000, "hi": 10150, "near": 0, "bridge": True}]
    assert [x for x, _ in dim.front(wall, poking)] == [0, 10000]


def test_a_mesh_is_read_once(monkeypatch):
    """IfcOpenShell copies the whole list each time .verts is read: reading it per corner took minutes for one pipe bend."""
    geom = pytest.importorskip("ifcopenshell.geom")
    reads = []

    class Shape:
        geometry = property(lambda self: self)
        verts = property(lambda self: reads.append("verts") or (0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0))
        faces = property(lambda self: reads.append("faces") or (0, 1, 2))

    monkeypatch.setattr(geom, "create_shape", lambda *a: Shape())
    model = object.__new__(dim.Model)
    model._mesh = {}
    el = type("El", (), {"id": lambda self: 7})()
    assert model.mesh(el) == ([[0, 0, 0], [1000, 0, 0], [0, 1000, 0]], [(0, 1, 2)])
    assert sorted(reads) == ["faces", "verts"]
