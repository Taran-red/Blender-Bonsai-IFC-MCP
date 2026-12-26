# Using Blender MCP

## The loop

```
you ask → agent reads the main skill → writes a job → check_job → run_job → reads the result → fixes (new job_id) → reports
```

1. **Ask in plain words.** Give sizes, names and files. The agent is told not to guess dimensions: anything
   missing comes back as a short *To confirm* list.
2. **The agent writes a job**: a JSON file with `parameters`, `features` (what to build or change), `outputs`
   (model, quantities, drawings, STEP) and `validation` (what must be true).
3. **`check_job`** expands any loops (`repeat`, `grid`), then rejects malformed jobs before Blender starts: unknown
   fields, aliases used before they're defined, undeclared parameters, and IfcOpenShell calls that don't exist in
   the installed version.
4. **`run_job`** builds in a headless Blender, then a fresh Blender process re-opens the saved model and runs the
   checks. The result is `verified`, `failed` (with the failed checks and their numbers), `blocked` (Blender
   crashed or timed out twice), or `rejected` (the job itself is invalid).
5. **The agent looks at the pictures** that `run_job` returns (`preview_sheet.png`, `preview_focus.png`,
   `drawings.png`) and at its `warnings`, because a model can pass
   its checks and still look wrong, and reports what it saw.
6. **Fixes go under a new job_id** (`-r2`, `-r3`). Resubmitting the same job returns the same result from cache.

## What a job looks like

```json
{
  "schema_version": 1,
  "job_id": "demo-shell-r1",
  "document_type": "ifc_new",
  "units": "mm",
  "parameters": {"length": 6000, "width": 4000, "height": 3000, "wall_t": 200},
  "dependencies": {},
  "features": [
    {"op": "new_project", "name": "Demo", "storeys": [{"name": "Ground", "elevation_mm": 0, "as": "ground"}]},
    {"op": "wall", "name": "W-South", "container": "$ground", "start_mm": [0, 0], "end_mm": [{"param": "length"}, 0],
     "height_mm": {"param": "height"}, "thickness_mm": {"param": "wall_t"}, "align": "left", "as": "w_south"}
  ],
  "outputs": {"model": "demo-shell.ifc", "quantities": true},
  "validation": {
    "expect_counts": {"IfcWall": 1},
    "expect_bbox_mm": [{"element": "$w_south", "size": [6000, 200, 3000]}]
  }
}
```

The full format (every operation, value form and check) is in the main skill,
[blender_mcp/skills/blender-mcp/SKILL.md](../blender_mcp/skills/blender-mcp/SKILL.md), and the JSON Schema in
[schemas/job.schema.json](../schemas/job.schema.json). Working jobs to copy from:
[jobs/examples/](../jobs/examples) (built from scratch) and [jobs/samples/](../jobs/samples) (working on the
files in [samples/](../samples)).

### Operations
- `new_project` / `open_model`: start a new IFC file, or copy an existing one to edit.
- `wall`, `slab`, `opening` (with a door or window; a door can get a single swing that plans draw): one-step
  building elements. `new_project.true_north_deg` sets the model's TrueNorth, which names elevations and turns the
  north arrow on plans.
- A `wall` with `through_mm` is curved: an arc from its start through that point to its end. Openings work on it too.
- `column`, `beam`: `profile` is a steel section by name (`"HEA200"`, `"IPE 300"`; HEA, HEB and IPE) or an own shape, e.g.
  `{"shape": "rectangle", "width_mm": 300, "depth_mm": 500}` (also `circle`, `i`, `box`, `pipe`). A column stands at `at_mm` and is
  `height_mm` tall; a beam runs from `start_mm` to `end_mm` with its top at `top_mm` above the storey. `material` is
  optional. Members of one section and material share a type. See `jobs/examples/demo-frame-r1.json`.
- A `beam` with `end_top_mm` slopes to that height at its end. `"kind": "rafter"` or `"brace"` makes it an `IfcMember` of that kind.
  `cut` is how its ends are cut: `square` to it, or `plumb` (upright), so that two rafters meet at a ridge; rafters are cut plumb
  unless you say otherwise. See `jobs/examples/demo-frame-r2.json`.
