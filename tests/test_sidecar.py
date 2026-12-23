"""STEP sidecar on the sample files: part names, exact/faceted fallback, inch units."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("build123d")
sys.path.insert(0, str(ROOT / "sidecar"))
import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402
import step_to_ifc  # noqa: E402


def run(tmp_path, name):
    prefix = tmp_path / Path(name).stem
    assert step_to_ifc.main(ROOT / "samples" / name, prefix) == 0
    return json.loads(prefix.with_name(prefix.name + ".facts.json").read_text(encoding="utf-8"))


def test_assembly_keeps_part_names_and_falls_back_to_faceted(tmp_path):
    facts = run(tmp_path, "skid-assembly.step")
    solids = facts["solids"]
    assert [s["label"] for s in solids] == ["Frame", "Foot-1", "Foot-2", "Foot-3", "Foot-4", "Tank", "Nozzle", "Motor"]
    tank = solids[5]
    assert "TORUS" in tank["face_types"] and tank["exact_item_id"] is None  # 0.8 can't write the fillet's torus
    assert all(s["faceted_item_id"] and s["triangles"] > 0 for s in solids)
    assert all(s["exact_item_id"] for i, s in enumerate(solids) if i != 5)
    assert solids[0]["bbox_mm"] == pytest.approx([1600, 900, 120])


def test_inch_step_is_read_in_mm(tmp_path):
    flange = run(tmp_path, "flange-inch.step")["solids"][0]
    assert sorted(flange["bbox_mm"]) == pytest.approx(sorted([229, 229, 60]), abs=0.01)


def test_check_step_lists_parts_in_mm(tmp_path):
    import check_step
    report = tmp_path / "r.json"
    assert check_step.main(ROOT / "samples" / "flange-inch.step", report) == 0
    part = json.loads(report.read_text(encoding="utf-8"))["parts"][0]
    assert part["label"] == "Flange-4in"
    assert sorted(part["bbox_mm"]) == pytest.approx(sorted([229, 229, 60]), abs=0.01)  # inch file, read as mm


def boxes_of(prefix):
    """[(label, corners of the exact geometry, corners of the triangulated one)] in mm."""
    f = ifcopenshell.open(str(prefix) + ".geom.ifc")
    s = ifcopenshell.geom.settings()
    s.set("mesher-angular-deflection", 0.1)
    out = []
    for solid in json.loads(Path(str(prefix) + ".facts.json").read_text(encoding="utf-8"))["solids"]:
        if solid["exact_item_id"]:
            both = []
            exact = f.by_id(solid["exact_item_id"])
            for item in (exact.Representations[0] if exact.is_a("IfcProductDefinitionShape") else exact, f.by_id(solid["faceted_item_id"])):
                v = np.array(ifcopenshell.geom.create_shape(s, item).verts).reshape(-1, 3)
                both.append(np.array([v.min(0), v.max(0)]) * (1000 if np.abs(v).max() < 100 else 1))
            out.append((solid["label"], *both))
    return out


@pytest.mark.parametrize("name", ["pump-dn100.step", "skid-assembly.step", "flange-inch.step"])
def test_exact_parts_stand_where_the_assembly_puts_them(tmp_path, name):
    """A part saved with its own offset in the assembly (a pump's base plate) used to lose it in its exact geometry."""
    prefix = tmp_path / "x"
    assert step_to_ifc.main(ROOT / "samples" / name, prefix) == 0
    found = boxes_of(prefix)
    assert found
    for label, exact, mesh in found:
        assert np.abs(exact - mesh).max() < 1, (label, exact.round(1).tolist(), mesh.round(1).tolist())
