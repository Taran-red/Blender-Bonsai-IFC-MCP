"""Writes small-office-framed.ifc: the small office with windows and a door as other programs draw them. Both windows share one
shape (a frame, a bar in the middle, two panes); the door has a frame, a leaf and a round handle.

    .venv\\Scripts\\python.exe samples\\make_framed_ifc.py
"""
from pathlib import Path

import ifcopenshell
import ifcopenshell.util.element as ue

HERE = Path(__file__).parent
ifc = ifcopenshell.open(HERE / "small-office.ifc")  # metres
context = ifc.by_type("IfcWindow")[0].Representation.Representations[0].ContextOfItems


def point(*c):
    return ifc.createIfcCartesianPoint([float(x) for x in c])


def way(*c):
    return ifc.createIfcDirection([float(x) for x in c])


def line(a, b):
    (x0, z0), (x1, z1) = a, b
    return ifc.createIfcPolyline([point(*p) for p in ((x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0))])


def upright(area, y, deep):
    """A profile drawn on the wall's face, going from y - deep to y across it."""
    return ifc.createIfcExtrudedAreaSolid(area, ifc.createIfcAxis2Placement3D(point(0, y, 0), way(0, -1, 0), way(1, 0, 0)), way(0, 0, 1), float(deep))


def ring(w, h, t, y, deep):
    return upright(ifc.createIfcArbitraryProfileDefWithVoids("AREA", None, line((0, 0), (w, h)), [line((t, t), (w - t, h - t))]), y, deep)


def plate(a, b, y, deep):
    return upright(ifc.createIfcArbitraryClosedProfileDef("AREA", None, line(a, b)), y, deep)


def colour(items, name, r, g, b, clear=0.0):
    shading = ifc.createIfcSurfaceStyleRendering(ifc.createIfcColourRgb(None, r, g, b), clear, None, None, None, None, None, None, "NOTDEFINED")
    style = ifc.createIfcSurfaceStyle(name, "BOTH", [shading])
    for i in items:
        ifc.createIfcStyledItem(i, [ifc.createIfcPresentationStyleAssignment([style])], None)


def give(product, rep):
    old = product.Representation
    product.Representation = ifc.createIfcProductDefinitionShape(None, None, [rep])
    ue.remove_deep2(ifc, old)


def rep(items):
    return ifc.createIfcShapeRepresentation(context, "Body", "SweptSolid", items)


w, h, t = 1.5, 1.2, 0.06
frame = [ring(w, h, t, 0.07, 0.07), plate((w / 2 - t / 2, t), (w / 2 + t / 2, h - t), 0.07, 0.07)]
glass = [plate((t, t), (w / 2 - t / 2, h - t), 0.04, 0.01), plate((w / 2 + t / 2, t), (w - t, h - t), 0.04, 0.01)]
colour(frame, "Frame", 0.9, 0.9, 0.88)
colour(glass, "Glass", 0.55, 0.75, 0.9, 0.6)
source = ifc.createIfcRepresentationMap(ifc.createIfcAxis2Placement3D(point(0, 0, 0), None, None), rep([*frame, *glass]))
for window in ifc.by_type("IfcWindow"):
    use = ifc.createIfcMappedItem(source, ifc.createIfcCartesianTransformationOperator3D(None, None, point(0, 0, 0), 1.0, None))
    give(window, ifc.createIfcShapeRepresentation(context, "Body", "MappedRepresentation", [use]))

w, h, t = 1.0, 2.1, 0.05
door = [ring(w, h, t, 0.07, 0.07), plate((t, t), (w - t, h - t), 0.055, 0.04)]
at = ifc.createIfcAxis2Placement3D(point(w - 0.12, 0.055, 1.05), way(0, 1, 0), way(1, 0, 0))
knob = ifc.createIfcExtrudedAreaSolid(ifc.createIfcCircleProfileDef("AREA", None, ifc.createIfcAxis2Placement2D(point(0, 0), None), 0.025), at, way(0, 0, 1), 0.05)
colour(door, "Door", 0.6, 0.42, 0.25)
colour([knob], "Handle", 0.7, 0.7, 0.7)
give(ifc.by_type("IfcDoor")[0], rep([*door, knob]))
ifc.write(str(HERE / "small-office-framed.ifc"))
