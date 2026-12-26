# Blender MCP

**Blender MCP** (`blender-mcp`, this repository: *Blender-MCP-with-skills*) is an MCP server that lets an AI agent
(Claude, or any MCP client) build, edit and check **IFC building models** and bring **STEP CAD parts** into them,
using headless **Blender + Bonsai**.

The agent doesn't drive Blender step by step. It writes a *job*: a JSON description of what to build and how to
prove it. The server then:

1. checks the job before anything runs, including every IfcOpenShell call's name and arguments;
2. builds it in a headless Blender process;
3. **verifies the result in a separate, fresh Blender process** against the checks the job declared;
4. returns evidence: pass or fail per check, measured numbers, preview images, and the files.

It also ships **skills**: a main skill on how to write, run and fix jobs, and 13 IFC reference skills (profiles,
materials, geometry, MEP, relationships...). The server serves them over MCP, so every client gets them, including
clients that can't read files from disk.

> **Status:** works and is tested on Windows 11 with Blender 5.2 LTS and Bonsai 0.9. macOS and Linux are
> written for but untested (see [docs/installation.md](docs/installation.md#macos-and-linux)).

**Contents:** [Quick start](#quick-start) · [Why jobs](#why-jobs-instead-of-commands) ·
[What it has built](#what-it-has-built) · [Where it stops](#where-it-works-and-where-it-stops) ·
[Install](#installation) · [Connect](#connecting-to-an-mcp-client) · [Use](#using-it) ·
[Job format](#the-job-format-in-brief) · [Tools and skills](#tools) · [Settings](#settings) ·
[Safety](#safety) · [Docs](#documentation)

---

## Quick start

On Windows 10 or 11, with [Blender 5.2 LTS](https://www.blender.org/download/), the Bonsai extension and
[uv](https://docs.astral.sh/uv/) installed:

```powershell
git clone https://github.com/Taran-red/Blender-MCP-with-skills.git
cd Blender-MCP-with-skills
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m blender_mcp env          # should report "status": "PASS"
claude mcp add blender-mcp --scope user -e "PYTHONPATH=$PWD" -- "$PWD\.venv\Scripts\python.exe" -m blender_mcp.mcp_server
```

Then ask your agent: *"Call blender_environment and tell me the status."* The full steps, other clients and
troubleshooting are below and in [docs/installation.md](docs/installation.md).

## Why jobs instead of commands

Most Blender MCP servers forward code or commands to a running Blender window and report what the script printed.
That is flexible, but the agent can't tell a model that *looks* finished from one that is *right*, and a mistake in
step 3 of 20 surfaces only at the end, if ever. Blender MCP is built around proving the result:

| | Typical Blender MCP | Blender MCP |
|---|---|---|
| What the agent sends | Python or commands, one at a time | A whole job: parameters, features (with loops for repeated elements), outputs, and the checks that prove it |
| Before running | Nothing | Schema check, cross-field rules, and every IfcOpenShell call checked against the installed version, with suggestions |
| Who says it worked | The script's output | A **fresh Blender process** re-opens the saved file and measures it |
| Checks available | None built in | Element counts, properties, sizes and positions, exact STEP geometry match, clashes, IDS, quantities, drawings read back, stairs and roofs measured, floating or misplaced parts, schema validity, "nothing else was deleted" |
| Failure | A traceback | Which check failed, with the numbers (e.g. "min corner 60 mm off"), and the skills to read |
| Re-running | Starts over | Same job = cached result; a changed job gets a new id; attempts and host faults are bounded |
| Your files | Often edited in place | Inputs are copied and hashed; results are published atomically to `runs/<job_id>/verified/` |
| Knowledge | Whatever the model remembers (often old API names) | Skills served by the server, each checked against the installed IfcOpenShell and annotated where they differ |
| Code execution | Usually any Python | No free-form Python: only checked `ifcopenshell.api` calls and a small, safe expression language |
| Speed | Depends on the open session | Blender started in advance: about 3 to 10 s per job after the first (about 15 s) |

The checks also catch the agent's own mistakes. Real examples from testing: a part flipped the wrong way (same size,
wrong corner), a profile 1000 times too small because of a unit mix-up, a selector with an unquoted name, and an
elevation labelled with the wrong compass direction.

## What it has built

Every item is a job that ran and passed verification (details in [docs/capabilities.md](docs/capabilities.md)):

- A **house shell from 4 parameters**: 4 walls, 2 slabs, a door and 2 windows. Net wall area after the door is
  checked to the m² (24.0 gross, 21.9 net).
- A **two-storey cottage** with a stair, its stairwell, a gable roof and gable walls. The checker measures the finished
  mesh: 17 risers of 176.5 mm, 2,094 mm of headroom, the roof's pitch, thickness and cover. The same house without
  the stairwell fails, naming the treads that are too low.
- An **L-shaped two-storey house** with a roof that turns the corner, a stair with a quarter-turn landing, and a curved
  hall wall with a door in it. Its 8 drawings are dimensioned, each number read back against the model. The second
  version has **railings** up both sides of the stair and round the stairwell: every post and baluster is checked to
  stand on a step or the floor, with no gap over 100 mm.
- A **six-room flat** drawn on A3: asked only for the paper size, it chose 1:50, and measured every room both ways
  and every inner door from its nearest corner.
- **Editing a model made by another tool** (IFC2X3, metres, with 5 schema errors of its own): adding a window,
  tagging elements, taking 143 quantities. The edit is judged only on the errors *it* adds, and every original
  element must survive.
- An **8-part pump skid from a STEP assembly**: parts matched to their STEP solids by volume and size (within
  0.05 %), inch and mm units converted, a flange rotated onto a nozzle and proven to sit on it.
- **Plans, elevations and sections** (SVG, PNG and PDF, at scale). The checker reads them back: every cut wall sits
  where the model puts it (0 mm off), printed room areas equal the modelled footprints, and every dimension matches
  what it measures. Every fault planted in deliberately tampered drawing sets was found.
- **Clash detection** with a BCF file for BIM tools, and **STEP export** read back by a separate CAD kernel
  (0.0 % volume error).
- A **steel frame** of 9 columns and 16 beams (HEA 200, IPE 300, IPE 200) from one step per member and three loops. The
  checker measures each one's place, length and cross-section against the published section tables, and says what
  every beam end rests on. A second one has a **pitched top**: rafters that meet at the ridge, and diagonal braces. Plans show the
  members above their cut dashed. Windows above the cut are dashed in their walls.
- A **plant room**: a tank and two pumps from STEP files joined by five pipe runs in DN100 and DN50, with bends, tees and
  flanges, 800 mm kept free on three sides of each pump, and a pipe list with cut lengths. The checker finds each nozzle
  in the equipment's own geometry again and measures the joint: 0 mm off, bolt holes in line. On the plan, pipes under the
  ceiling are dashed; plans, elevations and sections have the name and size of every line, the name of every valve and the height of every level stretch of pipe,
  and of the tank and the pumps, which are also in an equipment list with their sizes and places.
- **Piping isometrics**: a sheet for each line of pipe with its lengths, heights, ends, supports, numbered parts, bill of
  materials and cut lengths, compared by the checker with the measured solids.
- **Changes to finished buildings**: a wall moved with everything that hangs on it, two rooms joined, one split, a window made larger, a storey
  put on top. Each comes with a list of what changed, and the checker proves that nothing else did. Also two dormers and a roof window cut into a cottage's roof.
- A generated **ten-storey office block** of 4,360 elements, with 17 dimensioned sheets and its quantities, in 9 to 10 minutes.
- **Door and window schedules**: numbered types with sizes, sills and quantities on their own sheet and in a CSV, and the
  same number in a tag beside every door and window on the plans.

## Where it works, and where it stops

**Reliable (one-step operations, verified many times):** new IFC projects with storeys; straight walls with
alignment; slabs from any outline; openings with doors and windows (also in other tools' walls); STEP parts and
assemblies (exact geometry in IFC4, faceted otherwise); placement by parameters and rotations; property sets;
quantities; clash checks; drawings (named by the model's TrueNorth, with a north arrow and door swings on plans, dimensions
and a title block, also as DXF for CAD); STEP export; edits to existing IFC2X3 and IFC4 files; `repeat` and `grid` loops.

**Newest, tested on four buildings:** changing a finished building by moving a wall ("make the living room 1 m wider"): the walls that end at it,
floors, roof, rooms, doors and windows follow, with a list of every size before and after, and a check that nothing else changed. A part of a wall
moves too, as a bay or a recess ("make only this room 1 m deeper", "set the front door back"), and named equipment or furniture can go along. A bay under another
storey can get its own lean-to or flat roof against the wall above, in the same step, and a bay under a pitched roof a gable of its own that runs into it. Ask for a
distance or for the size you want ("make the living room 4.5 m wide"): the job works out the move, and the check measures the finished room.
**Taking out a wall** ("knock these two rooms into one"): the inside wall goes with its doors, the rooms beside it become one with the right area, and
the result names what stood on or against the wall.
**Putting in a wall** ("make a meeting room out of part of this office"): it runs from wall to wall and is a copy of an inside wall that is there, the room
becomes two with the right areas, and furniture belongs to the room it stands in. A wall that would end on a window or run through a column is refused with the sizes that fit.
**Changing a door or window** ("move this window 500 mm", "make the door 1 m wide"): it goes along its wall, up or down, or gets another size, always together with
its hole. What is in the way is named, with how far or how wide it can go. A door or window that any job leaves beside its hole now fails the checks.
**Another storey** ("put a floor on top") is one step too: the top storey's walls, floor, columns and rooms are copied up with their windows and inner
doors, and the roof goes up with them.

**New, tested on one plant room:** steel pipe runs (DN15 to DN300) between equipment, with long radius bends, tees, reducers
at the nozzles, flanged valves (gate, globe, ball, check), round holes through the walls and floors they cross, and PN16 or class 150 flanges; clearance zones beside equipment; the pipe list. They check **fit and connection only**.

**Newer, tested on fewer models:** columns, beams, rafters and braces, level or sloping (steel sections by name, or your own rectangle, round, I, box or pipe); door and window schedules with tags on the plans; stairs (straight, or with landings and quarter or half turns), ramps (e.g. a wheelchair ramp to a door, with landings and turns, and an arrow with the slope on the plans), railings on them and along floor edges, slab openings, curved walls,
and gable, hip and shed roofs, with wings for L, T, U and cross plans, dormers and roof windows in them (IFC4 and IFC2X3, millimetre and metre models); the layout check for parts that float, sit on the wrong
storey or lie outside the building. The stair limits (headroom, riser, going) and the railing defaults (1,000 mm high, 100 mm gaps) are common rules of thumb, **not a building
code check**.

**Works with care (low-level `api` features plus reference skills):** anything `ifcopenshell.api` can do in one call
per step: other profiles, materials and material sets, element types, MEP systems,
relationships, classifications. The agent writes one feature per call. The server checks names and arguments
before running, and verification proves the result, but each new kind of element needs its own checks. Proven so
far: a typed steel column.

**Not supported (yet):**
- Ramps have straight runs of one slope and width: no curved ramps, flared sides, kerbs or side slopes. The limits it warns about are one country's common rules, **not your
  building code**. Whether a door swings over the ramp's landing isn't checked. Beams are straight, and a sloping one can't be rolled about
  its own line or notched over a support. No spiral or winding stairs.
  Dormers have a gable or shed roof as thick as the main one, and the rafters they cut aren't trimmed or checked for strength. Railings come in one style (square posts, a top rail, upright balusters), go on stairs and ramps made in the same
  job or along straight-sided paths on a level floor, and have no wall-mounted handrails. A roof's wings share its pitch and eaves height.
- Moving walls: straight upright walls, moved square to themselves. A size is a clear width, not a floor area. Part of a wall moves only when the wall is a plain rectangle, one part per job. Under
  a pitched roof a bay needs a gable of its own, on the roof's low side and lower than its ridge; a recess there, or a bay in a gable end, is refused. A bay gets its roof only in the step that makes it. A curved or slanting wall that meets the
  moved one, a sloping or slanting beam that ends on it, a shed roof across its slope, and a roof that would need more or fewer sides are refused. Foundations,
  pipes, equipment and furniture stay where they are unless the job names them; what stood against the wall is listed. Sizes stored by other programs under their own names aren't updated, and the result says so.
- Taking out walls: whole, straight inside walls. Rooms with different floor or ceiling heights can't be joined. Whether the wall carried anything is not
  checked, only what stood on it and whether the model calls it load-bearing.
- Putting in walls: one straight wall per job, square to a wall of the room, with a level top (not up into a pitched roof). The model needs room objects.
- Doors and windows: in straight walls only. A framed window or a panelled door from another program keeps its frame, bars and handles when it gets another size; one with
  an arch, a diagonal bar or separate parts can only be moved.
- Another storey: on top only, a copy of the top storey, one per job. The stair up to it is a step of its own. Walls that run up into the roof in one piece, a flat
  roof between parapets and a top storey without a floor slab are refused. Whether the walls and foundations below carry another storey is not checked.
- Structural design: no loads, strengths or connections. A beam end that rests on nothing is mentioned, not judged. Steel by
  name is HEA, HEB and IPE; other series need their sizes.
- Pipe design: no pressure, flow, stress or insulation, and no slope, gaskets or bolts. A run
  goes where the job sends it. When it runs into something the check fails and suggests `via` moves that go round, square to the axes only;
  it knows nothing of doors and walkways, and changes nothing by itself.
  Bends are 90° or 45°; tees leave square only. A reducer goes on a nozzle; a line can't change size halfway or at an open end. Valves
  have the standard length and flanges but a simplified shape, and their height is a rough guess unless you give it; they don't show
  which way a check valve opens. Holes for pipes are round, one per pipe, and take plain straight pipe only: no sleeves, fire sealing or lintels. Supports are
  simple posts, hung clamps and wall brackets at a set spacing, on level pipe only: their strength isn't calculated, risers get none, and there are no
  guides, anchors or shared frames. Plans, elevations and sections name every line and valve they show and give the heights of level pipe, but no lengths (the isometrics
  have them). Pipes from another tool's file are drawn, but not named.
- Drawings come as DXF for CAD, not DWG. In a DXF the dimensions are lines and numbers, not CAD's own linked dimensions; curves are short straight
  pieces, there are no blocks, and what is seen beyond the cut (nearly all of an elevation) is on one layer. The files were read back by two separate readers and drawn by one of them, but not opened in AutoCAD itself.
- Isometrics aren't to scale. A line that doesn't fit one A0 sheet, or that can't be drawn clearly, gets none (a warning says so).
  No weld numbers, insulation, gaskets or bolts on them, and a check valve's direction isn't shown.
- Conditions inside a job (if/else). Loops are supported up to **5,000 features after expansion**. Largest run so
  far: an 800-column grid (4,808 features), about 9 s of build and checks.
- General Blender work (your own materials and textures, interior renders, animation, sculpting; `render_model` gives plain pictures from outside). This is an
  IFC/BIM tool.
- Watching the model being built live in an open Blender window.
- Your own title-block template, or paper other than A4 to A0 (US Letter, for example). Spaces too
  small on paper for a readable number get no dimension, and neither do openings in walls that are neither straight nor round. The schedule's columns and marks (D1, W1) are fixed, and the marks aren't written into the model.
- Door swings for double, sliding or folding doors (only single-swing doors are drawn).
- Very large models: the largest tested is a generated ten-storey office block of 4,360 elements. One change to it takes about 2 minutes,
  with a full set of dimensioned drawings about 9 to 10. A build and its checks may each take 10 minutes at most, so with all drawings
  about 5,000 elements is the end; without drawings larger models should work, but none has been tried. Keep several GB of memory free.
- STEP export: a part with rounded edges that was changed after it came in (a hole cut in it), or whose STEP file isn't one of the job's, still goes
  out as triangles where the model has no exact shape for it: the sample pump skid is 32 MB that way, against 0.2 MB as exact solids.
- macOS and Linux: the code is written for them (`blender_mcp/system.py`) and that part has tests, but no job has been run on either yet.
  Text on drawings is laid out for Arial and could sit differently where Arial isn't installed.

## Requirements

- Windows 10 or 11; macOS and Linux should work but are untested
- [Blender 5.2 LTS](https://www.blender.org/download/)
- The **Bonsai** extension (installed from Blender's *Get Extensions*)
- Python **3.12** (the easiest way is [uv](https://docs.astral.sh/uv/))
- Microsoft Edge or Google Chrome (only for rendering drawings to PNG and PDF; Edge ships with Windows; Chromium also works on macOS and Linux)
- About 2 GB of disk space and 1 GB of free RAM while jobs run (4 GB for models of thousands of elements with all their drawings)

## Installation

### For people

1. **Install Blender 5.2 LTS** to its default folder (`C:\Program Files\Blender Foundation\Blender 5.2\`).
2. **Install Bonsai**: open Blender, then *Edit → Preferences → Get Extensions*, allow online access, search
   **Bonsai** and click *Install*. Close Blender.
3. **Get the code**:
   ```powershell
   git clone https://github.com/Taran-red/Blender-MCP-with-skills.git
   cd Blender-MCP-with-skills
   ```
4. **Create the Python environment** (Python 3.12):
   ```powershell
   uv venv --python 3.12 .venv
   uv pip install --python .venv\Scripts\python.exe -r requirements.txt
   ```
   Without uv: `py -3.12 -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt`.
5. **Check the setup**. This starts Blender headless, enables Bonsai and reports versions:
   ```powershell
   .venv\Scripts\python.exe -m blender_mcp env
   ```
   `"status": "PASS"` means ready. If Blender is somewhere else, set `BLENDER_MCP_BLENDER` to its `blender.exe`.
6. **Connect your AI client** (next section).

### With an AI agent

Open the cloned folder in an AI coding agent (Claude Code, Cursor, Codex...) and paste:

> Set up this repository by following AGENTS.md: check the prerequisites, create the Python environment, run the
> environment check, connect the MCP server to my client, and verify it with a test job. Ask me before installing
> anything system-wide or changing my client's configuration.

[AGENTS.md](AGENTS.md) holds the exact steps, checks and rules an agent needs.

## Connecting to an MCP client

The server runs over stdio: `<repo>\.venv\Scripts\python.exe -m blender_mcp.mcp_server`, with `PYTHONPATH` set to
the repository folder. Replace `C:\path\to\Blender-MCP-with-skills` below with your clone's full path.

**Claude Code** (once, for all your projects):
```powershell
claude mcp add blender-mcp --scope user -e PYTHONPATH=C:\path\to\Blender-MCP-with-skills -- C:\path\to\Blender-MCP-with-skills\.venv\Scripts\python.exe -m blender_mcp.mcp_server
```
Or copy [`.mcp.json.example`](.mcp.json.example) to `.mcp.json` in the repository and fix the paths: it then works
for Claude Code opened in this folder.

**Claude Desktop**: *Settings → Developer → Edit Config*, add this to `claude_desktop_config.json`, then fully quit
and restart Claude Desktop:
```json
{
  "mcpServers": {
    "blender-mcp": {
      "command": "C:\\path\\to\\Blender-MCP-with-skills\\.venv\\Scripts\\python.exe",
      "args": ["-m", "blender_mcp.mcp_server"],
      "env": {"PYTHONPATH": "C:\\path\\to\\Blender-MCP-with-skills"}
    }
  }
}
```

**Other MCP clients** (Cursor, VS Code, Codex...): use the same command, arguments and `PYTHONPATH`.

**To check it's connected**, ask the agent: *"Call blender_environment and tell me the status."* It should report
`PASS` with the Blender, Bonsai and IfcOpenShell versions.

## Using it

Ask for what you want in plain words. The agent reads the main skill and writes the job:

> Build a 6 × 4 m single-storey shell: 200 mm walls, 3 m high, a 250 mm ground slab, a door in the south wall.
> Then give me the plans and the wall areas.

> Open `C:\projects\office.ifc` and add a 1.2 × 1.5 m window to the east wall of Level 1, 900 mm sill. Don't change
> anything else.

> Put these two pumps and the tank in the plant room, connect them with DN100 pipe, keep 800 mm clear for maintenance, and
> give me the drawings and a pipe list.

> Put the pump skid from `skid.step` on the ground floor at (4000, 2500) and check it doesn't clash with anything.

The agent calls `check_job`, then `run_job`, looks at the preview and reports which checks passed, with the path
of the verified model. Results go to `runs/<job_id>/verified/`; your input files are never changed. You can also run
a job yourself: `.venv\Scripts\python.exe -m blender_mcp run jobs\examples\demo-house-r1.json`.

More in [docs/usage.md](docs/usage.md).

## The job format in brief

A job is one JSON file: parameters, the features that build the model, the outputs to write, and the checks that
prove it. Lengths in a job are millimetres. This one (it passes `check_job`) makes a 5 × 4 m room with a door:

```json
{
  "schema_version": 1,
  "job_id": "readme-room-r1",
  "document_type": "ifc_new",
  "units": "mm",
  "description": "A 5 x 4 m room: floor slab, four 200 mm walls, one door.",
  "parameters": {"len": 5000, "wid": 4000, "ht": 2800, "t": 200},
  "dependencies": {},
  "features": [
    {"op": "new_project", "name": "Room", "storeys": [{"name": "Ground", "elevation_mm": 0, "as": "ground"}]},
    {"op": "slab", "name": "Floor", "container": "$ground", "depth_mm": 200,
     "outline_mm": [[0, 0], [{"param": "len"}, 0], [{"param": "len"}, {"param": "wid"}], [0, {"param": "wid"}]]},
    {"op": "wall", "name": "W-South", "container": "$ground", "align": "left", "as": "south",
     "start_mm": [0, 0], "end_mm": [{"param": "len"}, 0], "height_mm": {"param": "ht"}, "thickness_mm": {"param": "t"}},
    {"op": "wall", "name": "W-East", "container": "$ground", "align": "left",
     "start_mm": [{"param": "len"}, {"param": "t"}], "end_mm": [{"param": "len"}, {"sum": [{"param": "wid"}, {"neg": {"param": "t"}}]}],
     "height_mm": {"param": "ht"}, "thickness_mm": {"param": "t"}},
    {"op": "wall", "name": "W-North", "container": "$ground", "align": "left",
     "start_mm": [{"param": "len"}, {"param": "wid"}], "end_mm": [0, {"param": "wid"}], "height_mm": {"param": "ht"}, "thickness_mm": {"param": "t"}},
    {"op": "wall", "name": "W-West", "container": "$ground", "align": "left",
     "start_mm": [0, {"sum": [{"param": "wid"}, {"neg": {"param": "t"}}]}], "end_mm": [0, {"param": "t"}],
     "height_mm": {"param": "ht"}, "thickness_mm": {"param": "t"}},
    {"op": "opening", "name": "D1", "host": "$south", "offset_mm": 800, "width_mm": 900, "height_mm": 2100,
     "fill": {"ifc_class": "IfcDoor", "name": "Door"}}
  ],
  "outputs": {"model": "readme-room.ifc", "preview": true},
  "validation": {
    "expect_counts": {"IfcWall": 4, "IfcSlab": 1, "IfcDoor": 1},
    "expect_bbox_mm": [{"element": "$south", "size": [5000, 200, 2800], "min_mm": [0, 0, 0], "any_orientation": false}],
    "clash": [{"a": "IfcSlab", "b": "IfcWall", "max": 0}]
  }
}
```

| Part | What you can use |
|---|---|
| Features (`op`) | `new_project`, `open_model`, `wall`, `slab`, `opening`, `slab_opening`, `column`, `beam`, `stair`, `ramp`, `railing`, `roof`, `dormer`, `roof_window`, `pipe`, `move_wall`, `remove_wall`, `split_room`, `change_opening`, `add_storey`, `insert_step`, `insert_assembly`, `place`, `pset`, `remove`, `api` (any checked `ifcopenshell.api` call), and the loops `repeat` and `grid` |
| Outputs | `model` (the IFC file), `preview` (images), `step` (STEP export, read back), `quantities` (in the model and as CSV), `drawings` (plans, elevations and sections as SVG, PNG, PDF and DXF for CAD; on A4 to A0 sheets with dimensions, a title block and a door and window schedule; an isometric per line of pipe; elevations named by TrueNorth, a north arrow and door swings on plans) |
| Checks (`validation`) | `expect_counts`, `expect_props`, `expect_bbox_mm`, `expect_quantities`, `step_match`, `clash`, `clearance`, `ids`, `layout`, `allow_removed`; schema validity and "Bonsai loads every element" always run; swing doors, stairs, ramps, roofs, dormers, roof windows, curved walls, slab openings and pipe runs the job makes are measured in the model |

The complete format, with every field, unit rule and the run, read, fix loop, is in the main skill:
[blender_mcp/skills/blender-mcp/SKILL.md](blender_mcp/skills/blender-mcp/SKILL.md). The schema is
[schemas/job.schema.json](schemas/job.schema.json), and worked examples are in [jobs/examples/](jobs/examples).

### Tools

| Tool | What it does |
|---|---|
| `get_skill` | Lists the skills, or returns one (`get_skill("blender-mcp")` is the main skill) |
| `blender_environment` | Preflight: Blender, Bonsai, IfcOpenShell and STEP support, warm Blender processes, drawing renderer |
| `check_job` | Validates a job without running it (and says how many features its loops expand to); a wrong field name gets the likely right one |
| `run_job` | Runs a job: build, verify in a fresh process, publish. Returns the pictures too: a sheet of four views, the job's own elements, and any drawings |
| `job_status` | State and evidence of an earlier job |
| `render_model` | A presentation picture of a verified model with sun, sky and shadows. Renders in the background at low priority, without a graphics card; call it again for the picture |
| `query_ifc` | Reads an IFC file: elements by selector, with their properties |

### Skills

| Skill | Covers |
|---|---|
| `blender-mcp` | The main skill: job format, units, operations, checks, the run, read, fix loop, reporting |
| `ifc-api` | The `ifcopenshell.api` modules and calling conventions |
| `ifc-concepts` | IFC data model: spatial structure, placements, representations, relationships |
| `ifc-elements` | IFC classes and how to traverse them |
| `ifc-utilities` | Selectors and `ifcopenshell.util` helpers |
| `ifc-creation` | Creating projects, storeys and elements |
| `ifc-geometry` | Representations and geometry |
| `ifc-profiles` | Profiles for columns, beams and members |
| `ifc-materials` | Materials, layer sets and profile sets |
| `ifc-relationships` | Types, aggregation, containment, voids and fillings |
| `ifc-mep` | Distribution systems, ports, MEP elements |
| `ifc-validation` | Schema validation and IDS |
| `ifc-schema-errors` | IFC2X3 vs IFC4 vs IFC4X3 differences |
| `ifc-error-patterns` | Common IfcOpenShell errors and fixes |

The reference skills' examples are Python for IfcOpenShell 0.8. When one is served, it comes with a note on writing
its examples as job features, and a list of any calls in it that don't exist in your installed version.

## Settings

Set these in your MCP client's `env` block (or the shell) when you need them:

| Variable | Default | What it does |
|---|---|---|
| `BLENDER_MCP_BLENDER` | `C:\Program Files\Blender Foundation\Blender 5.2\blender.exe` | The Blender executable used for every build and check |
| `BLENDER_MCP_BROWSER` | Edge, then Chrome, from the usual install folders | The browser that renders drawings to PNG and PDF |
| `BLENDER_MCP_WARM` | `2` for the MCP server | Blender processes kept started in advance (`0` turns this off) |
| `BLENDER_MCP_WARM_IDLE` | `600` | Seconds before idle warm processes are closed |

## Safety

- Everything runs on your computer. The server starts Blender (and, for drawings, a headless browser with a
  throwaway profile) as local processes and talks to your client over stdio only.
- Jobs can't run free-form Python. An `api` feature can only call an `ifcopenshell.api` function that exists in the
  installed version, with checked arguments, and loop expressions use a small parser of their own, never `eval`.
- Your input files are copied and hashed before a job runs and are never written to. Results appear in
  `runs/<job_id>/verified/` only if every check passed.

## Documentation

- [docs/installation.md](docs/installation.md): detailed setup, configuration and troubleshooting
- [docs/usage.md](docs/usage.md): workflow, writing jobs, outputs, reading results
- [docs/capabilities.md](docs/capabilities.md): every verified test job, and what the checks caught
- [docs/how-it-works.md](docs/how-it-works.md): architecture, verification, warm Blender, skills
- [docs/development.md](docs/development.md): tests, project layout, regenerating the API list, contributing
- [implementation.md](implementation.md): what is built next, and how the work goes on
- [AGENTS.md](AGENTS.md): setup steps for AI agents

## Contributing

Issues and pull requests are welcome. Please include a job that demonstrates the change (and, for a new check, a
job that should fail it), and run the test suite. See [docs/development.md](docs/development.md).

## License

[MIT](LICENSE). Third-party components and their licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Blender, Bonsai and IfcOpenShell are separate projects under their own licences (GPL/LGPL) and are not included.
