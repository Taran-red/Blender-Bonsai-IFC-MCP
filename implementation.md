# Implementation list

What Blender MCP can't do yet, in the order to build it. This file drives the work: whoever picks it up (a person or an
AI agent) takes the top open item without needing to be told which.

## The loop

1. **Pick** the first open item under *Next*. Take up to three together when they are small and touch the same code.
2. **Show the gap**: a test or a job that fails today because of it. If nothing fails, the item is already done or badly
   described: fix the entry instead.
3. **Build it** on its own branch, with a check in the verifier that shares no code with the generator.
4. **Try to fool it**: plant faults in a copy of the result and see that the check names each one. Also try something allowed that
   looks like a fault, and see that it passes. Look at the pictures too;
   most of the bugs so far passed every check and were found by looking.
5. **Run all tests** and re-run the older jobs that use the changed code.
6. **Update this file** in the same change: move the item to *Done*, and add every limit, shortcut or bug noticed on the way
   as a new entry. Update the limits in the README, the main skill and `docs/capabilities.md` when they changed.
7. **Go on** with the next item, or stop as below.

**Stop and ask the owner** before merging or pushing, before adding a dependency, when an item needs a decision or
information only they have, or when the same item has failed twice. Never weaken a check to make a job pass.

**Order**: wrong results first, then what stops a common request, then what makes the output nicer. Small before large when
two are equal. Sizes: S (one sitting), M (a new operation with its check), L (several operations).

## Next

| # | Item | Why | Done when | Size |
|---|---|---|---|---|
| 1 | **Other operating systems: a first real run** | The code is written for macOS and Linux and that layer is tested on Windows, but no job has been run on either | The full test suite and one job with drawings pass on a Linux machine, then on a Mac, and the README says so. Needs such a machine: ask the owner | M |

Item 1 was brought back by the owner on 2026-12-25.

Paused since 2026-12-24: small limits, taken up only when one gets in the way of real work. They wait here, in this order:

| # | Item | Why | Done when | Size |
|---|---|---|---|---|
| 1 | **Sloping pipe** | Drains and condensate lines need a fall, and a run can only be level, upright or at 45 degrees | A run takes a fall (1:100), its joints still measure as tight, and drawings give the fall and the height at both ends | M |
| 2 | **Supports on risers, and support numbers on drawings** | A tall riser hangs from its bends today, and the numbers are on isometrics only | A riser is held at the set spacing or the job says where it can't be; plans show the same numbers as the isometric | M |

## Later

- Very large models: with all drawings about 5,000 elements fit in the 10 minutes a build may take (placing dimensions and tags on ten plans takes most of it, one plan after
  another); nothing larger has been tried, and the generated blocks are regular grids, not real projects; `run_job` shows only the first picture when a set needs several.
- Door and window tags on plans: where two doors share a corner, the line from a tag can cross a number (seen in a 3.7 x 3.3 m room; still readable).
- Moving walls (`blender/moves.py`): curved or slanting walls and beams that meet the moved one, shed roofs across their slope, roofs that would get more or
  fewer sides, dormers and wings that the wall cuts through; footings under the wall; U-shaped courtyards (which side is outside); shapes stored as
  meshes or shared between elements; taking away a storey.
- Taking a wall out (`blender/takeout.py`): whole, straight inside walls, one step per job; not a stretch of a wall between two rooms (a wide `opening` does that, but
  leaves two room objects); rooms with different floor or ceiling heights, or a room that would run round something in its middle, are refused; a gap in the floor or
  its finish and loose wall ends are reported, not mended; property sets, zones and space boundaries of the room that goes are lost; load-bearing is only what the
  model says and what stood on the wall, never calculated.
- Changing doors and windows (`blender/changeopening.py`): straight walls only, not curved walls, roofs or slabs; to another wall it has to be removed and made anew; "in the
  middle of the room" has to be worked out by the agent; lintels, sills and shutters beside it stay behind; names and types that have the old size in them are
  reported, not changed; space boundaries aren't updated; whether a wider door's leaf now hits something is checked only for its closed leaf; strength over a wider hole is never calculated.
