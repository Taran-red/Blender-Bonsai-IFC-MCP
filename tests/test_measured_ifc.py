"""The verifier measures each part once (blender/common.py, Measured). Needs IfcOpenShell 0.9 like test_elements_ifc.py; skipped otherwise."""
import numpy as np
import pytest

from test_elements_ifc import model  # noqa: I001  (also puts blender/ on the path, and skips without IfcOpenShell 0.9)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.geom  # noqa: E402

from common import Measured, matrix_mm  # noqa: E402


def straight_from_the_engine(el, world, openings):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", world)
    s.set("disable-opening-subtractions", not openings)
    s.set("mesher-angular-deflection", 0.05)
    s.set("mesher-linear-deflection", 0.0001)
    g = ifcopenshell.geom.create_shape(s, el).geometry
    return np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)


def corners(mesh):
    return {tuple(v) for v in (np.round(mesh[0], 3) + 0.0).tolist()}


def volume(mesh):
    a, b, c = (mesh[0][mesh[1][:, i]] for i in range(3))
    return np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6e9


@pytest.fixture(params=[("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")])
def wall(request):
    """A turned wall with a hole through it, and a plain one."""
    ifc, _ = model(*request.param)
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    made = []
    for cls, size, at, turn in (("IfcWall", (3.0, 0.2, 2.5), (1234.5, -678.0, 90.0), 30), ("IfcOpeningElement", (0.5, 0.6, 0.5), (1900.0, -400.0, 900.0), 30),
                                ("IfcWall", (2.0, 0.2, 2.5), (9000.0, 0.0, 0.0), 0)):
        el = api.run("root.create_entity", ifc, ifc_class=cls)
        rep = api.run("geometry.add_wall_representation", ifc, context=body, length=size[0], thickness=size[1], height=size[2])
        api.run("geometry.assign_representation", ifc, product=el, representation=rep)
        api.run("geometry.edit_object_placement", ifc, product=el, matrix=matrix_mm(at, turn), is_si=True)
        made.append(el)
    api.run("feature.add_feature", ifc, feature=made[1], element=made[0])
    yield made[0], made[2]  # the model must outlive its parts
    del ifc


def test_a_part_is_measured_as_the_engine_places_it(wall):
    measured = Measured(0.05, 0.0001)
    for el in wall:
        for world in (True, False):
            for openings in (True, False):
                got, want = measured(el, world, openings), straight_from_the_engine(el, world, openings)
                assert corners(got) == corners(want) and volume(got) == pytest.approx(volume(want))  # the engine's order varies
    hollow, whole = measured(wall[0]), measured(wall[0], openings=False)
    assert len(hollow[0]) > len(whole[0])  # the hole is there when asked for


def test_a_part_is_measured_once(wall, monkeypatch):
    real, asked = ifcopenshell.geom.create_shape, []
    monkeypatch.setattr(ifcopenshell.geom, "create_shape", lambda s, el, *a: asked.append(el.id()) or real(s, el, *a))
    measured = Measured(0.05, 0.0001)
    for el in wall * 2:
        for world in (True, False):
            for openings in (True, False):
                measured(el, world, openings)
    assert len(asked) == 3  # the plain wall once, the one with a hole with and without it


def test_what_was_measured_cannot_be_changed_by_mistake(wall):
    v, f = Measured(0.05, 0.0001)(wall[0])
    for a in (v, f):
        with pytest.raises(ValueError):
            a[0] = 0
