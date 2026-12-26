"""Build a large office block, to measure how big a model the engine can handle.

Run inside Blender, as the other samples:
  blender -b --python-exit-code 1 --python samples/make_large_ifc.py -- <out.ifc> <storeys> <rooms along x> <rooms along y>

5 10 4 gives about 1,000 elements, 10 20 5 about 5,000. Written like small-office.ifc, as another program would: IFC2X3, metres,
one solid per element. Rooms are 5 x 6 m on a grid with a column at every crossing, partitions between the columns, a door in each
partition along x, a window in every outside bay, a room object in every room and one slab per storey.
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
import ifcopenshell.api.owner
import ifcopenshell.api.owner.settings
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
out, STOREYS, NX, NY = args[0], *map(int, args[1:4])
DX, DY, H, OUT, IN, COL, SLAB = 5.0, 6.0, 3.2, 0.3, 0.1, 0.3, 0.2
f = api.project.create_file(version="IFC2X3")
user = api.owner.add_person_and_organisation(f, person=api.owner.add_person(f), organisation=api.owner.add_organisation(f))
application = api.owner.add_application(f)
ifcopenshell.api.owner.settings.get_user = lambda ifc: user  # IFC2X3 wants an owner on everything
ifcopenshell.api.owner.settings.get_application = lambda ifc: application
project = api.root.create_entity(f, ifc_class="IfcProject", name="Large Office")
api.unit.assign_unit(f, units=[api.unit.add_si_unit(f, unit_type=u) for u in ("LENGTHUNIT", "AREAUNIT", "VOLUMEUNIT")])
model = api.context.add_context(f, context_type="Model")
body = api.context.add_context(f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
site = api.root.create_entity(f, ifc_class="IfcSite", name="Default Site")
building = api.root.create_entity(f, ifc_class="IfcBuilding", name="Office Tower")
api.aggregate.assign_object(f, relating_object=project, products=[site])
api.aggregate.assign_object(f, relating_object=site, products=[building])
concrete, brick = (api.material.add_material(f, name=n) for n in ("Concrete C30/37", "Brick, Common"))


def mat(x, y, z, rot=0):
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[rot]
    m = np.eye(4)
    m[:2, :2] = [[c, -s], [s, c]]
    m[:3, 3] = [x, y, z]
    return m


def box(length, width, height):
    return api.geometry.add_wall_representation(f, context=body, length=length, height=height, thickness=width)


def put(cls, name, matrix, rep, members):
    el = api.root.create_entity(f, ifc_class=cls, name=name)
    api.geometry.edit_object_placement(f, product=el, matrix=matrix, is_si=True)
    api.geometry.assign_representation(f, product=el, representation=rep)
    members.append(el)
    return el


def hole(cls, name, wall, at, along, sill, width, height, thick, members):
    """A hole through a wall and what fills it."""
    o = api.root.create_entity(f, ifc_class="IfcOpeningElement", name=f"Opening {name}")
    api.geometry.edit_object_placement(f, product=o, matrix=at @ mat(along, -0.05, sill), is_si=True)
    api.geometry.assign_representation(f, product=o, representation=box(width, thick + 0.1, height))
    api.feature.add_feature(f, feature=o, element=wall)
    fill = put(cls, name, at @ mat(along, thick / 2 - 0.03, sill), box(width, 0.06, height), members)
    fill.OverallWidth, fill.OverallHeight = width, height
    api.feature.add_filling(f, opening=o, element=fill)


X, Y = NX * DX, NY * DY  # between the middles of the outside columns; the outside walls stand outside them
for n in range(STOREYS):
    z, tag, members, walls, frames = n * H, f"L{n + 1}", [], [], []
    storey = api.root.create_entity(f, ifc_class="IfcBuildingStorey", name=f"Level {n + 1}")
    api.aggregate.assign_object(f, relating_object=building, products=[storey])
    api.geometry.edit_object_placement(f, product=storey, matrix=mat(0, 0, z), is_si=True)
    storey.Elevation = z
    a, clear = COL / 2, H - SLAB
    lo, hx, hy = -a - OUT, X + a + OUT, Y + a + OUT
    for name, x, y, rot, length, bays, bay in (("South", lo, lo, 0, hx - lo, NX, DX), ("East", hx, lo, 90, hy - lo, NY, DY),
                                               ("North", hx, hy, 180, hx - lo, NX, DX), ("West", lo, hy, 270, hy - lo, NY, DY)):
        at = mat(x, y, z, rot)
        w = put("IfcWallStandardCase", f"Basic Wall:Exterior 300:{name} {tag}", at, box(length, OUT, clear), members)
        walls.append(w)
        for b in range(bays):
            door = n == 0 and name == "South" and b == NX // 2
            hole("IfcDoor" if door else "IfcWindow", f"{'Entrance' if door else 'Window'} {tag}-{name[0]}{b + 1}", w, at,
                 OUT + a + (b + 0.5) * bay - (0.5 if door else 0.75), 0.0 if door else 0.9, 1.0 if door else 1.5, 2.1 if door else 1.2, OUT, members)
    for i in range(NX + 1):
        for j in range(NY + 1):
            frames.append(put("IfcColumn", f"Column {tag}-{i + 1}{chr(65 + j)}", mat(i * DX - a, j * DY - a, z), box(COL, COL, clear), members))
    for i in range(1, NX):
        for j in range(NY):
            walls.append(put("IfcWallStandardCase", f"Partition {tag}-Y{i}{chr(65 + j)}", mat(i * DX + IN / 2, j * DY + a, z, 90), box(DY - COL, IN, clear), members))
    for j in range(1, NY):
        for i in range(NX):
            at = mat(i * DX + a, j * DY - IN / 2, z)
            walls.append(put("IfcWallStandardCase", f"Partition {tag}-X{i + 1}{chr(65 + j)}", at, box(DX - COL, IN, clear), members))
            hole("IfcDoor", f"Door {tag}-{i + 1}{chr(65 + j)}", walls[-1], at, 0.6, 0.0, 0.9, 2.1, IN, members)
    outline = [(0, 0), (hx - lo, 0), (hx - lo, hy - lo), (0, hy - lo)]
    frames.append(put("IfcSlab", f"Floor:Concrete 200 {tag}", mat(lo, lo, z - SLAB), api.geometry.add_slab_representation(f, context=body, depth=SLAB, polyline=outline), members))
    frames[-1].PredefinedType = "FLOOR"
    api.spatial.assign_container(f, relating_structure=storey, products=members)
    api.material.assign_material(f, products=walls, material=brick)
    api.material.assign_material(f, products=frames, material=concrete)
    pset = api.pset.add_pset(f, product=walls[0], name="Pset_WallCommon")
    api.pset.edit_pset(f, pset=pset, properties={"IsExternal": True, "LoadBearing": True})
    rooms = []
    for i in range(NX):
        for j in range(NY):
            x0, y0 = (-a if i == 0 else i * DX + IN / 2), (-a if j == 0 else j * DY + IN / 2)
            x1, y1 = (X + a if i == NX - 1 else (i + 1) * DX - IN / 2), (Y + a if j == NY - 1 else (j + 1) * DY - IN / 2)
            sp = put("IfcSpace", f"{n + 1}{i * NY + j + 1:02d}", mat(x0, y0, z), box(x1 - x0, y1 - y0, clear), rooms)
            sp.LongName = "Office"
    api.aggregate.assign_object(f, relating_object=storey, products=rooms)

f.write(out)
print("WROTE", out, "elements", len(f.by_type("IfcElement")) - len(f.by_type("IfcOpeningElement")),
      {c: len(f.by_type(c)) for c in ("IfcWall", "IfcColumn", "IfcSlab", "IfcDoor", "IfcWindow", "IfcSpace", "IfcOpeningElement")})
