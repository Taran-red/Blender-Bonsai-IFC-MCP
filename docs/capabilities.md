# Capabilities: what has been proven

Every job below is in [jobs/examples/](../jobs/examples) or [jobs/samples/](../jobs/samples) and can be re-run with
`python -m blender_mcp run <job>.json`. "Verified" means a fresh Blender process re-opened the saved file and every
declared check passed. Failures are listed too: they show what the checks catch.

## Building from scratch

| Job | What it proves |
|---|---|
| `demo-shell-r1` | 4 walls and a slab from parameters; sizes, a wall property and no slab/wall clash checked |
| `demo-house-r1`, `-r2` | 4 walls, 2 slabs, a door and 2 windows from 4 parameters. `-r2` adds quantities: south wall 24.0 m² gross, 21.9 m² net after the door, as worked out by hand |
| `demo-house-r3` | The house exported to STEP and read back by a separate CAD kernel: exact faces, 0.0 % volume error |
| `demo-house-r4` | 7 drawings at 1:50 (plans, elevations, sections); every cut wall 0 mm from where the model puts it; elevations 8000 × 3400 and 6000 × 3400 mm exactly |
| `demo-house-r5` | TrueNorth 30°: elevations named North-east, South-east, South-west and North-west, north arrow within 0.001° on the plan; a front door and a back door with their swings drawn at the right hinge, opening inwards, and visible on the rendered sheet |
| `demo-cottage-r1` | Two storeys, 23 elements: a stair (17 risers of 176.5 mm, 280 mm goings, 2,094 mm of headroom) through a stairwell, a 35° gable roof with gable walls, a swing door, 7 windows, quantities and 8 drawings. No clashes and nothing floating. Roof area 42.7 m² per side, measured along the slope |
| `demo-corner-house-r1` | L-shaped, two storeys: a gable roof with a wing, a stair with a quarter-turn landing (17 risers of 176.5 mm, 2,447 mm of headroom), a curved hall wall (radii 4,055.9 and 4,205.9 mm) with a swing door, and 8 drawings with 104 dimensions and a title block. No clashes and nothing floating |
| `demo-corner-house-r2` | The same house with railings up both sides of the stair, round its landing, and round the stairwell (6.92, 5.07 and 6.98 m): 1,000 mm high all along, widest gap 97 mm, every post and baluster on a step or the floor, touching nothing else. A bedroom behind an inner wall, its door placed from the nearer corner; 115 dimensions |
| `demo-flat-r1` | A flat of five rooms and a hall on A3, with no scale given: 1:50 chosen, 7 sheets of exactly 420 × 297 mm (SVG and PDF), 80 dimensions, each of the 6 rooms measured both ways between its wall faces, the 5 inner doors placed from the nearest corner, 6 swing doors |
| `demo-gallery-r1` | A gallery with a corner cut off at 45°, a rounded corner with two windows and a slanting inner wall with a door: the slanting walls dimensioned along their faces, the rounded one round its curve (884, 1006, 644, 1006 and 781 mm) with its radius, 3,000 mm |
| `demo-frame-r1` | A steel frame of 9 HEA 200 columns, 6 IPE 300 and 10 IPE 200 beams in S355, one step each inside three loops: 3 shared types, every member's place, length and cross-section measured (53.9, 53.9 and 28.5 cm²), every beam end resting on a column or a beam |
| `demo-frame-r2` | A pitched steel frame, 12 × 8 m: 6 columns, 4 eaves beams, 6 IPE 240 rafters rising 1.5 m over 4 m, and 2 round pipe braces. Slope, length (4,272 mm along the slope, 4,362 mm tip to tip), plumb and square ends and cross-section (39.2 and 13.1 cm²) measured; each rafter rests on its column and on its partner at the ridge |
| `demo-column-r2` | A typed HEA 200 steel column with an S355 material profile set, written from the `ifc-profiles` reference skill using low-level calls: 200 × 190 × 3000 mm at the placed corner, length quantity 3.0 m |
| `demo-grid-r1` | 15 of those columns (5 × 3, 6 m × 4 m bays) written once with a `grid` loop: count, first, middle and last positions, and length quantity checked |

