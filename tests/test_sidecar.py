"""STEP sidecar on the sample files: part names, exact/faceted fallback, inch units."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("build123d")
sys.path.insert(0, str(ROOT / "sidecar"))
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