- `move_wall`: change a finished building, e.g. "make the living room 1 m wider". The walls that end at the moved wall, the floors, the roof,
  the rooms and its doors and windows follow; so do the walls in line on other storeys when it is an outside wall. `changes.csv` lists everything that
  changed with its place, size and area before and after. A column inside the wall goes along and a level beam that ends on it gets longer. Pipes, equipment
  and columns beside the wall stay, and the result names what stood against it, unless `take` lists them: `"take": [{"guid": "..."}]` moves
  them by the same distance, each with its parts.
  See `jobs/samples/office-wider-r1.json`.
- `move_wall` with `size` instead of `by_mm` moves the wall until the room is as wide as asked: `"size": {"clear_mm": 4500, "room": {"guid": "..."}}`,
  or `"wall"` with the wall across the room when the model has no room objects or the room has more than one width. The size is measured square to the
  wall, between inner faces, and `sizes` in the result gives it as measured in the finished model. See `jobs/samples/office-room-size-r1.json`.
- `move_wall` with `part` moves only a stretch of one wall, as a bay or a recess: `"part": {"room": {"guid": "..."}}` is the stretch along a room,
  `"part": {"from_mm": 2000, "to_mm": 5000}` is from one place to another in the model's X (its Y for a wall that runs along Y), end walls included.
  The wall is cut, an end wall as thick as the wall closes each side, and rooms and floors get the same bay. It has to be the job's last `move_wall`.
  See `jobs/samples/office-deeper-room-r1.json`.
- `move_wall` with `part` and `roof` puts a roof over a bay that stands out under another storey: `"roof": {"pitch_deg": 15, "thickness_mm": 180,
  "overhang_mm": 200}`, with `"storeys": "this"`. It is a lean-to against the wall above (flat with `pitch_deg` 0), with a triangular side wall on each
  end wall. When it would cover a window above, the job says the steepest pitch that fits. See `jobs/samples/office-bay-roof-r1.json`.
- Under the low side of a pitched roof, the bay gets a gable instead: `"roof": {"shape": "gable"}`. Pitch, thickness, overhang and eaves height are the main
  roof's; its slab is cut along two valleys, and a wall closes the gable. The bay can be as wide as the gable stays below the ridge, and the refusal says how
  wide that is. See `jobs/samples/cottage-bay-r1.json`.
- `add_storey` puts another storey on top of a finished building: `{"op": "add_storey", "name": "Second"}`. The top storey's walls, floors, columns, beams and
  rooms are copied up with their windows and inner doors, and the roof goes up. How high follows from the building: the new walls stand over the old ones as
  those stand over the storey below. Stairs, furniture, equipment and doors that lead outside aren't copied, and `not_copied` in the result lists them. A
  stairwell in the floor is copied; add the stair with `stair`. See `jobs/samples/office-new-storey-r1.json`.
- `remove_wall` takes inside walls out of a finished building, with their doors, openings and the finishes on them: `"walls": [{"guid": "..."}]`. The rooms on
  both sides become one; `keep` says which room object stays (otherwise the biggest) and `name` what it is called. Furniture listed in a room that goes is
  listed in the one that stays. An outside wall is refused. For a wide opening instead of the whole wall use `opening` without `fill`.
  See `jobs/samples/office-open-plan-r1.json`.
- `split_room` puts an inside wall into a finished building and makes two rooms of one: `room`, the wall `from` which `size_mm` is measured (the new room lies there,
  that wide between the walls; without `size_mm` both are as wide), the wall's `name` and the `new_room`'s. The wall is a copy of `like`, or of the longest inside
  wall on the storey, or a plain one with `thickness_mm`. It starts at its west end (its south end when it runs north), so its door is an `opening` with
  `"host": "$wall"` and an offset from there. The check says how many doors and windows each room has and warns when nothing leads into one.
  See `jobs/samples/office-meeting-room-r1.json`.