- Another size for framed shapes (`blender/framed.py`): not for one with an arch, a diagonal bar or a round window, not for one made of separate parts (`IfcPlate`, `IfcMember` in the
  window), not for one that stands at an angle in its wall; no bars are added when a window gets much wider; a plan symbol with an arc is left out, and said; a window that
  got its own shape keeps its type, whose shape still has the old size.
- One Blender that fails to load Bonsai no longer removes the packages that all Blenders share, but one started by hand with another set of add-ons still can; the server doesn't look
  at how much memory is free before it starts a Blender.
- Putting a wall in (`blender/splitroom.py`): one straight wall per job, along a wall of the room; no corner in it, not slanting, not up into a pitched roof; needs a room
  object, a plain one without a hole; the ends have to meet walls squarely, not a curtain wall or a column; a wall is never made around a column or pipe that stands in the
  way; a hung ceiling and the floor finish aren't cut, and the finish stays listed with the old room; zones and space boundaries aren't taken over; the door is a step of its
  own; whether an old door's leaf now hits the new wall isn't checked.
- Room sizes (`blender/roomsize.py`): a floor area instead of a width; two walls that each give half; rooms with more than one width need the wall across
  them named; choosing which wall moves is left to the agent and the user.
- Another storey (`blender/storeys.py`): on top only, not in between; a copy of the top storey, not another floor plan; one per job, not with a wall move; the stair is a
  step of its own and its height has to be given; walls that run up into the roof in one piece, flat roofs between parapets and storeys without a floor slab of
  their own are refused; pipes, equipment, railings and stairs aren't copied; a chimney or riser from below isn't made longer (a warning names what the new floor runs
  into); room numbers get the storey's name behind them, not the next number; space boundaries aren't copied.
- The roof over a bay (`blender/bayroof.py`): lean-to or flat only, not hipped at the ends; only in the step that makes the bay, not over one that is there already; it needs a wall
  above along the whole bay, in one line; no gutter, flashing or layers; the floor slab stays under it as a ceiling.
- The gable over a bay under a pitched roof (`blender/baygable.py`): the main roof's pitch and eaves height only, so a wide bay soon reaches the ridge; not the main
  roof running on down over the bay, not hipped at its end; the roof has to be one plain slab per plane (no layers, no boolean cuts); no valley gutter or rafters; only in
  the step that makes the bay; ceilings under the roof aren't cut open.
- Moving part of a wall (`blender/wallparts.py`): two parts in one job; walls that aren't plain rectangles (gables, sloping tops, cut corners); a recess under a
  pitched roof, or a bay in its gable end; end walls of another thickness or slanting ones (bay windows); room boundary objects (`IfcRelSpaceBoundary`) of other programs, which keep the
  old shape. `take`: a pipe that is taken along loses its joint to what stays; nothing is suggested for taking along beyond the warning's list.
- Reducers: halfway along a line or at an open end; eccentric ones on upright nozzles (flat side towards a wall); the curved shape real
  ones have (they are straight cones, with the right ends and length); a wall thickness for the nozzle's end (`wall_mm` is the pipe's).
- Ways round obstacles (`blender/piperoute.py`): diagonals, slanted nozzles beyond straight out, room for the wider flanges, valves and
  supports (the next run checks those), doors and walkways, moving a tee along with its line, several pipes kept side by side. A plant room with two
  blocked lines spends about 15 s more on it.
- Diagonals: 45° branches (laterals), short radius bends, 30° and 60° bends, two diagonals in a row (a rolling offset).
- Holes for pipes: sleeves, fire sealing and lintels, one opening for several pipes, curtain walls, holes round a tee's branch, holes named on
  drawings or in a list.
- Pipe supports: on sloping pipe, guides, anchors and springs, one frame for several pipes, held from columns, extra ones beside
  heavy valves, sizes from the load (today rules of thumb), positions in a list.
- Valves: a maker's STEP part as the valve; butterfly, safety and control valves, actuators; which way a check valve opens; heights from a
  published table (today a rule of thumb, and `height_mm`); valves with other ends than flanges.
