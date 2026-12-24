"""Build the plant room's sample STEP files in samples/ (run with the .venv Python). Made up for the examples: no real product.

pump-dn100.step   an end suction pump on a base plate, origin on the floor under its discharge: suction DN100 PN16 facing -x at
                  (-300, 0, 400), discharge DN100 PN16 facing +z at (0, 0, 720)
tank-dn100.step   an upright tank D1200, origin on the floor in its middle: outlet DN100 PN16 facing +x at (700, 0, 400), inlet
                  DN50 PN16 facing +z at (0, 0, 2150)
"""
from pathlib import Path

from build123d import Align, Axis, Box, BuildPart, Compound, Cylinder, Location, Locations, Mode, Plane, PolarLocations, chamfer, export_step

OUT = Path(__file__).resolve().parent
UP = (Align.CENTER, Align.CENTER, Align.MIN)
PN16 = {"DN50": (165, 18, 125, 4, 18, 60.3, 54.5), "DN100": (220, 20, 180, 8, 18, 114.3, 107.1)}


def nozzle(size, face, back):
    """In the current part: a flanged stub whose face is the plane `face` (its normal points out), reaching `back` mm inwards."""
    od, thick, circle, bolts, hole, pipe, bore = PN16[size]
    with Locations(face.offset(-back).location):
        Cylinder(pipe / 2, back, align=UP)
    with Locations(face.offset(-thick).location):
        Cylinder(od / 2, thick, align=UP)
        with PolarLocations(circle / 2, bolts, start_angle=180 / bolts):
            Cylinder(hole / 2, thick, align=UP, mode=Mode.SUBTRACT)
    with Locations(face.offset(-back).location):
        Cylinder(bore / 2, back, align=UP, mode=Mode.SUBTRACT)


ALONG = Plane((0, 0, 400), x_dir=(0, 1, 0), z_dir=(1, 0, 0))  # the pump's shaft

with BuildPart() as base:
    with Locations((300, 0, 0)):
        Box(1100, 450, 100, align=UP)
with BuildPart() as casing:
    with Locations((0, 0, 100)):
        Box(160, 220, 200, align=UP)
    with Locations(ALONG.offset(-110).location):
        Cylinder(180, 220, align=UP)
    nozzle("DN100", Plane((-300, 0, 400), x_dir=(0, 1, 0), z_dir=(-1, 0, 0)), 220)
    nozzle("DN100", Plane((0, 0, 720), x_dir=(1, 0, 0), z_dir=(0, 0, 1)), 200)
with BuildPart() as motor:
    with Locations(ALONG.offset(110).location):
        Cylinder(60, 140, align=UP)
    with Locations(ALONG.offset(250).location):
        Cylinder(140, 500, align=UP)
    with Locations((500, 0, 100)):
        Box(360, 260, 200, align=UP)
with BuildPart() as tank:
    Cylinder(600, 2000, align=UP)
    chamfer(tank.edges().group_by(Axis.Z)[-1], length=80)  # comes in as 10,000 triangles (the converter can't write its cone); a fillet would be 18,000
    nozzle("DN100", Plane((700, 0, 400), x_dir=(0, 1, 0), z_dir=(1, 0, 0)), 200)
    nozzle("DN50", Plane((0, 0, 2150), x_dir=(1, 0, 0), z_dir=(0, 0, 1)), 200)

for name, parts, path in (("Pump", (("Base", base), ("Casing", casing), ("Motor", motor)), "pump-dn100.step"),
                          ("Tank", (("Tank", tank),), "tank-dn100.step")):
    made = []
    for label, p in parts:
        solid = p.part.solids()
        assert len(solid) == 1, (label, len(solid))
        solid[0].label = label
        made.append(solid[0])
        bb = solid[0].bounding_box()
        print(f"{name} {label:7s} vol {solid[0].volume:13.1f}  min {bb.min.X:.0f},{bb.min.Y:.0f},{bb.min.Z:.0f}  max {bb.max.X:.0f},{bb.max.Y:.0f},{bb.max.Z:.0f}")
    export_step(Compound(label=name, children=made) if len(made) > 1 else made[0], str(OUT / path))
