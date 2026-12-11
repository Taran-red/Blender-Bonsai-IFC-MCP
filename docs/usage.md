# Using Blender MCP

## The loop

```
you ask → agent reads the main skill → writes a job → check_job → run_job → reads the result → fixes (new job_id) → reports
```

1. **Ask in plain words.** Give sizes, names and files. The agent is told not to guess dimensions: anything
   missing comes back as a short *To confirm* list.
2. **The agent writes a job**: a JSON file with `parameters`, `features` (what to build or change), `outputs`
   (model, quantities, drawings, STEP) and `validation` (what must be true).
3. **`check_job`** rejects malformed jobs before Blender starts: unknown fields, aliases used before they're
   defined, undeclared parameters, and IfcOpenShell calls that don't exist in the installed version.
4. **`run_job`** builds in a headless Blender, then a fresh Blender process re-opens the saved model and runs the
   checks. The result is `verified`, `failed` (with the failed checks and their numbers), `blocked` (Blender
   crashed or timed out twice), or `rejected` (the job itself is invalid).
5. **The agent looks at the preview** (`preview.png`, `preview_focus.png`, `drawings.png`), because a model can pass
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
- `wall`, `slab`, `opening` (with a door or window): one-step building elements.
- `insert_step`, `insert_assembly`: STEP parts and assemblies, with source properties.
- `place`, `pset`, `remove`: position, properties, deletion (deletions must be counted in `validation`).
- `api`: any single `ifcopenshell.api` call, for everything else. Read the matching reference skill first
  (`get_skill()` lists them).

### Values
Job numbers are millimetres. Any `*_mm` value can be a number, `{"param": "name"}`, `{"neg": ...}` or
`{"sum": [...]}`, so related parts move together when a parameter changes. Arguments to `api` calls are in SI
metres, written `{"mm": 3000}`. Raw IFC attributes (the `attributes` of `edit_*` calls) are in the model's own
unit, written `{"model_mm": 200}`.

### Checks (`validation`)
`expect_counts`, `expect_props`, `expect_bbox_mm` (size, and `min_mm` for position), `expect_quantities`,
`step_match` (inserted STEP solids against their source), `clash`, `ids` (an IDS file), `allow_removed`. Always
checked too: schema validity (edits are judged only on errors they add), every alias present, every original element
kept (edits), Bonsai loads every element, previews render and aren't blank. Outputs get their own checks:
quantities, STEP export (read back and compared), drawings (read back and measured).

## Outputs

Everything is published to `runs/<job_id>/verified/`:

| File | When |
|---|---|
| `<model>.ifc` | Always |
| `preview.png`, `preview_focus.png` | Always (whole model; the job's own elements) |
| `evidence.json` | Always: every check with its numbers |
| `quantities.csv` | `outputs.quantities` |
| `<name>.step` | `outputs.step` |
| `drawing-*.svg`, `drawings.png`, `drawings.pdf` | `outputs.drawings` |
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
- When a clash involves an existing element, ask for the BCF file instead of letting the agent move things.