- `change_opening` changes a door, a window or a bare opening of a finished building, with its hole: `by_mm` `[x, y]` along the wall, `sill_mm` above the bottom of
  the wall, `width_mm` and `height_mm`, any of them in one step, and one step for each door or window. When the width changes its middle stays, or with `keep` the side at
  that end of the wall (`"west"`). The hole in another leaf of the wall right behind it follows. Frames, bars and handles keep
  their size, the glass and the leaf between them grow or shrink in proportion, and a door's handle stays at its height; when several windows share one shape, only the one
  asked for changes. A shape with an arch, a diagonal bar or separate parts can only be moved. See `jobs/samples/office-larger-window-r1.json` and, for framed ones,
  `jobs/samples/office-framed-window-r1.json`.
- `slab_opening`, `stair`, `roof`: a hole through a slab (a stairwell); a stair, straight or with `landings` that go straight
  on, turn a quarter or turn back; and a gable, hip or shed roof, optionally with the gable walls, and with `wings` for L,
  T, U and cross plans. See `jobs/examples/demo-cottage-r1.json` and `jobs/examples/demo-corner-house-r1.json`.
- `dormer`: puts a dormer into a sloping roof of this job or of a finished building: the hole, a front wall with a window, two side walls and a roof of
  its own that runs into the main one. `host` is the roof, `at_mm` `[x, y]` the middle of its front on plan. `width_mm`, `window_width_mm` and
  `window_height_mm` set its size; `shape` is `gable` (two slopes, the default) or `shed` (one flatter slope). When it would run into the ridge, a hip, the
  eaves or another dormer, the job stops and says why.
- `roof_window`: a window that lies in the slope, with its hole: `host`, `at_mm` (its middle on plan), `width_mm`, and `height_mm` measured up the slope.
- `ramp`: straight sloping runs with level landings between them. `end_mm` is the middle of its last edge at the top, e.g. the middle
  of a door on the wall's outer face, and the foot follows from it (or give the foot, `start_mm`). `height_mm`, `width_mm` and
  `slope_1_in` (12) set how long it gets; `base_mm` is its foot above the storey, negative where the ground is lower. `landings` turn
  it a quarter or half way; left out, straight ones come in wherever a run would rise more than 760 mm. `top_landing_mm` puts a level
  landing at the top. It is solid down to its foot, or a slab with `thickness_mm`. Plans show an arrow up each run with its slope ("UP 1:12").
  See `jobs/samples/office-ramp-r1.json` and, folded back on itself, `jobs/samples/cottage-ramp-r1.json`.