- Pipes: insulation thickness, gaskets and bolts in the list, more flange standards (PN10, PN40, class 300).
- Ramps (`blender/ramps.py`): curved ones, flared sides, kerbs and side slopes, two slopes or widths in one ramp, ramps against an existing one; whether a door swings over
  the landing; a railing across a landing's end is a `path_mm` railing of its own; ground isn't modelled, so its foot is wherever the job says; limits are one
  country's common rules, warned about, never a code check; stairs have no arrow on plans yet; the part of a ramp above a plan's cut isn't
  dashed like beams are, and dimension lines on the ramp's side go round its far end, a long way from the walls.
- Stairs and railings: spiral and winding stairs, handrails fixed to walls, more railing styles, railings on stairs that
  are already in the model.
- Roofs: wings with their own pitch or eaves height.
- Dormers and roof windows (`blender/dormers.py`): gable or shed, in one plain sloping slab (no layers); not hipped or curved ones, none across a ridge, hip or
  valley, no row of them in one step; the main roof's thickness, one window each; the rafters they cut aren't trimmed or shown, and strength is never
  calculated; no flashing, gutter or lining; whether a person can stand under one isn't checked; one can't be moved or resized afterwards (take it out and
  make it anew); a wall moved so far that the roof no longer covers one wasn't tried.
- Beams: rolled about their own line, curved, notched over a support (birdsmouth), cut to any other angle, a whole set of rafters fitted to a
  roof in one step, slopes and lengths written on elevations, pipes hung from sloping beams, rafters and braces (a support needs a level face, on a beam).
- High windows on plans: where they are along the wall (a dimension, as the lower ones have), their sill height beside them, holes above the cut without a window in
  them, windows in curtain walls and roofs (only their own outline is dashed, or nothing).
- Beams on plans: names or section sizes beside them, a single centre line at small scales, plates and other parts of a frame above the cut,
  the edges of roofs and slabs above it. A beam right over a wall is dashed on black, where it can't be seen.
- The beams check lists the first 12 problems only, without saying that there are more.
- Steel sections by name beyond HEA, HEB and IPE (UPN, L, RHS, CHS).
- Dimensions beside slanting and curved walls: openings in walls that are neither straight nor round (one bent wall in a file from another
  tool, an ellipse), where a curve's centre lies, radii of curves without openings when there is no space (not reported), inner walls that meet a
  curve, curved edges of slabs. The arc sign stands before the number, as CAD forums report for ISO 129-1; the standard itself wasn't read.
- Drawings: US Letter and other sheets, the user's own title block, swings for double, sliding and folding doors, lengths along pipes on plans (the isometrics have them), names for pipes in files from
  other tools (drawn already), and a way to finish a plan when a name has no room (today the job fails and asks for a larger scale).
- Heights of pipes: above the floor of the pipe's storey only (no level from a datum, no choice of the pipe's bottom, "BOP"); none for risers' ends, 45 degree
  climbs or stretches under 8 mm of paper; one without room is left out with a warning. No drafting standard was found for them, only what CAD programs offer.
- Names on elevations and sections: a line glimpsed through a gap (2.5 mm of paper or less) has none; a straight pipe open
  at both ends, seen on its end with another line right behind it, fails the check, because the dot of its name lies in the bore; windows count as solid, so a pipe behind a pane has no name (the drawing engine doesn't show it either); a line shown in
  two places is named once.
- Names of equipment (`blender/equipnames.py`): what the job inserts only, unless `"equipment": true`; nothing without a name, under 3 mm of paper, or mostly
  hidden; pipes, dimensions and heights have their place first, so in a crowded view a name is left out with a warning. The list has no weights,
  makers, duties or connections, gives sizes along the model's axes (a turned pump measures larger than it is) and places from the model's
  origin, not from a wall or a grid. No standard for either was read; checklists for plant rooms ask for names on the layout and in a list.
- DXF files: a layer per kind for what is seen beyond the cut and on elevations too (all on *Outlines* now: the drawing engine joins those lines without saying whose they are),
  DWG, real dimension objects that follow what they measure, true arcs and circles (now short straight pieces), blocks for doors, valves and the title
  block, the user's own layer names, and a look at one in AutoCAD itself (none on this PC: they were read back by ezdxf and by the verifier's own reader, and drawn by ezdxf). The check
  doesn't notice a missing line that has another within 0.3 mm of paper, and a wrong layer only when two kinds end up on the same one.
