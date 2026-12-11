"""Locating and probing the host: headless Blender with Bonsai, plus the STEP sidecar."""
import json
import os
import subprocess
import time
import sys
from pathlib import Path

from .state import ROOT

DEFAULT_BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def blender_exe() -> Path:
    return Path(os.environ.get("BLENDER_MCP_BLENDER", DEFAULT_BLENDER))


def blender_command(script: Path, *args) -> list[str]:
    # Not --factory-startup: that would hide the user's installed Bonsai extension.
    return [str(blender_exe()), "-b", "--python-exit-code", "1", "--python", str(script), "--", *map(str, args)]


def probe(timeout=90) -> dict:
    exe = blender_exe()
    if not exe.is_file():
        return {"status": "BLOCKED", "error": f"Blender not found at {exe}; set BLENDER_MCP_BLENDER"}
    from . import warm
    pool = warm.pool()
    host = pool.host() if pool else None
    if host is not None:  # printed by a warm standby while it started: same script, same checks, no extra process
        host["blender_exe"] = str(exe)
        host["warm_start"] = True
        return host
    try:
        run = subprocess.run(blender_command(ROOT / "blender" / "probe.py"), capture_output=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"status": "BLOCKED", "error": f"Blender probe timed out after {timeout}s"}
    warm_start = False
    stdout = run.stdout
    for line in stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("BLENDER_MCP_HOST "):
            host = json.loads(line[len("BLENDER_MCP_HOST "):])
            host["blender_exe"] = str(exe)
            host["warm_start"] = warm_start
            return host
    return {"status": "BLOCKED", "error": "probe printed nothing", "output": stdout.decode("utf-8", "replace")[-400:]}


def sidecar_info() -> dict:
    try:
        import build123d
        import ifcopenshell
        import ifcopenshell.geom
        return {"python": sys.version.split()[0], "ifcopenshell": ifcopenshell.version, "build123d": build123d.__version__,
                "serialise": hasattr(ifcopenshell.geom, "serialise")}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def environment() -> dict:
    host = probe()
    side = sidecar_info()
    ok = host.get("status") == "PASS" and side.get("serialise") is True
    from .render import browser_exe
    browser = browser_exe()
    from . import warm
    p = warm.pool()
    return {"status": "PASS" if ok else "BLOCKED", "host": host, "step_sidecar": side,
            "warm_standbys": p.status() if p else "off (BLENDER_MCP_WARM=0)",
            "drawings_renderer": str(browser) if browser else "none: outputs.drawings will fail (install Edge or Chrome, or set BLENDER_MCP_BROWSER)"}