## STEP parts and assemblies

| Job | What it proves |
|---|---|
| `demo-bracket-r1` | **Fails on purpose**: a STEP bracket placed inside a wall. Clash found (140 mm protrusion), `clashes.bcf` written with the camera on the clash |
| `demo-bracket-r2` | The bracket moved to the wall face: exact geometry (7 planes + 10 cylinders, same as the CAD kernel), volume error 0.18 %, wall kept |
| `skid-assembly-r1` | An 8-part pump skid inserted as one assembly, every part matched to its STEP solid |
| `skid-ifc4-r1` | The skid as its own IFC4 model: frame, nozzle and motor exact; the tank (filleted, torus face) faceted |
| `demo-plant-room-r1` | A tank and two pumps (made-up samples from `samples/make_plant_samples.py`) joined by 5 pipe runs: 15.2 m of pipe in 14 pieces, 7 bends, 2 tees, 6 PN16 flanges, 26 joints. Every flange 0 mm off its nozzle with the bolt holes in line, 800 mm free on three sides of both pumps, `pipes.csv` equal to the measured pieces, 8 drawings at 1:50 |
| `demo-plant-room-r2` | The same plant room with a DN150 suction line on the DN100 nozzles of the tank and the pumps: 3 eccentric reducers with a level top, each measured for both sizes, its length and its level side; 29 joints, every flange 0 mm off its nozzle, `pipes.csv` equal to the measured pieces |
| `demo-plant-room-r3` | The same plant room with 7 valves: a ball valve on the tank's fill line, a gate valve before each pump, a check valve and a gate valve after each. Each measured for its length (EN 558), place on the pipe, handle direction and both flanges; 57 joints, 800 mm still free beside the pumps, every valve in `pipes.csv` by name |
| `demo-plant-room-r4` | The same again without hand-placed openings: P-100 and P-103 cut their own round holes through the west and east walls, 25 mm clear all round, each measured for its size and centre |
| `demo-plant-room-r5` | The same again with pump A's suction line laid at 45°: a diagonal move, two 45° bends and the gate valve on the slant, each bend's angle, radius and corner measured |
| `demo-plant-room-r6` | The same again with the pipes held up by posts on the floor, each support measured to touch its pipe and what holds it, and the distances between them compared with what the job asks |
| `demo-plant-room-r7` | The same again with two columns where the discharge lines ran. The first run failed and suggested a way round for both lines; with those moves pasted in, every check passes |
| The five lines of `demo-plant-room-r7`, as isometrics | A sheet each on A3: 70 pieces, every length, height, end, support, part number and quantity equal to the measured solids; one line drawn from the next corner because its valve would hide behind its pipe |
| `skid-export-r1` | The skid exported back to STEP from an IFC2X3 metre model, which can only hold it as triangles: all 8 parts leave as their exact source solids, each measured for volume, size and place; 0.17 MB, where the triangles took 31.8 MB |

## Working on another tool's model

`samples/small-office.ifc` is IFC2X3 in metres, 2 storeys, storey-relative placements, doors and windows in
openings, spaces, materials, and 5 schema errors already in the file.

