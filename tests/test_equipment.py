"""How equipment is drawn (blender/equipment.py): cut tanks and pumps as outlines, round faces without the lines between their flat strips."""
import sys
from pathlib import Path
from xml.dom import minidom

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import equipment  # noqa: E402

FRONT = np.array([[1, 0, 0, 0], [0, 0, -1, -5], [0, 1, 0, 0], [0, 0, 0, 1]], float)  # looking along +y, from y = -5 m
PAGE = [[20, 0, 0], [0, 20, 0], [0, 0, 1]]


def drum(sides, r=500.0, h=1000.0, at=(0.0, 0.0)):
    turn = np.arange(sides) * 2 * np.pi / sides
    ring = np.stack([at[0] + r * np.cos(turn), at[1] + r * np.sin(turn)], 1)
    verts = np.concatenate([np.c_[ring, np.zeros(sides)], np.c_[ring, np.full(sides, h)], [[*at, 0], [*at, h]]])
    faces = []
    for i in range(sides):
        j = (i + 1) % sides
        faces += [(i, j, sides + j), (i, sides + j, sides + i), (2 * sides, j, i), (2 * sides + 1, sides + i, sides + j)]
    return verts, faces


def fold(degrees):
    s, c = np.sin(np.radians(degrees)), np.cos(np.radians(degrees))
    return [(0, 0, 0), (0, 1000, 0), (-1000, 0, 0), (-1000, 1000, 0), (1000 * c, 0, 1000 * s), (1000 * c, 1000, 1000 * s)], [(0, 1, 2), (1, 3, 2), (0, 4, 1), (1, 4, 5)]


def view(*lines):
    doc = minidom.parseString('<svg><g><g class="projection"></g></g></svg>')
    for line in lines:
        p = doc.createElement("path")
        p.setAttribute("d", "M" + " L".join(f"{x},{y}" for x, y in line))
        doc.getElementsByTagName("g")[1].appendChild(p)
    return doc.getElementsByTagName("g")[0]


def drawn(group):
    return sorted((a, b) for p in group.getElementsByTagName("path") for a, b in equipment.pieces(p.getAttribute("d")))


def upright(x, top=20.0):
    return [(x, 0.0), (x, -top)]


@pytest.mark.parametrize("sides,gentle", [(16, 16), (48, 48), (6, 0), (8, 0)])
def test_the_strips_of_a_round_face(sides, gentle):
    ends, _, soft = equipment.edges(*drum(sides))
    assert soft.sum() == gentle and (np.abs(ends[soft][:, 0, 2] - ends[soft][:, 1, 2]) > 999).all(), "the uprights, never the rims"


def test_one_shallow_fold_is_a_real_corner():
    ends, _, soft = equipment.edges(*fold(20))
    assert len(ends) and not soft.any()


def test_lines_between_strips_go_and_outlines_stay():
    verts, faces = drum(24)
    uprights = sorted({round(x / 50, 6) for x, y, z in verts[:24] if y < 1e-6})
    rims = [[(-10.0, 0.0), (10.0, 0.0)], [(-10.0, -20.0), (10.0, -20.0)]]
    group = view(*[upright(x) for x in uprights], *rims)
    gone = equipment.drop_strips(group, [(verts, faces)], [], FRONT, PAGE, 50)
    left = drawn(group)
    assert gone == len(uprights) - 2 and len(left) == 4
    assert {round(a[0], 3) for a, b in left if abs(a[0] - b[0]) < 1e-6} == {-10.0, 10.0}


def test_only_the_strips_in_a_longer_path_go():
    verts, faces = drum(24)
    x = round(verts[17][0] / 50, 6)
    group = view([(-10.0, 0.0), (x, 0.0), (x, -20.0), (10.0, -20.0)])
    assert equipment.drop_strips(group, [(verts, faces)], [], FRONT, PAGE, 50) == 1
    assert len(drawn(group)) == 2


def test_another_parts_edge_on_the_same_line_stays():
    verts, faces = drum(24)
    x = verts[18][0]  # the middle strip's edge
    box = [(x, -900, 0), (x, -900, 1000), (x + 300, -900, 0), (x + 300, -900, 1000)], [(0, 1, 2), (1, 3, 2)]
    group = view(upright(x / 50))
    assert equipment.drop_strips(group, [(verts, faces)], [box], FRONT, PAGE, 50) == 0