- `railing`: posts, a top rail and upright balusters. `{"on": "$stair", "side": "left"}` follows one side of a stair or ramp made
  earlier in the job, round its landings too (`leave_top_landing_open` stops it below a ramp's top landing, for a door on that side); `{"container": "$upper", "path_mm": [[x, y], ...]}` stands on a floor, e.g.
  round a stairwell (`closed` joins the ends). `height_mm` is 1000 and `gap_mm` 100 unless given. See
  `jobs/examples/demo-corner-house-r2.json`.
- `pipe`: a run of steel pipe from one end to the other, with long radius bends, tees and flanges. An end is a nozzle of a piece
  of equipment (`{"on": "$pump", "facing": "-x"}`, found from its geometry; `facing` and `near_mm` are in the equipment's own
  axes), a branch from an earlier pipe (`{"on": "$p101", "near_mm": [x, y, z], "facing": "+y"}`, which cuts a tee into it), or an
  open end (`{"at_mm": [x, y, z], "facing": "+x"}`). `via` lists moves in order: `{"z_mm": 2600}`, `{"x_mm": 5200}` or
  `{"at_mm": [x, y, z]}`; what is left out is filled in along the axes. See `jobs/examples/demo-plant-room-r1.json`.
  On a nozzle of another size than the pipe, `"reducer": "concentric"`, `"eccentric_flat_top"` or `"eccentric_flat_bottom"` joins
  the two; `jobs/examples/demo-plant-room-r2.json` has a DN150 suction line on DN100 nozzles.
  `{"y_mm": 1500, "diagonal": true}` slides over to y = 1500 at 45° while the pipe keeps going ahead, with a 45° bend at each end;
  see `jobs/examples/demo-plant-room-r5.json`. Bends of other angles (from `at_mm` points) are built, but the result warns that they
  must be cut from a standard one.
  `"valves": [{"name": "V-101", "kind": "gate", "near_mm": [x, y, z]}]` bolts valves (`gate`, `globe`, `ball`, `check`) into the
  straights nearest to those points. Their length is the standard one for the kind unless you give `length_mm`; give `height_mm`
  from the maker's sheet, because the default is a rough guess. `stem` turns the handle (`"+y"`). `pipes.csv` lists each by name.
  See `jobs/examples/demo-plant-room-r3.json`.
  `"hole_margin_mm": 25` cuts a round hole, 25 mm clear all round the pipe, through each wall, floor, roof or covering it crosses.
  Without it nothing is cut and the result warns. See `jobs/examples/demo-plant-room-r4.json`.
  `"supports": {}` holds the run up with posts on the floor, clamps hung from a slab, roof or beam, or brackets on a wall, whichever
  is shortest at each place; `"from": "floor"`, `"above"` or `"wall"` keeps to one kind. `spacing_mm` is the most pipe between two
  supports (risers not counted, and half of it to an open end); without it, a [published table](https://www.engineeringtoolbox.com/piping-support-d_362.html)
  for steel pipe with water is used, such as 4.25 m for DN100. See `jobs/examples/demo-plant-room-r6.json`.
  When a run hits something, or crosses space `validation.clearance` keeps free, the failed check comes with a way round to paste
  into the pipe: `P-104: a way round: "via": [{"z_mm": 2600}, {"y_mm": 2340}]`. It keeps 50 mm clear of everything (25 mm at bends), goes
  through a wall only when it has to, and looks for a line your supports fit on. It says so when a valve or a branch needs another
  `near_mm`, or when it finds no way. Nothing is changed for you, and the next run checks the new line like any other. Doors and
  walkways it doesn't know: keep them free with `clearance`. See `jobs/examples/demo-plant-room-r7.json`.
- `insert_step`, `insert_assembly`: STEP parts and assemblies, with source properties.
- `place`, `pset`, `remove`: position, properties, deletion (deletions must be counted in `validation`).
- `api`: any single `ifcopenshell.api` call, for everything else. Read the matching reference skill first
  (`get_skill()` lists them).
- `repeat`, `grid`: loops. The features inside are written once and made for every iteration (`grid` is a
  repeat over X and Y points, for column grids). They are expanded into ordinary features before the job is
  checked, hashed and built, so `check_job` tells you how many features the job really has.

### Loops
```json
{"op": "grid", "x": {"count": 5, "spacing_mm": 6000}, "y": {"count": 3, "spacing_mm": 4000}, "features": [
  {"op": "column", "name": "C-{letter(j)}{i+1}", "container": "$ground", "at_mm": [{"expr": "x"}, {"expr": "y"}],
   "height_mm": 3000, "profile": "HEA200", "as": "col_{i}_{j}"}
]}
```
- `repeat` takes `"for": {"i": [0, 5], "j": [0, 3]}`: ranges run like Python's `range` (`[0, 5]` is 0 to 4,
  `[0, 10, 2]` is 0, 2, 4, 6, 8), the first variable outermost. `{"in": [...]}` gives the values directly.
- `grid` takes `x` (and optionally `y`) as `{"count", "spacing_mm", "start_mm"}` or `{"at_mm": [...]}`, and gives
  the body `i`, `j`, `x` and `y` (mm).
- In the body, `{"expr": "i*6000"}` is replaced by its number and `{...}` in any text by its value
  (`"col_{i}_{j}"`, `"C-{letter(j)}{i+1}"`). Expressions are plain arithmetic (`+ - * / // %`, parentheses,
  `min max abs round floor ceil sqrt pick letter`, and `sin cos tan` in degrees for parts in a circle) on loop variables, `let` names and the job's parameters, read by a
  small parser of their own, never run as code.
- Aliases made in a loop must differ per iteration (`col_{i}_{j}`); later features and checks use the expanded
  names (`$col_4_2`).
- A job can have at most 5,000 features after expansion. `check_job` returns `features_after_expansion`, and
  `show_expanded: true` returns the expanded features. A problem in a feature made by a loop names the iteration:
  `features/8 (grid, i=4, j=2) → features/0/name`.
- The published `job.json` in `runs/<job_id>/verified/` is the expanded job. Writing the same features out by hand
  gives the same job hash.

### Values
Job numbers are millimetres. Any `*_mm` value can be a number, `{"param": "name"}`, `{"neg": ...}` or
`{"sum": [...]}`, so related parts move together when a parameter changes. Inside a loop, any value can also be
`{"expr": "..."}`. Arguments to `api` calls are in SI
metres, written `{"mm": 3000}`. Raw IFC attributes (the `attributes` of `edit_*` calls) are in the model's own
unit, written `{"model_mm": 200}`.

### Checks (`validation`)
`expect_counts`, `expect_props`, `expect_bbox_mm` (size, and `min_mm` for position), `expect_quantities`,
`step_match` (inserted STEP solids against their source: size, volume, faces and position), `clash`, `clearance`, `ids` (an IDS file), `layout`, `allow_removed`. Always
checked too: schema validity (edits are judged only on errors they add), every alias present, every original element
kept (edits), every inserted STEP part true to its source in shape, size and position, Bonsai loads every element, previews render and aren't blank. Outputs get their own checks:
quantities, STEP export (read back; every part's volume, size and place compared, and parts from the job's own STEP files must be those exact solids), drawings (read back and measured).

Columns, beams, stairs, ramps, railings, roofs, curved walls and slab openings are measured in the finished model:
- **Columns and beams**: the line they stand or lie on, slope, length, end cuts, which way they are turned, size across, and the area of the
  cross-section (for named sections, against the published tables). `rests_on` in the evidence names what holds each beam end,
  and `free_ends` lists those that rest on nothing. This is geometry, not a structural design.
- **Ramps**: the slope, width and thickness of every run, the height and size of every landing, headroom, and what the top leads to: the
  floor level with it and the door there. Warnings, not failures: a slope over 1 in 12, a run that rises more than 760 mm, a width under 915 mm
  between the railings, short landings, a rise over 150 mm without railings on both sides, no floor or door at the top, a wall without a door in front of it, or only part of the door in
  front of it. These come from the [US guide to accessible ramps](https://www.access-board.gov/ada/guides/chapter-4-ramps-and-curb-ramps/); other countries differ, some are stricter.
  A plan whose arrow is missing, points down or gives the wrong slope fails.
- **Stairs**: number and height of the steps, length, width, landings, and at least 2,000 mm of headroom over every tread (change it
  with `min_headroom_mm`). A steep or shallow step, or no floor at the top, is a warning. These are common rules of
  thumb, not a building code check.
- **Railings**: the rail's height all along it, no gap wider than asked, and every post and baluster standing on a step or a
  floor. The default sizes are rules of thumb too: check the local building code.
- **Dormers and roof windows**: one layer of roof everywhere, the dormer's own slopes over it and the main one round it, walls that close it on three sides, the
  window's size and place, and a hole no larger than it has to be. Something that still runs through the hole, such as a rafter, is a warning. Whether the
  rafters next to it can carry the roof isn't checked: an engineer has to look at that.
- **Curved walls**: both radii, the ends, the height, and each opening's place.
- **Pipes**: every piece's size, bend radius and angle, every joint, both ends on their nozzles (bolt holes in line) or where the
  job left them open, every move followed, nothing run into, and `pipes.csv` equal to the measured pieces. Going through a
  wall, floor or roof is a warning: cut an opening for it. Fit and connection only: no pressure, flow or strength.
- **Roofs**: the whole plan covered, wings included, pitch, thickness and overhang. Anything sticking into the roof is a warning.

`clearance` keeps space free beside equipment: `[{"around": "$pump", "sides": ["+y", "-y"], "distance_mm": 800}]`. The zone is as
wide as that side of its bounding box and reaches from the floor to `height_mm` (2000). `ignore` is a selector for what
may be there.

The **layout check** looks at every part the job made or moved: does it touch something, stand on its own storey, and lie
near the building? By default it only warns (`warnings` in the result, and the part is red in the previews).
`"layout": {}` makes any finding fail the job; `{"max": 1, "ignore": "IfcLightFixture"}` allows some.

## Outputs

### Drawings
`"drawings": true` draws plans, elevations and sections at 1:100. The long form chooses:

```json
"drawings": {
  "views": ["plans", "sections"],
  "paper": "A3",
  "scale": 50,
  "dimensions": true,
  "schedule": true,
  "isometrics": true,
  "title_block": {"client": "Example client", "revision": "A", "status": "Preliminary", "drawn_by": "TR"}
}
```

- **Paper**: one size for the whole set. `"auto"` (the default) takes the smallest of A4, A3, A2, A1 and A0 that holds every
  view at the scale. Name a size and leave `scale` out, and the finest usual scale that fits is chosen (1:50, 1:100, ...).
  Give both and they are kept; if the drawings don't fit, the job fails and says which size or scale would. `"fit"` cuts
  each sheet to its drawing. Print `drawings.pdf` at 100 % ("actual size") to keep the scale.
- **DXF for CAD**: every sheet also comes as `drawing-*.dxf`, to work on in AutoCAD and other CAD programs. Plans, elevations and
  sections are drawn at real size in millimetres in model space, a plan at the model's own x and y, so that several plans lie over each other. The
  title block and notes are on a layout that shows the drawing at the sheet's scale. Isometrics and the schedule are drawn in the size
  of their paper. What a plan or section cuts, the dimensions, names, tags and the title block have a layer for each kind; everything seen beyond the cut,
  and nearly all of an elevation, is on one layer, *Outlines*. Lines keep their weights, and words
  are text you can edit. Dimensions are lines and text, not linked to what they measure.
- **Dimensions** (on unless `false`): openings, set-backs, walls and overall sizes around each plan, every room's
  clear sizes inside it (both arms of an L-shaped room), and the width and place of doors between rooms; storey levels, heights and
  the overall width on elevations and sections. Sections are cut through the building's walls, also when something long, like a ramp, stands outside. In millimetres; levels in metres. Outside dimensions run to the outer faces
  of the walls and room sizes between the inner ones, so a 4,500 mm wide wing with 250 mm walls has a 4,000 mm room; a note on
  each plan says so.
  Beside a slanting wall the numbers run along its face. A curved wall gets a thin line that follows it, with slim arrows, an arc sign
  before each number and the wall's radius on a line that points at its centre. Those lengths are measured round the face beside them,
  so a 1000 mm window reads a little more there (1006 at a radius of 2750); its straight width is in the schedule.
- **Schedule** (made whenever plans are drawn, unless `false`): doors and windows of the same size and kind get one mark (D1, W1),
  listed with sizes, sill heights, storeys and quantities on a last sheet and in `schedule.csv`. The mark stands beside each one
  on the plans: a circle for doors, a hexagon for windows, dashed for a window above the plan's cut. Plans at scales smaller
  than 1:200 have no room for tags. The model itself isn't changed.
- **High windows**: a window (or a door) that starts above a plan's cut (1.2 m over the floor) is dashed in a light gap across its wall, and a note on
  the plan says so. Its position isn't dimensioned; its sill height is in the schedule.
- **Beams**, rafters and braces above a plan's cut and below the next floor are dashed, and a note on the plan says so. They aren't named. A
  floor with nothing of its own gets no plan.
- **Pipes** on plans: a pipe above the plan's cut (1.2 m over the floor) and below the next floor is dashed, and every line made
  by the `pipe` operation has its name and size beside it ("P-103 DN100"), or at the end of a thin line with a dot on the pipe
  where there is no room. Valves have their names too. Not at scales smaller than 1:200. When a name fits nowhere the job fails: draw at a
  larger scale.
- **Pipes** on elevations and sections: every line and valve that can be seen there has its name, once; what a wall or a tank hides has none.
- **Heights of pipes** on plans, elevations and sections: every stretch of a line that stays level has "CL 2600" beside it, the height of
  the pipe's centre line in mm above the floor of the storey it is on; a note on the sheet says so. A stretch ends where the line climbs. Stretches
  shorter than 8 mm on paper have none, and one without room is left out with a warning. For the bottom of the pipe, take off half its outside diameter.
- **Names of equipment** on plans, elevations and sections, for the STEP parts and assemblies the job inserts (`"equipment": true` for all
  equipment in the model, `false` for none): in the outline where it fits, else beside it, where it can be seen. An assembly has one name. One
  without room is left out with a warning; none at scales smaller than 1:200. An **equipment list** on a sheet of its own and in `equipment.csv` gives
  each one's kind, size along the model's x, y and z, the x and y of its middle, the height of its base above its floor, and its storey.
- **Piping isometrics** (made for the lines the job's `pipe` features make, unless `false`; `true` draws every line of pipe in the
  model whose pieces are joined through ports): one sheet per line with every length to the middle of bends and tees and to flange
  faces, heights (`EL`), what each end joins, supports, a north arrow, and numbered parts with a bill of materials and cut lengths.
  They are **not to scale**: long pipes are drawn short and short ones long so that everything can be read, and the numbers count.
  Sheets are A3, or the paper you name, and larger when a line needs it. A line too long for one A0 sheet gets none, with a warning.
  Look at the north arrow: a line whose valve would hide behind its own pipe is drawn from the next corner.
- **Equipment** (tanks, pumps, pipework, furniture and parts of no special kind) is drawn as an outline where a view cuts it; walls, slabs,
  columns and beams are filled.
- **Title block**: the project's name, the drawing's title, scale, sheet number and date are filled in. `project`, `client`,
  `date`, `revision`, `status`, `drawn_by` and `checked_by` are yours to give; a field you leave out isn't shown.

### Files
Everything is published to `runs/<job_id>/verified/`:

| File | When |
|---|---|
| `<model>.ifc` | Always |
| `preview_sheet.png` | Always: four views on one sheet, one of them from above with the lowest storey cut open |
| `preview.png`, `preview_focus.png` | Always (whole model; the job's own elements) |
| `evidence.json` | Always: every check with its numbers |
| `quantities.csv` | `outputs.quantities` |
| `<name>.step` | `outputs.step` |
| `drawing-*.svg`, `drawings.png` (many large sheets go on in `drawings-2.png`, ...), `drawings.pdf`, `drawing-*.dxf` | `outputs.drawings` |
| `pipes.csv` | The job has pipe runs: pipe per line with cut lengths, bends, tees, flanges |
| `schedule.csv` | With drawings, when the model has doors or windows |
| `clashes.bcf` | Any clash found (open it in a BIM tool) |
| `worker.log`, `verify.log` | Always |

Your input files are copied into the job folder with their SHA-256 and never written to.

## Command line

The same operations without an AI client, for scripts and CI:

```powershell
.venv\Scripts\python.exe -m blender_mcp env
.venv\Scripts\python.exe -m blender_mcp check jobs\examples\demo-house-r2.json
.venv\Scripts\python.exe -m blender_mcp run jobs\examples\demo-house-r2.json
.venv\Scripts\python.exe -m blender_mcp status demo-house-r2
```

## Tips for good results
- Give the agent real dimensions and say which existing elements to touch; ask it to list what it assumed.
- Ask for the checks you care about ("prove the window is in the east wall at 900 mm sill").
- For work on existing files, ask the agent to `query_ifc` first so it uses the model's real names.
- Ask for drawings or the preview when you want to see the result; the agent should describe what it saw.
- For a picture to show a client, ask for a render of a finished job (`render_model`). It is made in the background on a quarter of the
  processor, so it works without a graphics card and you can go on with other work. The files are in `runs/<job_id>/renders/`.
- When a clash involves an existing element, ask for the BCF file instead of letting the agent move things.
