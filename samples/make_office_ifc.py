"""Build samples/small-office.ifc, a stand-in for an IFC exported by another BIM tool.

Run inside Blender (IfcOpenShell 0.9 ships with Bonsai):
  blender -b --python-exit-code 1 --python samples/make_office_ifc.py -- samples/small-office.ifc

It is deliberately unlike the files blender-mcp writes itself, the way Revit/ArchiCAD exports are:
IFC2X3 (not IFC4), METRE units (not mm), two storeys with elements placed relative to their storey, walls with
openings filled by doors and windows, spaces, columns, materials and Pset_WallCommon.
Footprint 10 m x 7 m, storey height 3.2 m, walls 0.3 m thick (outer faces at x=0..10, y=0..7).
"""
import sys

import numpy as np
import ifcopenshell
import ifcopenshell.api as api
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import ifcopenshell.util.placement

out = sys.argv[sys.argv.index("--") + 1]
f = api.project.create_file(version="IFC2X3")
project = api.root.create_entity(f, ifc_class="IfcProject", name="Small Office")
api.unit.assign_unit(f, units=[api.unit.add_si_unit(f, unit_type="LENGTHUNIT"),
                               api.unit.add_si_unit(f, unit_type="AREAUNIT"),
                               api.unit.add_si_unit(f, unit_type="VOLUMEUNIT")])
model = api.context.add_context(f, context_type="Model")
body = api.context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
site = api.root.create_entity(f, ifc_class="IfcSite", name="Default Site")
building = api.root.create_entity(f, ifc_class="IfcBuilding", name="Office Block A")
api.aggregate.assign_object(f, relating_object=project, products=[site])
api.aggregate.assign_object(f, relating_object=site, products=[building])
H, T = 3.2, 0.3


def mat(x, y, z, rot=0.0):
    a = np.radians(rot)
    m = np.eye(4)
    m[:2, :2] = [[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]
    m[:3, 3] = [x, y, z]
    return m


def product(cls, name, storey, matrix, rep):
    el = api.root.create_entity(f, ifc_class=cls, name=name)
    api.spatial.assign_container(f, relating_structure=storey, products=[el])
    api.geometry.edit_object_placement(f, product=el, matrix=matrix, is_si=True)
    api.geometry.assign_representation(f, product=el, representation=rep)
    return el


concrete = api.material.add_material(f, name="Concrete C30/37")
brick = api.material.add_material(f, name="Brick, Common")
storeys = []
for level, z in (("Level 1", 0.0), ("Level 2", H)):
    st = api.root.create_entity(f, ifc_class="IfcBuildingStorey", name=level)
    api.aggregate.assign_object(f, relating_object=building, products=[st])
    api.geometry.edit_object_placement(f, product=st, matrix=mat(0, 0, z), is_si=True)
    st.Elevation = z
    storeys.append(st)
    tag = level[-1]
    walls = {}
    # exterior walls: local +X along the wall, thickness towards local +Y (inside)
    for name, x, y, rot, length in (("South", 0, 0, 0, 10), ("East", 10, 0, 90, 7), ("North", 10, 7, 180, 10), ("West", 0, 7, 270, 7)):
        rep = api.geometry.add_wall_representation(f, context=body, length=length, height=H, thickness=T)
        w = product("IfcWallStandardCase", f"Basic Wall:Exterior 300:{name} L{tag}", st, mat(x, y, z, rot), rep)
        api.material.assign_material(f, products=[w], material=brick)
        pset = api.pset.add_pset(f, product=w, name="Pset_WallCommon")
        api.pset.edit_pset(f, pset=pset, properties={"IsExternal": True, "LoadBearing": True, "FireRating": "REI 90"})
        walls[name] = w
    slab_rep = api.geometry.add_slab_representation(f, context=body, depth=0.2, polyline=[(0, 0), (10, 0), (10, 7), (0, 7)])
    slab = product("IfcSlab", f"Floor:Concrete 200 L{tag}", st, mat(0, 0, z - 0.2), slab_rep)
    slab.PredefinedType = "FLOOR"
    api.material.assign_material(f, products=[slab], material=concrete)
    for i, (cx, cy) in enumerate(((4.0, 3.5), (7.0, 3.5))):
        col_rep = api.geometry.add_wall_representation(f, context=body, length=0.3, height=H, thickness=0.3)
        col = product("IfcColumn", f"Concrete Column 300x300:C{tag}{i + 1}", st, mat(cx - 0.15, cy - 0.15, z), col_rep)
        api.material.assign_material(f, products=[col], material=concrete)

    if level == "Level 1":
        # interior partition at x=5.5 splitting two offices, and two spaces
        rep = api.geometry.add_wall_representation(f, context=body, length=6.4, height=H, thickness=0.1)
        api.material.assign_material(f, products=[product("IfcWallStandardCase", "Basic Wall:Partition 100:L1", st, mat(5.5, 0.3, z, 90), rep)], material=brick)
        for sname, x0, x1 in (("101 Office", 0.3, 5.4), ("102 Office", 5.6, 9.7)):
            srep = api.geometry.add_slab_representation(f, context=body, depth=H, polyline=[(0, 0), (x1 - x0, 0), (x1 - x0, 6.4), (0, 6.4)])
            sp = api.root.create_entity(f, ifc_class="IfcSpace", name=sname.split()[0])
            api.aggregate.assign_object(f, relating_object=st, products=[sp])
            api.geometry.edit_object_placement(f, product=sp, matrix=mat(x0, 0.3, z), is_si=True)
            api.geometry.assign_representation(f, product=sp, representation=srep)
            sp.LongName = sname.split(" ", 1)[1]
        # entrance door in the south wall, two windows in the north wall
        openings = [("IfcDoor", "Single-Flush:Door D1", walls["South"], 2.0, 0.0, 1.0, 2.1),
                    ("IfcWindow", "Fixed:Window W1", walls["North"], 2.0, 0.9, 1.5, 1.2),
                    ("IfcWindow", "Fixed:Window W2", walls["North"], 6.5, 0.9, 1.5, 1.2)]
        for cls, name, wall, along, sill, width, height in openings:
            wm = np.array(ifcopenshell.util.placement.get_local_placement(wall.ObjectPlacement))
            local = mat(along, -0.05, sill)
            o_rep = api.geometry.add_wall_representation(f, context=body, length=width, height=height, thickness=T + 0.1)
            opening = api.root.create_entity(f, ifc_class="IfcOpeningElement", name=f"Opening {name}")
            api.geometry.edit_object_placement(f, product=opening, matrix=wm @ local, is_si=True)
            api.geometry.assign_representation(f, product=opening, representation=o_rep)
            api.feature.add_feature(f, feature=opening, element=wall)
            fill_rep = api.geometry.add_wall_representation(f, context=body, length=width, height=height, thickness=0.06)
            fill = product(cls, name, st, wm @ mat(along, 0.12, sill), fill_rep)
            fill.OverallWidth, fill.OverallHeight = width, height
            api.feature.add_filling(f, opening=opening, element=fill)

f.write(out)
print("WROTE", out, f.schema, "entities", len(list(f)),
      {c: len(f.by_type(c)) for c in ("IfcWall", "IfcSlab", "IfcColumn", "IfcDoor", "IfcWindow", "IfcSpace", "IfcOpeningElement")})
