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
| 1 | **Piping isometrics**: one sheet per line, with its dimensions, heights, numbered parts and bill of materials | It is what a pipe shop works from, and the model already holds every length, fitting and joint. Today there are only plans, elevations and `pipes.csv` | Each line of the plant room gets a sheet; a check of its own finds every dimension, number and quantity true to the model, and no two of them on top of each other | L |
| 2 | **Round parts look dark** on elevations and sections: every flat strip's edge is drawn (the plant room's tank, eccentric reducers in IFC2X3 files) | Hard to read, and it hides what is drawn over it | The tank is drawn as its outline and its real edges only | M |

## Later

- Reducers: halfway along a line or at an open end; eccentric ones on upright nozzles (flat side towards a wall); the curved shape real
  ones have (they are straight cones, with the right ends and length); a wall thickness for the nozzle's end (`wall_mm` is the pipe's).
- Ways round obstacles (`blender/piperoute.py`): diagonals, slanted nozzles beyond straight out, room for the wider flanges, valves and
  supports (the next run checks those), doors and walkways, moving a tee along with its line, several pipes kept side by side. A plant room with two
  blocked lines spends about 15 s more on it.
- Diagonals: 45° branches (laterals), short radius bends, 30° and 60° bends, two diagonals in a row (a rolling offset).
- Holes for pipes: sleeves, fire sealing and lintels, one opening for several pipes, curtain walls, holes round a tee's branch, holes named on
  drawings or in a list.
- Pipe supports: on risers and sloping pipe, guides, anchors and springs, one frame for several pipes, held from columns, extra ones beside
  heavy valves, sizes from the load (today rules of thumb), numbers on drawings, positions in a list.
- Valves: a maker's STEP part as the valve; butterfly, safety and control valves, actuators; which way a check valve opens; heights from a
  published table (today a rule of thumb, and `height_mm`); valves with other ends than flanges; their names on plans.
- Pipes: sloping runs, insulation thickness, gaskets and bolts in the list, more flange standards (PN10, PN40, class 300).
- Stairs and railings: ramps, spiral and winding stairs, handrails fixed to walls, more railing styles, railings on stairs that
  are already in the model.
- Roofs: dormers, roof windows, wings with their own pitch or eaves height.
- Beams: rolled about their own line, curved, notched over a support (birdsmouth), cut to any other angle, a whole set of rafters fitted to a
  roof in one step, slopes and lengths written on elevations, beams above the cut drawn dashed on plans (as pipes are; today they are missing), pipes hung from sloping beams, rafters and braces (a support needs a level face, on a beam).
- The beams check lists the first 12 problems only, without saying that there are more.
- Steel sections by name beyond HEA, HEB and IPE (UPN, L, RHS, CHS).
- Dimensions beside slanting and curved walls: openings in walls that are neither straight nor round (one bent wall in a file from another
  tool, an ellipse), where a curve's centre lies, radii of curves without openings when there is no space (not reported), inner walls that meet a
  curve, curved edges of slabs. The arc sign stands before the number, as CAD forums report for ISO 129-1; the standard itself wasn't read.
- Drawings: US Letter and other sheets, the user's own title block, swings for double, sliding and folding doors, high windows
  drawn on plans, dimensions and heights along pipes, line names on elevations and sections, names for pipes in files from
  other tools (drawn already), and a way to finish a plan when a name has no room (today the job fails and asks for a larger scale).
- Isometrics, after the first version: DXF or DWG output, a title block of the user's own, long lines split over several sheets, weld numbers.
- STEP parts with cones or rounded edges come in as triangles (10,000 for the plant room's tank, 18,000 with its top edge rounded). Turning
  their surfaces into splines keeps them exact and was tried: Blender's engine hadn't finished one tank after 50 s, against 2 to 4 s for triangles.
- Schedule marks (D1, W1) written into the model.
- Conditions (if/else) inside a job.

## Not planned

Left out on purpose. Don't start these unless the owner asks.

- Structural or pipe design: loads, strength, pressure, flow, stress. An engineer's work; this tool checks geometry.
- Presentation renders, sun studies, and a live view in an open Blender window.
- Exact STEP export from the original source parts.
- Timing with very large models, automatic tests on GitHub, a one-command installer, other operating systems.

## Done

Newest first. Older work is in [docs/capabilities.md](docs/capabilities.md).

| Date | Item | What the round taught |
|---|---|---|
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
