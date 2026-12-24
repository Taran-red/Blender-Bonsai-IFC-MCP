"""Faceted tanks in real IFC models, drawn with ifcopenshell.draw and looked at with the verifier's code. Needs IfcOpenShell 0.9 like
test_pipework_ifc.py; skipped otherwise."""
import json
from xml.dom import minidom

import numpy as np
import pytest

from test_equipment import drum
from test_pipework_ifc import Plant, fine  # noqa: I001  (skips without IfcOpenShell 0.9)

pytest.importorskip("ifcopenshell.draw")

import drawings  # noqa: E402
import elements  # noqa: E402
import equipment  # noqa: E402
import equipmentcheck as ec  # noqa: E402
import ifcopenshell.api.geometry  # noqa: E402
import ifcopenshell.api.root  # noqa: E402
import ifcopenshell.api.spatial  # noqa: E402
from common import Resolver  # noqa: E402

VERSIONS = [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")]


def tank_room(version, prefix):
    p = Plant(version, prefix)
    for i, (a, b) in enumerate((((0, 0), (8000, 0)), ((8000, 0), (8000, 5000)), ((8000, 5000), (0, 5000)), ((0, 5000), (0, 0)))):
        elements.wall(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
            "name": f"W{i}", "container": "$g", "start_mm": list(a), "end_mm": list(b), "height_mm": 2800, "thickness_mm": 200})
    for name, at, height in (("Cut tank", (4000, 2500), 2000), ("Low tank", (1500, 4000), 900)):
        verts, faces = drum(48, h=height, at=at)
        kind = "IfcTank" if version != "IFC2X3" else "IfcFlowStorageDevice"
        tank = ifcopenshell.api.root.create_entity(p.ifc, ifc_class=kind, name=name)
        shape = ifcopenshell.api.geometry.add_mesh_representation(
            p.ifc, context=p.body, vertices=[(verts / 1000).tolist()], faces=[[list(f) for f in faces]], force_faceted_brep=True)
        ifcopenshell.api.geometry.assign_representation(p.ifc, product=tank, representation=shape)
        ifcopenshell.api.geometry.edit_object_placement(p.ifc, product=tank)
        ifcopenshell.api.spatial.assign_container(p.ifc, products=[tank], relating_structure=p.aliases["g"])
    return p


def looks(p, folder):
    """Every plan and section as the verifier sees it: (view, its group, lines in view mm, every part in view coordinates)."""
    info = drawings.make(p.ifc, folder, {"views": ["plans", "sections"], "scale": 50}, "t-r1", "t.ifc")
    for v in info["views"]:
        root = minidom.parse(str(folder / v["file"])).documentElement
        group = next((g for g in root.childNodes if g.nodeType == 1 and g.getAttribute("ifc:plane")), None)
        if group is None:
            continue
        plane, page = (np.array(json.loads(group.getAttribute(k))) for k in ("ifc:plane", "ifc:matrix3"))
        turn, at = plane[:3, :3], plane[:3, 3] * 1000
        lines = np.array([seg for g in group.childNodes if g.nodeType == 1 and g.getAttribute("class") == "projection"
                          for q in g.getElementsByTagName("path") for seg in equipment.pieces(q.getAttribute("d"))]).reshape(-1, 2, 2)
        lines = np.stack([(lines[..., 0] - page[0][2]) * info["scale"], (page[1][2] - lines[..., 1]) * info["scale"]], -1)
        parts = {e.Name: ((np.asarray(fine(e)[0]) - at) @ turn, np.asarray(fine(e)[1])) for e in p.ifc.by_type("IfcElement")
                 if e.Representation and not e.is_a("IfcOpeningElement")}
        yield v, group, lines, parts


@pytest.mark.parametrize("version,prefix", VERSIONS)
def test_tanks_are_clean_outlines_and_walls_stay_filled(tmp_path, version, prefix):
    p = tank_room(version, prefix)
    cut, looked = 0, 0
    for view, group, lines, parts in looks(p, tmp_path):
        order = [g.getAttribute("class") for g in group.childNodes if g.nodeType == 1]
        for g in group.getElementsByTagName("g"):
            guid = g.getAttribute("ifc:guid")
            if guid and p.ifc.by_guid(guid).Name == "Cut tank":
                cut += 1
                assert "blender-mcp-equipment" in g.getAttribute("class") and order.index(g.getAttribute("class")) > order.index("projection")
            elif guid:
                assert "blender-mcp-equipment" not in g.getAttribute("class")
        for name in ("Cut tank", "Low tank"):
            wrong = ec.line_problems(name, parts, lines, 50)
            assert wrong == [], (view["name"], wrong)
            looked += parts[name][0][:, 2].max() <= 0
    assert cut >= 2 and looked >= 1


def test_the_engine_alone_draws_every_strip(tmp_path, monkeypatch):
    monkeypatch.setattr(equipment, "drop_strips", lambda *a, **k: 0)
    p = tank_room("IFC4", "MILLI")
    assert any("only curves" in w for _, _, lines, parts in looks(p, tmp_path) for w in ec.line_problems("Low tank", parts, lines, 50))
