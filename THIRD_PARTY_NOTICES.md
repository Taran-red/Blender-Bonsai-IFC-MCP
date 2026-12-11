# Third-party notices

Blender MCP includes material from the following projects, each used under the MIT License. Their copyright notices
and the licence text are reproduced here as the licence requires.

## Job supervisor and job schema fields

`blender_mcp/state.py`, `blender_mcp/supervisor.py` and the job schema's field set are adapted from
[OmniSolidWorks-Skill](https://github.com/Haruhi764/OmniSolidWorks-Skill)
(`scripts/sw_supervisor_state.py`, `scripts/sw_supervisor.py`, `schemas/cad-job.schema.json`).

Copyright (c) 2026 Haruhi764

## IFC reference skills

The 13 `ifc-*` skills in `blender_mcp/skills/` are adapted from the
[Blender-Bonsai-ifcOpenshell-Sverchok-Claude-Skill-Package](https://github.com/OpenAEC-Foundation/Blender-Bonsai-ifcOpenshell-Sverchok-Claude-Skill-Package)
(commit dc56112, 2026-03-30). Changes: renamed (`ifcos-*` to `ifc-*`), cross-references updated, references to
skills not included replaced, author metadata removed from the front matter.

Copyright (c) 2026 OpenAEC Foundation

## MIT License (applies to both)

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## Runtime dependencies (not included)

Installed separately by the user: Blender (GPL), Bonsai and IfcOpenShell (GPL / LGPL), build123d (Apache-2.0),
OCP / OpenCASCADE (LGPL / Apache-2.0), the MCP Python SDK (MIT), jsonschema (MIT).