| Job | What it proves |
|---|---|
| `office-audit-r1` | Open, tag elements, check. The base file's own 5 errors are reported, not blamed on the edit; all original elements kept |
| `office-window-r1` | A window cut into the office's metre-unit wall, door/window fill recorded correctly for IFC2X3 |
| `office-skid-r2`, `-r3` | The skid and an inch-unit flange inserted into the office: mm and inch converted to metres, volumes within 0.05 %, flange 229 × 229 × 60 mm. `-r3` places the skid by parameters and turns the flange −90° about Y onto the nozzle: its corner lands on the nozzle end, with no clash |
| `office-qto-r1` | 19 elements, 143 quantities written to the model and to CSV |
| `office-wider-r1` | The east wall 1 m out on both storeys: room 102 from 26.2 to 32.6 m², floors and walls follow, nothing else changes |
| `office-deeper-room-r1` | Only room 102's part of the north wall 1 m out, on both storeys, with its window: 4 new pieces of wall, room from 26.2 to 30.3 m², both floors with the same corner. Seven faults planted in the result were all named |
| `office-bay-roof-r1` | The same room 1 m deeper on the ground floor only, with a lean-to roof at 15 degrees over the bay: it stands against the wall above, 200 mm past the bay in front and at the sides, and is closed at both ends |
| `cottage-bay-r1` | 5 m of the south wall of `samples/cottage.ifc` (two storeys, pitched roof, made by `demo-cottage-r1`) 1 m out with its 4 windows, under a gable that runs into the roof: 35 degrees like the main roof, one layer of roof everywhere. Five faults planted in it, such as a slab 20 mm up, were all named |
| `office-new-storey-r1` | A third storey: 4 walls, the floor and 2 columns of Level 2 once more, 3,200 mm higher, with a stairwell cut in the new floor and a stair up to it |
| `office-open-plan-r1` | The partition between rooms 101 and 102 taken out: one room of 60.16 m² from 32.64 and 26.24 m² and the strip where the wall stood, called Open office. Five faults planted in it, such as a missing column, were all named |
| `office-meeting-room-r1` | Room 101 split by a wall with a door: a meeting room of 5100 x 2900 mm with a window, called Meeting room (103), and 17.34 m² left of 101. Five faults planted in it, such as the wall 20 mm off, were all named. The partition taken out by the job above, put back with this step, gave room 101 its old 32.64 m² again |
| `office-larger-window-r1` | A window moved 500 mm, made 2000 x 1500 mm with its sill at 600, and the door 1200 mm wide with its west side kept; plan, elevation and schedule show the new sizes. Five faults planted in it, such as the window 20 mm beside its hole, were all named |
| `office-framed-window-r1` | The same office with a framed window and a panelled door as other programs draw them: the 60 mm frame and bar, the round handle and its height stay, the glass and the leaf grow, and the second window, which shares the shape, stays as it is |
| `office-room-size-r1` | Room 102 asked to be 5 m wide instead of a distance: the wall moves 900 mm and the finished room measures 5000. It also says that this room object stops 100 mm short of its wall |
| `office-ramp-r1` | A wheelchair ramp to the office's front door: 1 in 12 along the wall, up 450 mm to a 1,600 mm landing, with three railings that leave the door free. Its top is level with the floor and the whole door is in front of the landing |
| `cottage-ramp-r1` | A ramp folded back on itself to the cottage's front door: up 600 mm in two runs, railings 14.20 and 9.05 m long. Six faults planted in it, such as a run that ends 20 mm low and an arrow with the wrong slope, were all named |
| `cottage-dormers-r1` | A gable dormer, a shed dormer and a roof window in the finished cottage's roof. On a new cottage with the same three, five planted faults were all named (such as a roof half 20 mm too high, a side wall 25 mm in, a hole 60 mm off) and a harmless 0.3 mm change passed. Then a wall was moved 1 m and a storey put under that roof: both follow with dormers, holes and windows |
| `turned-house-r1` | A house turned 30°: a hip roof with two wings, a curved outer wall with a window, dimensions that follow the walls, every title block field filled. One warning, as intended: the curved wall stands out past the roof |
| `office-drawings-r1` | 8 drawings at 1:100; every cut element 0 mm off; room areas 32.64 and 26.24 m² as modelled |

## What the checks caught during development

