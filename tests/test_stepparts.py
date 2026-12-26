"""Which parts can leave as their own STEP solid (blender/stepparts.py), and the verifier's look at the file (blender/stepexportcheck.py)."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender"))
ifcopenshell = pytest.importorskip("ifcopenshell")
import ifcopenshell.api.geometry  # noqa: E402
import ifcopenshell.guid  # noqa: E402
import ifcopenshell.api.pset  # noqa: E402
import ifcopenshell.api.root  # noqa: E402
import ifcopenshell.api.unit  # noqa: E402
import stepexportcheck as sc  # noqa: E402
import stepparts as sp  # noqa: E402

SHA = "ab" * 32
FACTS = {"pump": {"source_sha256": SHA, "solids": [{"volume_mm3": 1e9, "bbox_mm": [1000, 1000, 1000], "min_mm": [0, 0, 0], "face_types": {"PLANE": 6}, "faces": 6}]}}


def box(size=(1000, 1000, 1000), at=(0, 0, 0)):
    x, y, z = size
    v = np.array([[i, j, k] for i in (0, x) for j in (0, y) for k in (0, z)], float) + at
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v, np.array(f)


def part(prefix, sha=SHA, matrix=None, solid=0):
    f = ifcopenshell.file(schema="IFC4")
    ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="p")
    ifcopenshell.api.unit.assign_unit(f, units=[ifcopenshell.api.unit.add_si_unit(f, unit_type="LENGTHUNIT", prefix=prefix)])
    el = ifcopenshell.api.root.create_entity(f, ifc_class="IfcPump", name="P")
    m = np.eye(4)
    m[:3, 3] = 1, 2, 3
    ifcopenshell.api.geometry.edit_object_placement(f, product=el, matrix=m if matrix is None else matrix, is_si=True)
    if sha:
        ps = ifcopenshell.api.pset.add_pset(f, product=el, name="BlenderMCP_Source")
        ifcopenshell.api.pset.edit_pset(f, pset=ps, properties={"SourceSha256": sha, "Solid": solid, "Geometry": "faceted"})
    return f, el


@pytest.mark.parametrize("prefix", ["MILLI", None])
def test_a_part_still_like_its_source_goes_out_exact(prefix):
    f, el = part(prefix)
    got = sp.exact(f, [el], FACTS, lambda e: box())
    assert [(g["guid"], g["dependency"], g["solid"]) for g in got] == [(el.GlobalId, "pump", 0)]
    assert np.array(got[0]["matrix_mm"])[:3, 3] == pytest.approx([1000, 2000, 3000])


def test_a_changed_or_unknown_part_goes_out_as_the_model_has_it():
    f, el = part("MILLI")
    for mesh in (box((1000, 1000, 1010)), box(at=(0, 5, 0)), (box()[0][:0], box()[1][:0])):  # another size, moved in its own axes, no shape
        assert sp.exact(f, [el], FACTS, lambda e, mesh=mesh: mesh) == []
    assert sp.exact(f, [el], {}, lambda e: box()) == []  # its STEP file isn't one of the job's
    for f, el in (part("MILLI", sha=None), part("MILLI", sha="cd" * 32), part("MILLI", solid=7), part("MILLI", solid=-1)):
        assert sp.exact(f, [el], FACTS, lambda e: box()) == []


def test_a_part_with_a_hole_cut_in_it_goes_out_as_the_model_has_it():
    f, el = part("MILLI")
    hole = ifcopenshell.api.root.create_entity(f, ifc_class="IfcOpeningElement", name="h")
    f.createIfcRelVoidsElement(ifcopenshell.guid.new(), None, None, None, el, hole)
    assert sp.exact(f, [el], FACTS, lambda e: box()) == []  # however small the hole


def back(**change):
    return {"label": "product-x-body 1", "volume_mm3": 1e9, "bbox_mm": [1000, 1000, 1000], "min_mm": [0, 0, 0], "centre_mm": [500, 500, 500],
            "face_types": {"PLANE": 6}, "faces": 6, **change}


def test_the_file_is_compared_with_the_model():
    v, t = box()
    source = FACTS["pump"]["solids"][0]
    assert sc.compare([back()], v, t)["problems"] == [] and sc.compare([back()], v, t, source)["problems"] == []
    said = lambda want=None, **c: " ".join(sc.compare([back(**c)], v, t, want)["problems"])  # noqa: E731
    assert "2 mm out of place" in said(min_mm=[0, 2, 0], centre_mm=[500, 502, 500])
    assert "middle" not in said(min_mm=[0, 20, 0], centre_mm=[500, 520, 500])  # moved, not turned: say only that
    assert "size" in said(bbox_mm=[1000, 1000, 1003])
    assert "volume" in said(volume_mm3=1.02e9)
    assert "middle" in said(centre_mm=[500, 500, 520])  # turned round in the same box
    assert "not its source's exact shape" in said(source, face_types={"PLANE": 12}, faces=12)
    assert "not its source's exact shape" in said(source, volume_mm3=1.0001e9)
    assert said(face_types={"PLANE": 12}, faces=12) == ""


def test_a_body_in_two_pieces():
    (a, t), (b, _) = box(), box(at=(3000, 0, 0))
    both = [back(), back(min_mm=[3000, 0, 0], centre_mm=[3500, 500, 500])]
    assert sc.compare(both, np.vstack([a, b]), np.vstack([t, t + 8]))["problems"] == []
    assert sc.compare(both[:1], np.vstack([a, b]), np.vstack([t, t + 8]))["problems"]
