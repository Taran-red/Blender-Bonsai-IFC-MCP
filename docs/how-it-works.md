# How it works

```
MCP client ──stdio──► MCP server (Python 3.12)
                        │ check_job: JSON Schema + loop expansion + cross-field rules + IfcOpenShell API list
                        ▼
                      Supervisor ── stages inputs (copied, SHA-256) into runs/<job_id>/partial/attempt-N/
                        │  ├─ STEP reader (same Python: build123d/OpenCASCADE + IfcOpenShell 0.8) → exact geometry + facts
                        │  ├─ Worker: headless Blender + Bonsai builds the model (IfcOpenShell 0.9)
                        │  ├─ Drawings rendered by headless Edge/Chrome (if asked)
                        │  └─ Verifier: a *fresh* headless Blender re-opens the saved files and runs every check
                        ▼
                      runs/<job_id>/verified/  (published atomically only if every check passed)
```

## Jobs instead of commands
The agent describes the whole result and how to prove it in one JSON job. That gives each run a fixed input that can
be validated before it runs, hashed and cached, replayed, and compared with the next revision. Loops (`repeat`,
`grid`) are a writing aid only: `blender_mcp/loops.py` expands them into ordinary features first, with a small
arithmetic parser of its own (never `eval`), and the expanded job is what gets validated, hashed, built and
verified. The worker and verifier never see a loop. A changed job must get
a new `job_id`; the same id with different content is refused, so evidence always matches the job it came from.

## The supervisor
Each job moves through `queued → preflight → running → checkpointed → verified`, or ends `failed`, `blocked`,
`retryable` or `rejected`. Inputs are pinned by SHA-256 and copied into the attempt folder. A job is tried at most
3 times; after two host faults (crash, timeout) it stops as `blocked`. Every Blender process prints heartbeat
lines, has a hard timeout, and is killed if it overruns. An unchanged job returns the cached
result; a failed job runs again only if the engine code changed since.

