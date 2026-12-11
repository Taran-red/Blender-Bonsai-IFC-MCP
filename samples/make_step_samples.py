"""Build the sample STEP files in samples/ (run with the .venv Python).

skid-assembly.step  a pump skid in mm, 8 solids at their assembly positions (base frame, 4 feet, tank, nozzle, motor)
flange-inch.step    one weld-neck style flange saved in INCH units (STEP files from US vendors often are)
The sizes printed here are what the jobs check against.
"""
from pathlib import Path

from build123d import (Align, Axis, Box, BuildPart, Compound, Cylinder, GridLocations, Hole, Location, Locations,
                       Mode, PolarLocations, export_step, fillet, import_step, scale)

OUT = Path(__file__).resolve().parent
C = (Align.CENTER, Align.CENTER, Align.MIN)

# --- skid (mm), origin at the frame's bottom-left corner
with BuildPart() as frame:                      # 1600 x 900 x 120 ladder frame: outer box minus a pocket
    Box(1600, 900, 120, align=(Align.MIN, Align.MIN, Align.MIN))
    with Locations((100, 100, 20)):
        Box(1400, 700, 100, align=(Align.MIN, Align.MIN, Align.MIN), mode=Mode.SUBTRACT)
feet = []
for x, y in ((60, 60), (1540, 60), (60, 840), (1540, 840)):
    with BuildPart() as foot:                   # 120 x 120 x 15 levelling pad with a 22 mm anchor hole
        with Locations((x, y, -15)):
            Box(120, 120, 15, align=C)
        with Locations((x, y, -15)):
            Hole(11, 15)
    feet.append(foot.part)
with BuildPart() as tank:                       # vertical tank D600 x 900 on the frame, rounded top edge
    with Locations((500, 450, 120)):
        Cylinder(300, 900, align=C)
    fillet(tank.edges().group_by(Axis.Z)[-1], radius=60)
with BuildPart() as nozzle:                     # D114 nozzle out of the tank side, 250 long, centre at z=820
    with Locations(Location((800 + 125 - 10, 450, 820), (0, 90, 0))):
        Cylinder(57, 250)
    with Locations(Location((800 + 125 - 10, 450, 820), (0, 90, 0))):
        Cylinder(45, 250, mode=Mode.SUBTRACT)
with BuildPart() as motor:                      # pump motor block with 4 bolt holes
    with Locations((1250, 450, 120)):
        Box(400, 300, 350, align=C)
    with Locations((1250, 450, 120)):
        with GridLocations(320, 220, 2, 2):
            Hole(9, 40)

parts = [("Frame", frame.part), *[(f"Foot-{i+1}", f) for i, f in enumerate(feet)],
         ("Tank", tank.part), ("Nozzle", nozzle.part), ("Motor", motor.part)]
for name, p in parts:
    p.label = name
skid = Compound(label="PumpSkid", children=[p for _, p in parts])
export_step(skid, str(OUT / "skid-assembly.step"))
for i, (name, p) in enumerate(parts):
    bb = p.bounding_box()
    print(f"skid solid {i} {name:8s} vol {p.volume:12.1f}  bbox {bb.size.X:7.1f} {bb.size.Y:7.1f} {bb.size.Z:7.1f}  min {bb.min.X:.0f},{bb.min.Y:.0f},{bb.min.Z:.0f}")


def write_inch_step(part, path):
    """Write `part` (mm) as an inch STEP file, the way US vendors' files look.

    build123d 0.14 and its OpenCASCADE ignore the requested unit and always write mm, so: scale the part to inch
    numbers, write it, then swap the file's mm length unit for the standard INCH conversion-based unit.
    """
    import re
    export_step(scale(part, 1 / 25.4), str(path))
    text = path.read_text()
    mm = re.search(r"#(\d+) = \( LENGTH_UNIT\(\) NAMED_UNIT\(\*\) SI_UNIT\(\.MILLI\.,\.METRE\.\) \);", text)
    if not mm:
        raise SystemExit("no mm length unit found to replace")
    n = max(int(x) for x in re.findall(r"^#(\d+) =", text, re.M))
    inch = "\n".join([
        f"#{mm.group(1)} = ( CONVERSION_BASED_UNIT('INCH',#{n + 2}) LENGTH_UNIT() NAMED_UNIT(#{n + 3}) );",
        f"#{n + 1} = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );",
        f"#{n + 2} = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#{n + 1});",
        f"#{n + 3} = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);"])
    path.write_text(text.replace(mm.group(0), inch))


# --- flange (built in mm, saved in inches)
with BuildPart() as flange:                     # D229 x 22 disc + D140 hub 60 tall, D102 bore, 8 bolt holes D22 on PCD 190
    Cylinder(114.5, 22, align=C)
    Cylinder(70, 60, align=C)
    Hole(51)
    with PolarLocations(95, 8):
        Hole(11)
flange.part.label = "Flange-4in"
write_inch_step(flange.part, OUT / "flange-inch.step")
bb = flange.part.bounding_box()
print(f"flange vol {flange.part.volume:.1f}  bbox {bb.size.X:.1f} {bb.size.Y:.1f} {bb.size.Z:.1f}")
back = import_step(str(OUT / "flange-inch.step")).bounding_box()
print(f"flange read back {back.size.X:.1f} {back.size.Y:.1f} {back.size.Z:.1f} (OpenCASCADE converts to mm)")
