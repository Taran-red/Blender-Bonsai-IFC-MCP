"""STEP sidecar on the sample files: part names, exact/faceted fallback, inch units."""
import json
import re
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


def turned(deg, at):
    import math
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [[c, -s, 0, at[0]], [s, c, 0, at[1]], [0, 0, 1, at[2]], [0, 0, 0, 1]]


def read_back(path, tmp_path):
    import check_step
    assert check_step.main(path, tmp_path / "back.json") == 0
    return {p["label"]: p for p in json.loads((tmp_path / "back.json").read_text(encoding="utf-8"))["parts"]}


@pytest.mark.parametrize("unit_m", [0.001, 1.0, 0.0254])
def test_source_parts_go_out_exact_and_in_their_place(tmp_path, unit_m):
    import place_step
    tank, pump = ROOT / "samples" / "tank-dn100.step", ROOT / "samples" / "pump-dn100.step"
    parts = [{"label": "product-a-body 1", "step": str(tank), "solid": 0, "matrix_mm": turned(90, (5000, 2000, 150))},
             {"label": "product-b-body 1", "step": str(pump), "solid": 1, "matrix_mm": turned(0, (0, 0, 0))},
             {"label": "product-c-body 1", "step": str(pump), "solid": 1, "matrix_mm": turned(180, (-3000, 0, 0))}]  # the same solid twice
    out = tmp_path / "out.step"
    place_step.place(out, unit_m, parts)
    got = read_back(out, tmp_path)
    assert set(got) == {p["label"] for p in parts}
    a, b, c = (got[p["label"]] for p in parts)
    step_to_ifc.main(tank, tmp_path / "t")
    want = json.loads((tmp_path / "t.facts.json").read_text(encoding="utf-8"))["solids"][0]
    assert a["faces"] == want["faces"] and a["face_types"] == want["face_types"] and a["volume_mm3"] == pytest.approx(want["volume_mm3"], rel=1e-9)
    # its outlet reaches 700 mm along +x in its own axes: turned a quarter, along +y
    assert a["min_mm"][1] + a["bbox_mm"][1] == pytest.approx(2700, abs=0.01) and a["min_mm"][0] == pytest.approx(4400, abs=0.01)
    assert a["min_mm"][2] == pytest.approx(150, abs=0.01)
    assert c["centre_mm"][0] == pytest.approx(-3000 - b["centre_mm"][0], abs=0.01) and c["volume_mm3"] == pytest.approx(b["volume_mm3"], rel=1e-9)
    unit = {0.001: r"SI_UNIT\(\.MILLI\.,\.METRE\.\)", 1.0: r"SI_UNIT\(\$,\.METRE\.\)", 0.0254: r"CONVERSION_BASED_UNIT\('INCH'"}[unit_m]
    assert re.search(unit, out.read_text(encoding="utf-8"))
    assert out.stat().st_size < 3 * (tank.stat().st_size + pump.stat().st_size)


def test_source_parts_join_what_is_already_in_the_file(tmp_path):
    import place_step
    from build123d import Box, Unit, export_step
    out = tmp_path / "out.step"
    wall = Box(4, 0.2, 3)  # metres
    wall.label = "product-wall-body 1"
    export_step(wall, str(out), unit=Unit.M)
    place_step.place(out, 1.0, [{"label": "product-tank-body 1", "step": str(ROOT / "samples" / "tank-dn100.step"), "solid": 0,
                                 "matrix_mm": turned(0, (3000, 0, 0))}], keep=True)
    got = read_back(out, tmp_path)
    assert set(got) == {"product-wall-body 1", "product-tank-body 1"}
    assert got["product-wall-body 1"]["bbox_mm"] == pytest.approx([4000, 200, 3000], abs=0.01)


def test_a_source_part_that_is_not_there(tmp_path):
    import place_step
    with pytest.raises(ValueError, match="1 solid"):
        place_step.place(tmp_path / "o.step", 0.001, [{"label": "x", "step": str(ROOT / "samples" / "tank-dn100.step"), "solid": 4, "matrix_mm": turned(0, (0, 0, 0))}])


def test_the_supervisor_adds_the_exact_parts(tmp_path, monkeypatch):
    import shutil

    from blender_mcp import state, supervisor
    monkeypatch.setattr(state, "RUNS", tmp_path)
    (tmp_path / "inputs").mkdir()
    shutil.copyfile(ROOT / "samples" / "tank-dn100.step", tmp_path / "inputs" / "tank.step")
    said = {"unit_m": 1.0, "written": 0, "exact": [{"guid": "1hqIFTRjfV6AWq_bMtnZwI", "dependency": "tank", "solid": 0, "matrix_mm": turned(0, (100, 0, 0))}]}
    assert supervisor.place_exact(tmp_path, said, "out.step") is None
    label, = read_back(tmp_path / "out.step", tmp_path)
    assert label.startswith("product-6bd123dd-") and label.endswith("-body 1")
    said["exact"][0]["solid"] = 3
    assert "does not exist" in supervisor.place_exact(tmp_path, said, "out.step")