## Fresh-process verification
The worker never grades itself. The verifier is a separate Blender process that opens only the published files and
measures them: element counts and properties, bounding boxes, exact face types and volumes against the STEP source,
clashes (triangle BVH), IDS requirements, quantities, the exported STEP file (read back by OpenCASCADE), the drawings
(SVGs parsed and compared with the model's geometry at the stated scale; elevation names and the north arrow worked
out again from the model's TrueNorth; each swing door's arc looked for at its own hinge; every dimension's number, ends
and visibility checked, and that it doesn't run hidden along another line; beside a curved wall the length round its face, the arc sign, and a radius whose line points at the centre; the rooms found again from the cut walls, each arm measured both ways, and the doors between them placed; the paper's size, in the PDF
too, with nothing outside the frame or over the title block), by `blender/drawcheck.py`,
which shares no code with the drawing generator), the DXF of each sheet (its raw codes read without a DXF library, then places, sizes, words and layers compared with the sheet, and with how it looks
when rendered: nothing missing and nothing hidden drawn, in `blender/dxfcheck.py`), swing doors in the model (operation type, host wall, side and
hinge), the door and window schedule (sheet, CSV and tags against the doors and windows as measured, in
`blender/schedulecheck.py`), columns and beams, level or sloping (place, slope, length, end cuts and cross-section against its own table of published sections, in
`blender/framecheck.py`), moved walls (from the opened model alone it works out where every corner of the building has to be after the move, and compares
that with the finished model, both ways: roofs by their pitch, eaves, outline and joints; nothing may run into a changed element that didn't before, and `changes.csv` is
measured again; in `blender/movecheck.py`, and for a part of a wall, with its end walls and the bay in rooms and floors, in `blender/partcheck.py`; a room size asked for is measured with sight lines through the finished model, in `blender/sizecheck.py`; the roof over a bay is measured in `blender/bayroofcheck.py`, a gable that runs into a pitched roof in `blender/baygablecheck.py`, from the old roof's own planes), a new storey (its height worked out again from the walls and floors below, a twin for every wall, floor, room, window and inner door, and the roof that much higher, in `blender/storeycheck.py`), a wall taken out (which rooms could be seen on each side of it in the old model, and that they are one room now with nothing else changed, in `blender/takeoutcheck.py`), a wall put in (it ends at walls on both sides, clear width, and both rooms with the ground under it are the old one, in `blender/splitcheck.py`), a door or window changed (it and its hole where the job says, right through the wall and clear of everything, opening the same way, in `blender/changeopeningcheck.py`; the same file looks in every job for doors and windows that don't stand in their hole), pipe runs (each piece's open ends, sizes, bends, reducers, valves, wall holes and supports, how they meet each other and the equipment's nozzles, and
the pipe list, in `blender/pipecheck.py`; on plans, the dashed outlines of pipes and beams above the cut and the names of pipes and valves and the heights of level pipe (measured again from the pipes' own open ends), on elevations and sections compared with a picture the verifier paints itself of what is in front, in `blender/pipeplancheck.py`; on plans, windows above the cut, each with a gap where its wall is solid at the cut and open at the window's height, in `blender/highcheck.py`; on plans, elevations and sections, what is cut of equipment left unfilled and round faces without lines between their flat strips, in `blender/equipmentcheck.py`; the names of equipment against what that picture shows of it, and the equipment list against the measured model, in `blender/equipnamecheck.py`; on isometrics, every joint, direction, length, height, end, support and quantity against the measured solids, and nothing covered or invisible, in `blender/isocheck.py`; a run that hits something fails here, and the way round that comes with it is the worker's suggestion (`blender/piperoute.py`), which only counts once a next run has passed), ramps (their surface sampled all over, what the top leads to, and the arrows on the plans, in `blender/rampcheck.py`), dormers and roof windows (one layer of roof everywhere, closed sides, the window's place and a hole no larger than needed, in `blender/dormercheck.py`), stairs, railings, roofs and curved walls (rays through the finished mesh, in `blender/elementcheck.py` and
`blender/railcheck.py`, which share no code with the geometry generators `blender/shapes.py` and `blender/railings.py`), the layout (what touches what, and where each part sits relative to its storey
and the building), schema validity, and whether Bonsai can load every element. It also renders previews and fails if they are
blank. Findings that may be intended (a floating part, a steep stair) are warnings: the job still passes, `run_job` lists
them, and layout findings are red in the previews.

## Warm Blender
Starting Blender and enabling Bonsai takes 6–12 s; the actual work in a job is usually 1–3 s. The server therefore
keeps two Blender processes started in advance, Bonsai enabled, each waiting to run exactly *one* script and exit. Every
step is still a fresh process; only the start-up happens earlier. Idle processes are closed after 10 minutes, and they
exit by themselves if the server goes away. `BLENDER_MCP_WARM=0` turns this off.

## Skills and the API check
Skills live in `blender_mcp/skills/<name>/SKILL.md` (+ `references/`) and are served by `get_skill`, so the agent gets
them through MCP whatever client it runs in. The server's start-up instructions tell the agent to read the main skill
before its first job and the matching reference skill before an `api` feature.

`blender_mcp/data/ifcopenshell-api.json` lists every `ifcopenshell.api` function and argument in the installed
Blender (written by `blender/api_manifest.py`). It is used twice:
- when a reference skill is served, its Python code blocks are parsed and every call that doesn't exist (or uses
  an argument that doesn't) is listed in a note on top, with the replacement where known;
- `check_job` checks every `api` feature: unknown names (with close matches), unknown or missing arguments, and
  lengths written in the wrong unit form. A run that fails inside an API call names the skills to read.

## Two IfcOpenShell versions
Blender's Bonsai ships IfcOpenShell 0.9, which removed the function that turns an OpenCASCADE solid into IFC geometry.
STEP files are therefore read in the server's own Python environment (IfcOpenShell 0.8 + build123d), which writes
exact `IfcAdvancedBrep` geometry plus measured facts; the Blender worker copies it into the model. Faceted geometry is
used where exact isn't possible (always in IFC2X3, and for surfaces such as tori).

A STEP export doesn't have to live with those triangles. The worker lists the parts that are still like their STEP solid and writes the rest; then
`sidecar/place_step.py` adds the solids themselves from the job's own STEP files, moved to their places. The verifier works out for itself which parts
had to be exact, and compares every part's volume, size, place and middle with the model (`blender/stepexportcheck.py`).

## Windows stdio detail
On Windows, while the MCP reader thread waits on stdin, a DLL loading for the first time (numpy, OpenCASCADE) can
block on the same handle until the client sends another line, which it never does while it waits for the reply. The
server reads MCP from a duplicate of stdin and points standard input at `NUL` before it starts
(`mcp_server.detach_stdin`).
