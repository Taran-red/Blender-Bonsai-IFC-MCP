# Blender MCP with skills

An MCP server that lets an AI agent (Claude, or any MCP client) build, edit and check **IFC building models** and
bring **STEP CAD parts** into them, using headless **Blender + Bonsai**. The agent doesn't drive Blender
step by step. It writes a *job* (a JSON description of what to build and how to prove it), and the server:

1. checks the job before anything runs, including every IfcOpenShell call's name and arguments;
2. builds it in a headless Blender process;
3. **verifies the result in a separate, fresh Blender process** against the checks the job declared;
4. returns evidence: pass/fail per check, measured numbers, preview images, and the files.

The server also ships **skills**: a main skill on how to write, run and fix jobs, and 13 IFC reference skills
(profiles, materials, geometry, MEP, relationships...). It serves them to the agent over MCP, so every client
gets them, including ones that can't read files from disk.

> Status: works and is tested on Windows 11 with Blender 5.2 LTS and Bonsai 0.9. Other operating systems aren't
> supported yet (see [Where it stops](#where-it-works-and-where-it-stops)).

---

## Why it handles harder tasks than a typical Blender MCP

Most Blender MCP servers forward code or commands to a running Blender window and report what the script printed.
That's flexible, but the agent can't tell a model that *looks* finished from one that is *right*, and a mistake
in step 3 of 20 surfaces only at the end, if ever. This server is built around proving the result:

| | Typical Blender MCP | Blender MCP with skills |
|---|---|---|
| What the agent sends | Python or commands, one at a time | A whole job: parameters, features (with loops for repeated elements), outputs, and the checks that prove it |
| Before running | Nothing | Schema check, cross-field rules, and every IfcOpenShell call checked against the installed version, with suggestions |
| Who says it worked | The script's output | A **fresh Blender process** re-opens the saved file and measures it |
| Checks available | None built in | Element counts, properties, sizes and positions, exact STEP geometry match, clashes, IDS, quantities, drawings read back, schema validity, "nothing else was deleted" |
| Failure | A traceback | Which check failed, with the numbers (e.g. "min corner 60 mm off"), and the skills to read |
| Re-running | Starts over | Same job = cached result; a changed job gets a new id; attempts and host faults are bounded |
| Your files | Often edited in place | Inputs are copied and hashed; results are published atomically to `runs/<job_id>/verified/` |
| Knowledge | Whatever the model remembers (often old API names) | Skills served by the server, each checked against the installed IfcOpenShell and annotated where they differ |
| Speed | Depends on the open session | Blender kept started in advance: ~3–10 s per job after the first (~15 s) |

What that buys in practice (every item is a job that ran and passed verification, see
[docs/capabilities.md](docs/capabilities.md)):

- A **house shell from 4 parameters**: 4 walls, 2 slabs, a door and 2 windows. Net wall area after the door is
  checked to the m² (24.0 gross, 21.9 net).
- **Editing a model made by another tool** (IFC2X3, metres, with 5 schema errors of its own): adding a window,
  tagging elements, taking 143 quantities. The edit is judged only on the errors *it* adds, and every original
  element must survive.
- An **8-part pump skid from a STEP assembly**: parts matched to their STEP solids by volume and size (within
  0.05 %), inch and mm units converted, a flange rotated onto a nozzle and proven to sit on it.
- **Plans, elevations and sections** (SVG, PNG and PDF, at scale). The checker reads them back: every cut wall sits
  where the model puts it (0 mm off), and room areas printed equal the modelled footprints. A deliberately
  tampered drawing set failed on all 4 faults.
- **Clash detection** with a BCF file for BIM tools, and **STEP export** read back by a separate CAD kernel
  (0.0 % volume error).
- A **typed steel column** (HEA 200, S355 material profile set) written purely from a reference skill, using
  low-level IfcOpenShell calls.

The checks also catch the agent's own mistakes. Real examples from testing: a part flipped the wrong way (same
size, wrong corner), a profile 1000× too small because of a unit mix-up, a selector with an unquoted name, and an
elevation labelled with the wrong compass direction.

## Where it works, and where it stops

**Reliable (one-step operations, verified many times):** new IFC projects with storeys; straight walls with
alignment; slabs from any outline; openings with doors and windows (also in other tools' walls); STEP parts and
assemblies (exact geometry in IFC4, faceted otherwise); placement by parameters and rotations; property sets;
quantities; clash checks; drawings; STEP export; edits to existing IFC2X3 and IFC4 files.

**Works with care (low-level `api` features plus reference skills):** anything `ifcopenshell.api` can do in one
call per step: columns, beams and members from profiles, materials and material sets, element types, MEP systems,
relationships, classifications. The agent writes one feature per call. The server checks names and arguments
before running, and verification proves the result, but each new kind of element needs its own checks.
Proven so far: a typed steel column.

**Not supported (yet):**
- Curved walls, stairs, pitched roofs and ramps as one-step operations (possible only through `api` calls, untested).
- Conditions inside a job (if/else). Loops are supported (`repeat`, and `grid` for column grids), up to **5,000
  features after expansion**; a job that size hasn't been timed in Blender yet (see the next points).
- General Blender work (rendering, materials for visualisation, animation, sculpting). This is an IFC/BIM tool.
- Watching the model being built live in an open Blender window.
- Drawing dimensions, door swings and title-block templates. The model's TrueNorth is ignored (+Y is north).
- Very large models: the largest tested is a small two-storey office. Expect each check to take longer on big ones,
  and expect a loop that expands to thousands of features to make a long run.
- Faceted (triangulated) parts make large STEP exports (a filleted tank: ~30 MB).
- Windows only for now: Blender and browser paths, process handling and the stdio fix are Windows-specific.

## Requirements

- Windows 10 or 11
- [Blender 5.2 LTS](https://www.blender.org/download/)
- The **Bonsai** extension (installed from Blender's *Get Extensions*)
- Python **3.12** (the easiest way is [uv](https://docs.astral.sh/uv/))
- Microsoft Edge or Google Chrome (only for rendering drawings to PNG/PDF; Edge ships with Windows)
- About 2 GB of disk space and 1 GB of free RAM while jobs run

## Installation

### For people

1. **Install Blender 5.2 LTS** to its default folder (`C:\Program Files\Blender Foundation\Blender 5.2\`).
2. **Install Bonsai**: open Blender → *Edit → Preferences → Get Extensions* → allow online access → search
   **Bonsai** → *Install*. Close Blender.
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
Or copy [`.mcp.json.example`](.mcp.json.example) to `.mcp.json` in the repo and fix the paths: it then works for
Claude Code opened in this folder.

**Claude Desktop**: *Settings → Developer → Edit Config*, add this to `claude_desktop_config.json`, then restart
Claude Desktop:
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

> Put the pump skid from `skid.step` on the ground floor at (4000, 2500) and check it doesn't clash with anything.

The agent calls `check_job`, then `run_job`, looks at the preview and reports which checks passed, with the path
of the verified model. Results go to `runs/<job_id>/verified/`; your input files are never changed.

More in [docs/usage.md](docs/usage.md). The job format is documented in the main skill:
[blender_mcp/skills/blender-mcp/SKILL.md](blender_mcp/skills/blender-mcp/SKILL.md).

### Tools

| Tool | What it does |
|---|---|
| `get_skill` | Lists the skills, or returns one (`get_skill("blender-mcp")` is the main skill) |
| `blender_environment` | Preflight: Blender, Bonsai, IfcOpenShell and STEP support, warm Blender processes, drawing renderer |
| `check_job` | Validates a job without running it (and says how many features its loops expand to) |
| `run_job` | Runs a job: build, verify in a fresh process, publish; can return the preview images |
| `job_status` | State and evidence of an earlier job |
| `query_ifc` | Reads an IFC file: elements by selector, with their properties |

### Skills

| Skill | Covers |
|---|---|
| `blender-mcp` | The main skill: job format, units, operations, checks, the run–read–fix loop, reporting |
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

The reference skills' examples are Python for IfcOpenShell 0.8. When one is served, it comes with a note on
writing its examples as job features, and a list of any calls in it that don't exist in your installed version.

## Documentation

- [docs/installation.md](docs/installation.md): detailed setup, configuration and troubleshooting
- [docs/usage.md](docs/usage.md): workflow, writing jobs, outputs, reading results
- [docs/capabilities.md](docs/capabilities.md): every verified test job, and what the checks caught
- [docs/how-it-works.md](docs/how-it-works.md): architecture, verification, warm Blender, skills
- [docs/development.md](docs/development.md): tests, project layout, regenerating the API list, contributing
- [AGENTS.md](AGENTS.md): setup steps for AI agents

## License

[MIT](LICENSE). Third-party components and their licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Blender, Bonsai and IfcOpenShell are separate projects under their own licences (GPL/LGPL) and are not included.