| Mistake | Caught by |
|---|---|
| A flange turned +90° instead of −90°: same size, 60 mm off | `expect_bbox_mm.min_mm` |
| A profile written in metres into a millimetre model: 200 mm became 0.2 mm | `expect_bbox_mm`; `check_job` now refuses that form before running |
| A selector with an unquoted name (`Name=Level 1`) | The run (the selector didn't parse); the main skill now shows the quoted form |
| A measuring mesh too coarse (a 114 mm nozzle measured as 113.2) | `step_match` |
| The drawing engine labelling the south face "north" | The drawings check's camera-side test |
| STEP export writing metre values as millimetres (1000× too small) | Reading the STEP file back |
| One STEP product per triangle (13,724 products, 68 MB) | Reading the STEP file back |
| A deliberately tampered drawing set (wrong scale, a deleted wall, a wrong room area, a mislabelled façade) | All four found by the drawings check |
| IFC2X3 records that IfcOpenShell leaves empty (owner history, assembly type) | Schema validation |
| Door swings present in the drawing file but invisible (the drawing engine's style gives door lines no colour) | The drawings check now looks for the swing in the rendered pixels; it read 0 % before the fix, 100 % after |
| A back door placed over a window in the same wall | A door/window `clash` check (290 mm overlap); `check_job` now refuses it before running |
| A stair with no stairwell above it | The headroom check: too low over treads 5 to 16 of 16 |
| Roof lengths stored 1000× too small in a millimetre model | The roof check now compares the stored sizes with the mesh |
| Roof areas taken on plan instead of along the slope (35.0 instead of 42.7 m² per side) | Reading the quantities by hand; the roof check now compares them |
| A door on the ground floor drawn on the upper floor's plan too | Looking at the drawings; the drawings check now looks for doors of another storey |
| Curved walls drawn as an hourglass on plans (the drawing engine runs the inner arc backwards) | Looking at the drawings; the drawings check now compares each cut's area with the model's own cut |
| A curved wall with two windows drawn as black wedges (the engine's outline came back to a corner it had left) | The drawings check, on the first example that had two openings in one curve |
| Slanting and curved dimensions with faults planted (false numbers, missing widths and places, a line moved 40 mm along its wall, a curve drawn straight, a missing arc sign, a wrong radius, lines nobody can see) | All ten found by the drawings check, five in each of two plans |
| A second tampered drawing set (a false number, a missing window dimension, a wrong level, a wrong scale, a dimension moved off the building) | All five found by the drawings check |
| A dimension row that ended 152 mm outside the building | The drawings check: both ends must be at a real edge |
| A room dimension drawn along the face of a wall, where it can't be seen | Looking at the drawings; lines now keep 2 mm of paper off the walls beside them, and the drawings check looks for it |
| A third tampered set (a missing room dimension, a false number, a line over the title block, a sheet of the wrong size, a drawing pushed off its page) | All five found by the drawings check |
| A dimension line drawn along the edge of a stair, where the two read as one line | Looking at the drawings; lines now keep off the edges of what is drawn where there is space |
| Faults planted in the DXF files of the plant room (a valve and a pipe missing, equipment 100 mm aside, a false number, dimensions on the layer of the walls, a line hidden on the sheet, a layout at the wrong scale, a file missing) | All eight found by the DXF check, two of them only after it was improved; new colours for the layers passed, as they should |
| Railings missing from the quantities (the default rules leave their length empty) | Reading `quantities.csv`; the railings check now compares the length with the mesh |
| Tampered railings (lifted 60 mm, lowered 50 mm, balusters removed) and a plan with an inner door's width and a room size removed and a false number | All six found by the railings and drawings checks |
| A door's tag drawn over its own swing (64 % of the arc still visible) | The drawings check; tags now keep 2 mm of paper off swings and stairs where there is space |
| A tampered schedule (a false width, a false quantity, a false sill, a wrong tag, a missing tag, a tag without a visible outline) | All six found by the schedule check |
| A tampered steel frame (a column moved, one turned a quarter, one lowered, a beam lowered, one too long, a web too thick) | All six found by the columns and beams checks |
| A tampered pitched frame (a rafter 30 mm low, one 2° too steep, one with square ends, one rolled on its side, a brace 100 mm too long, braces marked as rafters) | All six found by the beams check |
| A pump's base plate 250 mm out of place: the exact form of a STEP part lost the part's own position in its assembly | Looking at the preview. The converter now keeps it, and every inserted STEP part is compared with its source, position included, also when the job doesn't ask |
| Drawings of finely curved parts that never finished (a mesh copied again for every corner) | The plant room: over 100 s before the fix, 18 s after |
| Pipe bends turning the wrong way in files that don't say what unit angles are in | The pipe tests; models now declare radians |
| A tampered plant room (a bend moved 5 mm, a pipe 12 mm too thick, a flange turned 10°, a joint missing from the model's data, a pump moved 400 mm, a false bend count) | All six found by the pipes check, and the moved pump by the clearance check too |
| The plant room's plan with faults planted (a line missing, an outline 20 mm off, a wrong size, two names swapped, a name nobody can see) | All five found by the `pipe_plans` check; names moved along their own pipes still pass |
| A plan of an empty floor that really showed the floor below it (the engine cuts such a floor at height 0) | A test of the new dashed beams; the drawings check now compares every plan's cut with its floor |
| Tampered names on a plant room's drawings (a line's name missing, two swapped, a valve's name missing, one invisible, one wrong, one for a pipe behind a wall) | All six found by the `pipe_plans` and `pipe_views` checks |
| A tampered plan (a dashed beam missing, one moved 100 mm, one invisible, one that belongs to nothing) | All four found by the `beam_plans` check |
| A tampered plan (a high window missing, one moved, one invisible, one whose gap is filled in, one that belongs to nothing) | All five found by the `high_windows` check; thicker dashes passed |
| Tampered heights of pipes (one missing on a plan and one on another view, one 10 mm wrong, one invisible, one beside nothing) | All five found by the `pipe_heights` check; a thinner white edge round the numbers passed |
| Tampered names and list of equipment (two names swapped, one gone, one invisible, a wrong place on the sheet, a line gone from `equipment.csv`, a wrong height in it) | All six found by the `equipment_names` check; a name moved a little beside its pump passes |
| Moved walls with faults planted (an inner wall 30 mm aside, the wall above left behind, a floor 200 mm short, a room at its old size, a window moved, a line gone from `changes.csv`, a wrong size in it; one side of a roof 60 mm up, a roof 300 mm back, a gable 80 mm low, an upper floor 40 mm aside) | All eleven found by the `moves` check; the same floor drawn with other points passes |
| A section that showed the outside of the house: a long ramp had pulled the cut out of the building | Looking at the drawings; sections now go through the walls, and the drawings check fails one that doesn't |
| A roof with a dormer in it: its area written on plan instead of along the slope after a wall move, and a roof window's hole lifted twice under a new storey | Doing both jobs on the finished roof: the wall move and new storey checks refused them |
| Two dimension lines 0.25 mm apart in a narrow hall, after an inner wall moved | The drawings check; the door is now dimensioned from the room behind it |
| A tank and two pumps drawn as black blocks on plans and sections | Looking at the drawings; the `equipment` check now measures it on the rendered sheet |
| Eccentric reducers without a length on the isometrics (1458 and 52 beside a 1650 mm straight) | Looking at the sheets; the check now asks for it |
| Pumps called "open end" on the isometrics, and a line that got no sheet | The first plant room: the `isometrics` check and its warning |
| A pipe through a wall with no hole, and one through two other pipes | The pipes check: a warning for the first, a failure for the second |
| Outside and room dimensions that don't seem to add up (4,500 against 4,000) | A user reading the plan. Both were right, 250 mm walls apart; plans now say what each runs between |
| The sample skid's tank and pump motor resting on nothing (50 mm from the frame's steel) | The layout check, as a warning: a flaw in the sample itself |

## Timing (Windows 11 desktop)

| Run | Time |
|---|---|
| First job after the server starts | ~15 s |
| Later jobs (Blender kept started in advance) | ~3–10 s |
| Command-line run of the drawings + quantities house | ~14 s |
| The two-storey cottage with drawings and quantities | ~14 s |
| The plant room with quantities and drawings | ~70–100 s, more with supports and valves |
| Build + checks of a column grid: 15 / 200 / 800 columns (98 / 1,208 / 4,808 features) | ~3 s / ~4 s / ~9 s, plus Blender start-up |
| An office of 920 elements: one window changed / the same with 12 drawing sheets and quantities | ~40 s / ~2 min |
| An office block of 4,360 elements: one window changed / the same with 17 drawing sheets and quantities | ~2 min / 9–10 min |

## Limits

See the README: [Where it works, and where it stops](../README.md#where-it-works-and-where-it-stops).