def test_a_hidden_edge_on_the_same_line_doesnt_keep_it():
    verts, faces = drum(24)
    x = verts[18][0]
    for near in (100, 900):  # inside the drum, and behind it
        box = [(x, near, 100), (x, near, 900), (x + 300, near, 100), (x + 300, near, 900)], [(0, 1, 2), (1, 3, 2)]
        group = view(upright(x / 50))
        assert equipment.drop_strips(group, [(verts, faces)], [box], FRONT, PAGE, 50) == 1


def test_an_edge_in_front_of_the_views_plane_doesnt_keep_it():
    verts, faces = drum(24)
    x = verts[18][0]
    box = [(x, -6000, 0), (x, -6000, 1000), (x + 300, -6000, 0), (x + 300, -6000, 1000)], [(0, 1, 2), (1, 3, 2)]
    group = view(upright(x / 50))
    assert equipment.drop_strips(group, [(verts, faces)], [box], FRONT, PAGE, 50) == 1


def test_cut_equipment_is_an_outline_over_what_lies_behind_it():
    class Part:
        def __init__(self, *kinds):
            self.kinds = kinds

        def is_a(self, kind):
            return kind in self.kinds
    parts = {"t": Part("IfcTank", "IfcDistributionElement"), "p": Part("IfcBuildingElementProxy", "IfcBuildingElement"), "w": Part("IfcWall", "IfcBuildingElement")}

    class Ifc:
        def by_guid(self, guid):
            return parts[guid]
    doc = minidom.parseString('<svg xmlns:ifc="x"><g><g class="IfcTank" ifc:guid="t"/><g class="IfcWall" ifc:guid="w"/>'
                              '<g class="IfcBuildingElementProxy" ifc:guid="p"/><g class="projection"/></g></svg>')
    group = doc.getElementsByTagName("g")[0]
    assert equipment.outline(Ifc(), group) == 2
    assert [g.getAttribute("class") for g in group.childNodes] == ["IfcWall", "projection", "IfcTank blender-mcp-equipment", "IfcBuildingElementProxy blender-mcp-equipment"]


# --- the verifier's own look at it (blender/equipmentcheck.py)

import equipmentcheck as ec  # noqa: E402


def seen(verts, back=0.0):
    """World mm to what a viewer in front sees: right, up, and towards them from the view's plane."""
    v = np.asarray(verts, float)
    return np.stack([v[:, 0], v[:, 2], -(v[:, 1]) - 5000 + back], 1)


def slab(x0, x1, y0, y1, z0, z1):
    v = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v, f


OUTLINE = [((-500, 0), (-500, 1000)), ((500, 0), (500, 1000)), ((-500, 0), (500, 0)), ((-500, 1000), (500, 1000))]


def look(lines, extra=(), back=0.0):
    v, f = drum(48)
    parts = {"T": (seen(v, back), f), **{n: (seen(b[0], back), b[1]) for n, b in extra}}
    return ec.line_problems("T", parts, np.array(lines, float), 50)


def test_a_clean_round_tank_passes():
    assert look(OUTLINE) == []


def test_lines_between_strips_are_found():
    assert any("where its face only curves" in p for p in look([*OUTLINE, *[((x, 0), (x, 1000)) for x in range(-300, 301, 60)]]))


@pytest.mark.parametrize("lost", range(4))
def test_a_lost_outline_is_found(lost):
    assert any("has no line" in p for p in look([s for i, s in enumerate(OUTLINE) if i != lost]))


def test_what_stands_in_front_hides_the_outline():
    post = slab(300, 700, -900, -700, -100, 1100)
    lines = [((-500, 0), (-500, 1000)), ((-500, 0), (300, 0)), ((-500, 1000), (300, 1000)), ((300, -100), (300, 1100)), ((700, -100), (700, 1100))]
    assert look(lines, [("post", post)]) == []
    assert any("has no line" in p for p in look([s for i, s in enumerate(lines) if i != 3], [("post", post)]))


def test_the_material_a_view_cuts():
    v, f = drum(48)
    points = ec.material(seen(v, 5000), f, 50)
    assert len(points) > 20 and (np.abs(points[:, 0]) < 480).all() and (points[:, 1] > 20).all() and (points[:, 1] < 980).all()
    assert len(ec.material(seen(v), f, 50)) == 0, "not cut: it stands behind the plane"