- Isometrics: a title block of the user's own, long lines split over several sheets (one that doesn't fit A0 gets none, with a
  warning), weld numbers, gaskets and bolts, a check valve's direction, wall and floor crossings, sizes that follow the sheet (small lines leave much
  of an A3 empty). They are drawn from two of the four corners; a line with a valve hidden by its own pipe from both gets no sheet, with a warning.
  Lines from other tools' files only when their pieces are joined through ports: tried on none yet. ISO 6412 wasn't read; the conventions come from
  published guides ([wermac](https://wermac.org/documents/isometric.html), [Projectmaterials](https://blog.projectmaterials.com/epc-projects/engineering/piping-isometrics)).
- STEP exports (`blender/stepparts.py`, `sidecar/place_step.py`): a part goes out exact only when its STEP file is one of the job's dependencies and
  nothing is cut out of it; a changed part, or a faceted part of another program's model, still leaves as triangles. The same part used many times is
  written out in full each time. Parts are named by their id in the model, without colours or the assembly's tree. A model in US survey feet
  exports in mm once an exact part is in it.
- STEP parts with cones or rounded edges come in as triangles (10,000 for the plant room's tank, 18,000 with its top edge rounded). Turning
  their surfaces into splines keeps them exact and was tried: Blender's engine hadn't finished one tank after 50 s, against 2 to 4 s for triangles.
- Equipment on drawings (`blender/equipment.py`): parts of no special kind (`IfcBuildingElementProxy`) count as equipment, so a concrete block
  filed as one isn't filled; round faces of other parts made of flat strips (a column from a STEP file) still show every strip; no hatching by
  material. The check looks for stray lines on the 40 largest parts made of flat faces and warns when there are more.
- Schedule marks (D1, W1) written into the model.
- Presentation renders (`blender/present.py`): the model's own colours and materials (now one plain colour per class, and a window is one dark
  pane, frame included), textures, trees and people, a terrain, rooms from inside, before and after from the same spot, a time of day. The
  ground lies under the lowest part, so a basement stands above it. One house was tried; large models and plant rooms weren't.
- Conditions (if/else) inside a job.

## Not planned

Left out on purpose. Don't start these unless the owner asks.

- Structural or pipe design: loads, strength, pressure, flow, stress. An engineer's work; this tool checks geometry.
- Sun studies, and a live view in an open Blender window.
- Automatic tests on GitHub, a one-command installer.

## Done

Newest first. Older work is in [docs/capabilities.md](docs/capabilities.md).

| Date | Item | What the round taught |
|---|---|---|
| 2026-12-26 | Very large models: office blocks of 920 and 4,360 elements timed stage by stage (`samples/make_large_ifc.py`) | Tags and room dimensions compared everything with everything: on 920 elements they took 135 s, now 18 s, with every answer the same as before. Only the largest building showed that 17 large sheets on one picture fade below what can be read, that reading the picture took 6.5 GB, and that a PC short of memory ended a job with a bare error |
| 2026-12-26 | Everything that differs between Windows, macOS and Linux behind one module (`blender_mcp/system.py`) | Written and tested on Windows only: the other systems' branches are tried with their paths and signals stood in for, which can't show how Blender, Bonsai or the browser really behave there |
| 2026-12-26 | Dormers and roof windows in a sloping roof (`dormer`, `roof_window`) | Every check passed a dormer whose overhang ended in an upright notch above the main roof; the picture showed it. Trying two older steps on the finished roof found more than the step's own tests: moving a wall wrote the roof's area on plan instead of along its slope, and a new storey lifted a roof window's hole twice, because a set comes in any order |
| 2026-12-26 | Smaller, exact STEP exports: a part from one of the job's STEP files leaves as that very solid (the skid: 31.8 MB to 0.17 MB, all 8 parts exact) | The old check compared each part's volume and size but never its place, so a part metres away would have passed. A check that says "compared with the model" needs a list of what it compares |
| 2026-12-25 | Ramps in one step (`ramp`), with landings, turns, railings and an arrow with the slope on plans | A run 7 m long in front of a house moved the engine's section out of the house, and every check passed the drawing: only a picture of it showed the front wall from outside. Whatever makes a model bigger needs a look at all its sheets, not only at its own. Where the arrow check and the arrows drew the same line (a run just at the cut), each needed its own margin |
| 2026-12-25 | Another size for framed windows and doors | A handle in one pane pulled the middle bar out of the middle: panes have to share the growth first, handles go along in their pane. The check measured only how thick the bars were and would have passed that, so it compares the panes now. The test run found more: the computer ran out of memory, one Blender failed to load Bonsai, and Blender then removed the packages under every other job. Five jobs failed for it, none for its own reason |
| 2026-12-25 | Changing a door or window (`change_opening`) | `place` on a window moved it into solid wall, 500 mm beside its hole, and every check passed. Now each job is checked for doors and windows that don't stand in their hole |
| 2026-12-25 | Presentation renders of a verified model, in the background (`render_model`) | No graphics card was needed: on a quarter of a laptop's processor a cottage took 14 s as a draft and 39 s at 1600 x 900. The tests start no Blender, so they cost little; two real pictures were enough, and the first showed what no test would: a camera too high for any sky, and pale colours |
| 2026-12-25 | Putting a wall in (`split_room`) | A plain `wall` across a room passed every check and left one room running through it. A test had been given the attribute that real files lack, so it hid that a copied IFC2X3 room was invalid; the first real job showed it, and `add_storey` had the same fault |
| 2026-12-25 | Taking a wall out (`remove_wall`) | Removing a wall with the plain `remove` passed every check and still left two rooms with nothing between them: a check only finds what it looks for. The library's own delete also drops furniture out of the model when its room goes. And in the flat the wall by the living room was also the wall of the bathroom |
| 2026-12-25 | A bay under a pitched roof (`roof: {"shape": "gable"}`) | I expected a bay at the corner of a hipped roof to be impossible and wrote the refusal; with one pitch the valley falls exactly on the hip, so the roof is right, and the check had to learn to look at the neighbouring slab. A house that stands at an angle showed that stored wall lengths were measured along the model's axes: longer slanting walls had been skipped all along, short ones were called wrong |
| 2026-12-25 | Another storey on a finished building (`add_storey`) | The height can't be a number the job asks for: it follows from how the walls below meet the floor, and two programs do that differently. The old stairwell fits the new stair only when both storeys are equally high; the headroom check found that, not me. A door onto a terrace in an inner corner has floor and a wall in front of it and still leads outside: only what the walls close in is inside |
| 2026-12-25 | A lean-to or flat roof over a bay (`roof`) | The office refused a move that had nothing wrong with it: its upper walls stand straight on the lower ones, and "touches" was taken for "meets at an angle". Our own examples all have a floor in between, so none of them could show it. And the layout check found the new roof in the wrong storey before anyone looked |
| 2026-12-25 | Asking for a room size instead of a distance (`size`): from the room's own faces, or between two walls | A planted fault in the wrong unit, 0.015 mm instead of 15, was reported as a collision: the search for collisions counts shapes that only share a face with rounding between them, whatever tolerance it is given. Depth is now measured on its own. And a real model's room ended 100 mm before its wall, so "5 m wide" can be true of the room and not of the space: say both |
| 2026-12-25 | Moving part of a wall, as a bay or a recess (`part`), and taking along what stands against it (`take`) | All 28 tests passed and the first real office failed twice. Its walls name their author, as IFC2X3 files must, and copying a wall copied the author and the program too. And its walls run up through the floor above, so each new piece of wall "ran into" that floor as the whole wall always had: a check for new collisions has to know which old wall a new piece comes from. Try the sample from another program before calling anything done |
| 2026-12-24 | Moving a wall of a finished building (`move_wall`): walls that end at it, floors, roof, rooms, doors and windows follow; `changes.csv` lists everything before and after (check `moves`) | The check works out every corner from the old model alone, so it could be written before the first real run. 25 tests passed and the first real cottage failed on a correct model: the test house had all its walls running through at the corners, and real ones stand between. Build test houses both ways. A post beside the wall then showed that nobody had decided what beams and columns do: say it for each kind of element, and test it. A moved wall also made a hall's door dimension land 0.25 mm beside another line, an old fault no example had shown. Running each job from its own copy of the project, three at a time, took 39 s instead of 100 |
| 2026-12-24 | Names of tanks, pumps and other inserted equipment on plans, elevations and sections, with a list (`equipment_names`) | A name measured against the box round a thing can hang in the air beside a thing that isn't a box: measure to the shape. The harmless change found that, not the six planted faults. A check that measures from the middle of a word fails long words that stand right beside their thing |
| 2026-12-24 | High windows on plans: dashed in a light gap across their wall (`high_windows`) | Dashes on a black wall can't be seen, so the wall itself has to open. The check slices the finished wall at the cut and at the window's height instead of trusting the opening. Another check would then have called a wall that is mostly high windows unfilled: ask of each new mark which older checks look at the same spot |
| 2026-12-24 | Heights of level pipe on plans, elevations and sections (`pipe_heights`) | A number on a drawing needs its zero: the note says from which floor. One height per level stretch, not per piece, keeps the sheet readable; the generator joins pieces through their ports, the check by measuring where their open ends meet. Tests that compare a whole note word for word break with every new note |
| 2026-12-24 | Every drawing sheet also as DXF for CAD: real size, named layers, text as text, title block on a layout (check `dxf`) | The first check passed with a valve missing from a plan: it looked for dark spots, and thin lines are only grey on the picture. It also missed two kinds on one layer, because cut walls are outlined twice. Plant faults on a real job and look at each one that isn't reported. One noisy sheet had filled the report and hidden three others: keep a few faults per sheet. The library (`ezdxf`) was already installed with build123d |
| 2026-12-24 | Names of lines and valves on elevations and sections, of valves on plans (check `pipe_views`) | The first plant room failed: seen from above, the middle of a valve on a riser is its open bore, so the line from its name ended on nothing. Looking then found a name written on its own pipe and two across a wall's edge, which no check minds. The tests also showed that a job asking for elevations only got plans as well. The oldest plant room then failed too: a pipe glimpsed through the gap round another got a name, and a dot on a pipe's very edge lay on the pipe behind it |
| 2026-12-24 | Beams, rafters and braces above a plan's cut dashed on it (check `beam_plans`) | A test that expected nothing upstairs found an old fault: an empty floor got a plan cut at height 0, showing the floor below. It now gets none. Ask of every drawing what it shows where there is nothing to show |
| 2026-12-24 | Equipment as outlines on plans and sections, round faces without lines between their flat strips (check `equipment`) | The list had the cause wrong: the tank was black because cut parts are filled like walls, not because of its strips. Look at the drawing before trusting the list. The new check first looked 4 m to the side on sections and said nothing about the tank, which hid behind its own cut; only its other half, on the walls, gave that away. A check needs an example in which its subject can be seen. A second example (the office skid) then found strip lines kept because of an edge hidden behind them |
| 2026-12-24 | Piping isometrics: a sheet per line with lengths, heights, ends, supports, numbered parts and bill of materials (`isometrics`) | 36 tests passed and the first real plant room still found three faults: pumps are assemblies without a shape of their own, a valve on a 45° pipe is hidden by it from the usual corner, and the browser that prints the PDF sometimes never exits. Then looking at the sheets found a fourth: eccentric reducers had no length, and the check had been told to accept that. An exception written into a check needs a reason a reader of the drawing would accept. The older plant rooms then failed on a sheet that was fine: small slanting print blurs to more grey than the check allowed, so it now measures how light the print is |
| 2026-12-24 | Speed with finely curved STEP parts: on the plant room with a rounded tank, drawings take 30% less time (37 to 26 s) and the checks 17% less (56 to 46 s), with the same drawings and the same evidence | The entry was wrong: a rounded tank took no longer than a chamfered one, because the chamfered one came in as triangles too, against what its own script said. Measure before believing the list. The time went elsewhere: into finding a place for two dimensions among 11,000 lines, and into measuring the same parts again for each check. The first speed test passed on the old code: lines spread evenly let it stop early, a real part bunches them. Single runs promised twice as much: this PC's speed varies by a third, so run old and new code in turn |
| 2026-12-24 | Dimensions for openings in slanting and curved walls; round a curve a thin line that follows it, slim arrows, arc signs and the radius | Outlines made by hand passed while real walls got nothing: a mesh puts points in the middle of straight sides and up to 0.3 mm off a circle. Build test outlines the way meshes come. An older example, run again, found the second of these. A planted fault crashed the check instead of failing it: a crash says nothing about what is wrong |
| 2026-12-24 | Sloping beams: `end_top_mm`, `kind` (rafter, brace) and `cut` (square, plumb) | A slope needs a decision a level beam doesn't: how its ends are cut. Square ends would have made rafters run into each other at the ridge. Two planted faults were hidden because the list of problems stops at 12: plant a few at a time |
| 2026-12-23 | A run that hits something, or crosses space kept free, fails with `via` moves that go round it (`ways_round`) | The goal was first "piped without any `via`"; a line without moves fails for other reasons, so it became "what is suggested works when pasted in". The first suggestion missed everything and still failed, because no support could stand under it: try a suggestion the way the job will use it. Also fixed: quantities crashed on a column or beam without a material |
| 2026-12-23 | Pipe supports: posts, hung clamps and wall brackets, spacing from a [published table](https://www.engineeringtoolbox.com/piping-support-d_362.html) | A name used without its import passed every unit test, because none of them runs the verifier itself: only a real job does. The first plant room put a post in a pump's service space, and `clearance` caught it: what is placed automatically has to respect what the job keeps free |
| 2026-12-23 | 45° bends: a `diagonal` move, measured for angle and corner | Diagonals already worked through `at_mm`, but only with worked-out points, and a slip gave a 37.6° bend nobody sells without a word. Try the gap before building: it was smaller than, and different from, what the list said. The first real job then failed on a correct pipe: the check of the moves had only been tried on made-up ends, never on the move before the diagonal. Run a new check on a real model in the suite too |
| 2026-12-23 | Holes for pipes: `hole_margin_mm` cuts a round, centred hole through each wall or floor a run crosses | Only on request, because cutting structure silently would be wrong. A test file had been skipped as a whole in Blender's Python, with no failure: compare the number of tests with the last round's |
| 2026-12-23 | Valves in a run: gate, globe, ball and check, with standard lengths, by name in `pipes.csv` | A test of the connection points found an older fault: flanges at the end of a straight had theirs numbered backwards, up to 52 mm apart, and no check looked. The check of the plans found hair-thin spikes in the outlines of round parts. Butterfly, safety and control valves were left for later |
| 2026-12-23 | Reducers on nozzles, concentric and eccentric, smaller or larger than the pipe | Every check passed while the eccentric ones came out black on the drawings: 96 flat strips each, every edge drawn. IFC4's tapered solid is smooth. Lengths came from a published table before the first line of code |
| 2026-12-23 | Pipes on plans: dashed above the cut, each line's name and size beside it (`pipe_plans`) | The check found cracks left in the outlines that the picture didn't show, and first took 27 s of its own: time a new check too. Three of its tests passed without the code they were for: take the code out once to see them fail |
| 2026-12-23 | Every inserted STEP part is checked against its source, also when the job doesn't ask (`step_parts`) | Two parts moved in a finished model passed every check before this. A new check also needs a try with something done on purpose: its first version failed a hole cut into a part |
| 2026-12-23 | Bend radii compared with a published table, and kept by a test | All 14 were right |
| 2026-12-23 | Pipe runs, clearance zones and the pipe list | Found on the way: STEP parts losing their place in an assembly, and drawings that never finished |
