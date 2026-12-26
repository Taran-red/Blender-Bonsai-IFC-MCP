"""Warm standby: a Blender process that starts and enables Bonsai ahead of time, then runs exactly one script and exits.

Starting Blender with Bonsai costs ~8 s on the reference PC (Bonsai's enable ~6 s, Blender ~2.6 s), twice per job.
The supervisor starts standbys early (while it stages inputs, or while the worker runs) and hands each one a single
request on stdin: {"script", "args", "log"}. The process then sends its output to the job's log, sets sys.argv as
`blender -b --python <script> -- <args>` would, and runs the script as __main__. Its exit code is the script's
(an uncaught exception exits 1 through --python-exit-code). It never runs a second script, so every worker and
verifier is still a fresh process; only Blender and Bonsai are loaded before the request. Apart from the host probe
(blender/probe.py, run once at start so its result is ready), none of blender-mcp's own modules are imported here, so
engine edits are always picked up.

stdin closed without a request (the supervisor went away, or it retired this standby) -> exit 0, having done nothing.
"""
import importlib.util
import json
import os
import runpy
import sys

import addon_utils

# As in common.enable_bonsai: a failure here must not remove the packages that other Blenders are using.
there = all(importlib.util.find_spec(name) for name in ("ifcopenshell", "lxml", "shapely"))
if not addon_utils.enable("bl_ext.blender_org.bonsai", default_set=True, persistent=False, refresh_handled=there):
    print("BLENDER_MCP_STANDBY_FAILED bonsai", flush=True)
    raise SystemExit(4)
import ifcopenshell  # noqa: E402,F401  (already loaded by Bonsai; named so a broken install fails here)

# The host probe, run in this process: its BLENDER_MCP_HOST line in the boot log answers the supervisor's preflight
# without spending a process on it (this process just proved Blender + Bonsai + IfcOpenShell start).
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe.py"), run_name="__main__")
print("BLENDER_MCP_STANDBY_READY", flush=True)
line = sys.stdin.readline()
if not line.strip():
    raise SystemExit(0)
request = json.loads(line)
sys.stdin.close()  # the job must not read the supervisor's pipe (cold runs get DEVNULL)

sys.stdout.flush()
sys.stderr.flush()
log = os.open(request["log"], os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0))
os.dup2(log, 1)
os.dup2(log, 2)
os.close(log)

argv0 = sys.argv[:sys.argv.index("--python")] if "--python" in sys.argv else sys.argv[:1]
sys.argv = [*argv0, "--python", request["script"], "--", *request["args"]]
runpy.run_path(request["script"], run_name="__main__")
