"""Presentation renders of verified models, one at a time in a background Blender of their own.

They are no part of a job: nothing waits for them and no check depends on them. Made for a laptop without a graphics
card: low priority, a quarter of the processor's threads, a time limit. Calling render() again follows the picture."""
import json
import os
import subprocess
import time
from pathlib import Path

from . import state
from .host import NO_WINDOW, blender_command
from .state import LABEL, ROOT, read, safe

LOW_PRIORITY = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
VIEWS = ("front_right", "front_left", "back_right", "back_left")
QUALITY = {"draft": {"size": [960, 540], "samples": 16, "time_limit_s": 60},
           "good": {"size": [1600, 900], "samples": 64, "time_limit_s": 240}}
LOST_AFTER_S = 1200  # loading and rendering never take this long: the process id belongs to something else by now


def alive(pid: int) -> bool:
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    handle, code = ctypes.c_void_p(handle), ctypes.c_ulong()
    try:
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def _look(folder: Path) -> dict:
    """What became of the render in this folder."""
    if (folder / "result.json").is_file():
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        ok = result.pop("ok") and (folder / "picture.png").is_file()
        return {"status": "finished", "picture": str(folder / "picture.png"), **result} if ok else {"status": "failed", **result}
    try:
        started = json.loads((folder / "started.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "failed", "detail": "it never started"}
    age = time.time() - started["at"]
    if age < LOST_AFTER_S and alive(started["pid"]):
        return {"status": "running", "seconds_so_far": round(age)}
    log = folder / "render.log"
    tail = log.read_text(encoding="utf-8", errors="replace")[-600:] if log.is_file() else ""
    return {"status": "failed", "detail": f"Blender ended without a picture. {tail}".strip()}


def render(job_id: str, view: str = "front_right", quality: str = "draft") -> dict:
    """Start the picture, or say how it stands. A failure is reported once; the next call tries again."""
    if view not in VIEWS:
        raise ValueError(f"view must be one of {list(VIEWS)}")
    if quality not in QUALITY:
        raise ValueError(f"quality must be one of {list(QUALITY)}")
    if not LABEL.match(job_id) or not (state.RUNS / job_id / "verified" / "job.json").is_file():
        raise ValueError(f"no verified result for job '{job_id}'")
    home = safe(state.RUNS / job_id)
    folder = home / "renders" / f"{view}-{quality}"
    if folder.is_dir() and not (folder / "reported").exists():
        found = _look(folder)
        if found["status"] == "failed":
            (folder / "reported").touch()
        return {"job_id": job_id, "view": view, "quality": quality, **found}
    for other in state.RUNS.glob("*/renders/*/started.json"):
        if _look(other.parent)["status"] == "running":
            return {"status": "busy", "detail": f"one render at a time: {other.parents[2].name} ({other.parent.name}) is "
                                                "still running; ask again when it has finished"}
    folder.mkdir(parents=True, exist_ok=True)
    for old in ("result.json", "picture.png", "started.json", "reported"):
        (folder / old).unlink(missing_ok=True)
    model = home / "verified" / read(home / "verified" / "job.json")["outputs"]["model"]
    threads = max(1, (os.cpu_count() or 1) // 4)
    (folder / "settings.json").write_text(json.dumps({"model": str(model), "view": view, "threads": threads, **QUALITY[quality]}),
                                          encoding="utf-8")
    with (folder / "render.log").open("wb") as log:
        proc = subprocess.Popen(blender_command(ROOT / "blender" / "present.py", folder), stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW | LOW_PRIORITY)
    (folder / "started.json").write_text(json.dumps({"pid": proc.pid, "at": time.time()}), encoding="utf-8")
    return {"job_id": job_id, "view": view, "quality": quality, "status": "running",
            "detail": "in the background; call again with the same values for the picture"}
