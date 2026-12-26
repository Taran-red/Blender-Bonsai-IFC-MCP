# Development

## Layout

| Path | What |
|---|---|
| `blender_mcp/mcp_server.py` | MCP tools and the server's start-up instructions |
| `blender_mcp/__main__.py` | Command line: `env`, `check`, `run`, `status` |
| `blender_mcp/schema.py` | Job validation beyond the JSON Schema |
| `blender_mcp/loops.py` | `repeat`/`grid` expansion and the safe expression parser (runs before validation and hashing) |
| `blender_mcp/supervisor.py`, `state.py` | Job states, staging, attempts, publishing |
| `blender_mcp/warm.py` | Blender processes started in advance |
| `blender_mcp/host.py` | Finding and probing Blender, Bonsai and the STEP reader |
| `blender_mcp/render.py` | Drawings to PNG/PDF through headless Edge/Chrome |
| `blender_mcp/renders.py`, `blender/present.py` | Presentation renders: the background process and its folder (`runs/<job_id>/renders/`), and the scene Blender renders. The tests start no Blender: after a change, make one `draft` by hand |
| `blender_mcp/dxf.py` | Drawings to DXF, with `ezdxf` (installed by build123d) and `shapely` (by IfcOpenShell) |
| `blender_mcp/skill_index.py` | Skill catalogue, served text, API checks |
| `blender_mcp/skills/` | The skills (`blender-mcp` is the main one) |
| `blender_mcp/data/ifcopenshell-api.json` | Every `ifcopenshell.api` function and argument in the supported Blender |
| `blender/` | Scripts that run inside Blender: `worker.py`, `verifier.py`, `elements.py`, `shapes.py` (stair, roof and curved wall geometry), `railings.py` (railing geometry), `ramps.py` (ramp geometry), `rampplan.py` (arrows up ramps on plans), `dormers.py` (dormer and roof window geometry) and `dormerparts.py` (writing them as IFC), `framing.py` (column and beam sections), `piping.py` (pipe sizes, routes and pieces) `pipesupport.py` (where supports go), `piperoute.py` (a way round what a run hits) and `pipework.py` (writing them as IFC), `pipeplan.py` (pipes above the cut, and where names go), `pipeviews.py` (which pipes an elevation or section shows), `isometric.py` (piping isometrics), `moves.py` (moving a wall of a finished building, and the list of changes), `wallparts.py` (moving part of a wall), `roomsize.py` (how far, for a size asked for), `bayroof.py` (the roof over a bay), `baygable.py` (a gable over a bay under a pitched roof), `storeys.py` (another storey on top), `takeout.py` (taking a wall out), `splitroom.py` (putting one in), `changeopening.py` (moving and resizing doors and windows), `framed.py` (stretching a framed shape), `equipment.py` (tanks, pumps and round parts on drawings), `beamplan.py` (beams above a plan's cut), `highwindows.py` (windows above it), `drawings.py`, `schedule.py` (door and window schedule and tags), `dimensions.py` (what to dimension, and drawing it), `angled.py` (rows beside slanting and curved walls, radii), `rooms.py` (rooms from the cut walls, their clear sizes and the doors between them), `paper.py` (sheet sizes and scales), `standby.py`, `probe.py`, `api_manifest.py` |
| `blender/drawcheck.py` | The verifier's own drawing geometry (compass names, north arrow, door swing arcs, true cuts, dimensions, rooms, sheets, title block), kept apart from `drawings.py` and `dimensions.py` so the check doesn't repeat the generator's mistakes |
| `blender/elementcheck.py`, `blender/dormercheck.py`, `blender/railcheck.py`, `blender/framecheck.py`, `blender/stepexportcheck.py`, `blender/pipecheck.py`, `blender/pipeplancheck.py`, `blender/isocheck.py`, `blender/schedulecheck.py`, `blender/dxfcheck.py`, `blender/movecheck.py`, `blender/partcheck.py`, `blender/sizecheck.py`, `blender/bayroofcheck.py`, `blender/baygablecheck.py`, `blender/storeycheck.py`, `blender/takeoutcheck.py`, `blender/splitcheck.py`, `blender/changeopeningcheck.py`, `blender/rampcheck.py`, `blender/layoutcheck.py` | The verifier's own measuring of stairs, ramps, roofs, dormers and curved walls, of railings, of columns and beams, of pipe runs and clearances, its reading of the schedule and tags and of the DXF files, of where everything belongs after a wall has moved, and the layout check. Plain numpy; they share no code with the files that build these |
| `blender_mcp/system.py` | What differs between Windows, macOS and Linux: paths, locks, links, crashes and processes. Nothing else may call a system's own functions |
| `sidecar/` | STEP reading, placing exact parts in exports, and checking (runs in the server's Python) |
| `schemas/job.schema.json` | The job format |
| `jobs/examples/`, `jobs/samples/` | Jobs used as tests and examples |
| `samples/` | Sample IFC and STEP files, and the scripts that generate them |
| `tests/` | pytest suite |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```
The suite (about 1,005 tests, and 1,295 that also run in or need Blender's Python) needs no Blender for most tests: supervisor states run against fake workers, and warm
processes against a fake standby. `tests/test_mcp_stdio.py` starts the real server over stdio and calls tools,
including one that loads IfcOpenShell, as MCP clients do. `tests/test_drawings_ifc.py` draws real models and measures
them with the verifier's code, and `tests/test_elements_ifc.py` and `tests/test_shapes_ifc.py` do the same for stairs, roofs, curved walls and slab openings (`tests/test_measured_ifc.py` tests the measuring itself). All
three need IfcOpenShell 0.9 (the version Bonsai ships) and are skipped on 0.8. Run them in Blender's own Python with
pytest on its path (`pip install --target <folder> pytest`), e.g. `blender -b --factory-startup --python-exit-code 1
--python <script that adds that folder to sys.path and calls pytest.main(["tests/test_drawings_ifc.py", "tests/test_elements_ifc.py", "tests/test_shapes_ifc.py", "tests/test_measured_ifc.py"])>`.

End-to-end checks with Blender: run the example jobs, e.g.
```powershell
foreach ($j in Get-ChildItem jobs\examples\demo-*.json) { .venv\Scripts\python.exe -m blender_mcp run $j.FullName }
```
`demo-bracket-r1` is expected to fail (it demonstrates a clash); the others end `verified`. Change the `job_id` (or
delete `runs\<job_id>`) to force a re-run.

## After a Blender or Bonsai update
Regenerate the API list so `check_job` and the skill notes match the new IfcOpenShell:
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b --factory-startup --python-exit-code 1 --python blender\api_manifest.py -- blender_mcp\data\ifcopenshell-api.json
.venv\Scripts\python.exe -m pytest -q
```

## Adding a skill
Create `blender_mcp/skills/<name>/SKILL.md` with front matter (`name`, `description`) and optional
`references/*.md`. It appears in `get_skill()` at once. Skills whose name isn't `blender-mcp` are treated as API
references: their Python code blocks are checked against the API list when served.

## Adding a job operation or check
Operations live in `blender/worker.py` (and `blender/elements.py` for building elements), checks in
`blender/verifier.py`. Add the fields to `schemas/job.schema.json`, any cross-field rule to `blender_mcp/schema.py`,
an example job under `jobs/examples/`, and document the operation in the main skill so agents can use it.

## What to build next
[implementation.md](../implementation.md) lists the open limits in order and the loop for working through them. Every change
updates it: finished items move to *Done*, and new limits are added.

## Contributing
Issues and pull requests are welcome. Please include a job that demonstrates the change (and, for a new check, a job
that should fail it), and run the test suite. By contributing you agree that your contribution is licensed under the
MIT License.
