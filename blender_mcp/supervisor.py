"""Supervise one job: validate → pin inputs → stage → STEP sidecar → Blender worker → fresh-process verifier → publish.

Keeps a state machine (queued → preflight → running → checkpointed → verified, or
blocked / failed / retryable), `partial/attempt-N` staging with hashed inputs, atomic publication to `verified/`,
cache hits on an unchanged job, at most 3 attempts, a circuit breaker after 2 host faults, heartbeat lines and hard
timeouts. The host is a headless Blender process this supervisor starts and may kill, so there is no shared
session to protect; STEP inputs go through the sidecar; verification runs as its own process.
"""
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import host as hostmod
from . import render, skill_index
from . import system, warm
from .schema import prepare
from . import state as _state
from .state import ROOT, atomic, classify, digest, exclusive, read, refresh, safe, sha, shorten, snapshot

HARD_TIMEOUT = 600
SIDECAR_TIMEOUT = 300
QUIET_WARNING = 90
MAX_ATTEMPTS = 3
START_TRIES, START_WAIT = 3, 10  # when the PC refuses to start another program: it may only be short of memory for a moment
HOST_FAULT_LIMIT = 2
EXT = {"ifc": ".ifc", "step": ".step", "ids": ".ids"}
ACCEPT_EXT = {"ifc": {".ifc"}, "step": {".step", ".stp"}, "ids": {".ids", ".xml"}}
ENGINE = ["blender/worker.py", "blender/verifier.py", "blender/common.py", "blender/elements.py", "sidecar/step_to_ifc.py",
          "sidecar/check_step.py", "sidecar/place_step.py", "blender/stepparts.py", "blender/stepexportcheck.py", "blender/drawings.py", "blender/drawcheck.py", "blender_mcp/render.py", "blender_mcp/system.py",
          "blender/standby.py", "blender/layoutcheck.py", "blender/shapes.py",
          "blender/elementcheck.py", "blender/dormers.py", "blender/dormerparts.py", "blender/dormercheck.py", "blender/dimensions.py", "blender/paper.py", "blender/rooms.py", "blender/angled.py",
          "blender/railings.py", "blender/railcheck.py", "blender/ramps.py", "blender/rampcheck.py", "blender/rampplan.py", "blender/schedule.py", "blender/schedulecheck.py",
          "blender/framing.py", "blender/framecheck.py",
          "blender/piping.py", "blender/piperoute.py", "blender/pipesupport.py", "blender/pipework.py", "blender/pipecheck.py",
          "blender/pipeplan.py", "blender/pipeviews.py", "blender/pipeplancheck.py", "blender/isometric.py", "blender/isocheck.py",
          "blender/moves.py", "blender/wallparts.py", "blender/roomsize.py", "blender/sizecheck.py", "blender/bayroof.py", "blender/baygable.py", "blender/baygablecheck.py", "blender/takeout.py", "blender/takeoutcheck.py", "blender/splitroom.py", "blender/splitcheck.py", "blender/changeopening.py", "blender/framed.py", "blender/changeopeningcheck.py", "blender/storeys.py", "blender/storeycheck.py", "blender/bayroofcheck.py", "blender/partcheck.py", "blender/movecheck.py", "blender/equipment.py", "blender/equipmentcheck.py", "blender/equipnames.py", "blender/equipnamecheck.py", "blender/beamplan.py", "blender/highwindows.py", "blender/highcheck.py", "blender_mcp/dxf.py", "blender/dxfcheck.py"]


class Rejected(ValueError):
    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = problems


def job_dir(job_id: str) -> Path:
    return safe(_state.RUNS / job_id)


def resolve_dependencies(job: dict) -> tuple[dict, dict]:
    """Return (pinned job, {name: source path}). Pins sha256 for every dependency; rejects mismatches."""
    pinned = json.loads(json.dumps(job))
    sources, problems = {}, []
    for name, dep in pinned["dependencies"].items():
        if "job" in dep:
            prior = _state.RUNS / dep["job"]
            state_path = prior / "job_state.json"
            if not state_path.is_file() or read(state_path).get("status") != "verified":
                problems.append(f"dependency '{name}': job '{dep['job']}' has no verified result")
                continue
            prior_job = read(prior / "verified" / "job.json")
            src = prior / "verified" / prior_job["outputs"]["model"]
        else:
            src = Path(dep["path"]).expanduser()
            if not src.is_absolute():
                problems.append(f"dependency '{name}': path must be absolute")
                continue
        if not src.is_file():
            problems.append(f"dependency '{name}': file not found: {src}")
            continue
        if src.suffix.lower() not in ACCEPT_EXT[dep["kind"]]:
            problems.append(f"dependency '{name}': a '{dep['kind']}' dependency needs one of {sorted(ACCEPT_EXT[dep['kind']])}")
            continue
        actual = sha(src)
        if dep.get("sha256") and dep["sha256"] != actual:
            problems.append(f"dependency '{name}': sha256 does not match the file on disk (file changed since the job was written)")
            continue
        dep["sha256"] = actual
        sources[name] = src
    if problems:
        raise Rejected(problems)
    return pinned, sources


class NotStarted(Exception):
    """The PC would not start Blender."""


def start(cmd, log: Path, stream):
    for left in reversed(range(START_TRIES)):
        try:
            return warm.launch(cmd, log, stream)
        except OSError as exc:
            if not left:
                raise NotStarted(f"This PC could not start Blender: {exc}. Most often too little memory is free. Close other programs (large models need "
                                 "several GB), then run the same job again.") from exc
        time.sleep(START_WAIT)


def bounded(cmd, log: Path, timeout: int, progress) -> tuple[int, bool]:
    """Run our own subprocess with a hard timeout, relaying BLENDER_MCP_PROGRESS heartbeats. Returns (exit code, timed_out)."""
    deadline = time.monotonic() + timeout
    last = time.monotonic()
    warned = False
    with log.open("xb") as stream, log.open("rb") as reader:
        # cold: stdin=DEVNULL (under MCP our stdin is the protocol pipe); warm: a standby that closed its stdin pipe
        proc, warm_start = start(cmd, log, stream)
        progress(worker_pid=proc.pid, **{f"warm_{log.stem}": warm_start})
        try:
            while proc.poll() is None:
                pos = reader.tell()
                raw = reader.readline()
                if raw.endswith(b"\n"):
                    fields = raw.decode("utf-8", "replace").strip().split("\t")
                    if len(fields) == 4 and fields[0] == "BLENDER_MCP_PROGRESS":
                        last, warned = time.monotonic(), False
                        progress(stage=shorten(fields[2], 120), call=shorten(fields[3], 120), heartbeat=fields[1])
                else:
                    reader.seek(pos)
                    time.sleep(0.2)
                if not warned and time.monotonic() - last >= QUIET_WARNING:
                    warned = True
                    progress(observation=f"{QUIET_WARNING}s without a progress line")
                if time.monotonic() >= deadline:
                    proc.kill()
                    proc.wait(timeout=10)
                    return proc.returncode, True
            return proc.returncode, False
        finally:
            if proc.poll() is None:  # our own helper process only
                proc.kill()
                proc.wait(timeout=10)


def log_tail(path: Path, lines=25) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    keep = [l for l in text if not l.startswith("BLENDER_MCP_PROGRESS")]
    return shorten("\n".join(keep[-lines:]), 1500)


def stage_inputs(folder: Path, job: dict, sources: dict, progress) -> None:
    inputs = folder / "inputs"
    inputs.mkdir(parents=True)
    atomic(folder / "job.json", job)
    for name, src in sources.items():
        dep = job["dependencies"][name]
        target = safe(inputs / f"{name}{EXT[dep['kind']]}", folder)
        shutil.copyfile(src, target)
        if sha(target) != dep["sha256"]:
            raise ValueError(f"staged copy of '{name}' does not match its sha256")
        if dep["kind"] == "step":
            progress(stage=f"sidecar {name}")
            run = subprocess.run([sys.executable, "-I", str(ROOT / "sidecar" / "step_to_ifc.py"), str(target),
                                  str(inputs / name), src.name], capture_output=True, timeout=SIDECAR_TIMEOUT, stdin=subprocess.DEVNULL,
                                 creationflags=hostmod.NO_WINDOW)
            if run.returncode != 0:
                raise ValueError(f"STEP sidecar failed for '{name}': " + shorten(run.stdout.decode(errors="replace")[-400:] + run.stderr.decode(errors="replace")[-800:]))


def place_exact(folder: Path, exported: dict, name: str) -> str | None:
    """Add the parts that came from STEP files to the exported STEP file as their own exact solids. Returns what went wrong, or None."""
    import uuid

    import ifcopenshell.guid
    parts = [{"label": f"product-{uuid.UUID(ifcopenshell.guid.expand(p['guid']))}-body 1", "step": str(safe(folder / "inputs" / f"{p['dependency']}.step", folder)),
              "solid": p["solid"], "matrix_mm": p["matrix_mm"]} for p in exported["exact"]]
    request = folder / "step_parts.json"
    atomic(request, {"file": str(safe(folder / name, folder)), "unit_m": exported["unit_m"], "keep": exported["written"] > 0, "parts": parts})
    try:
        run = subprocess.run([sys.executable, "-I", str(ROOT / "sidecar" / "place_step.py"), str(request)], capture_output=True,
                             timeout=SIDECAR_TIMEOUT, stdin=subprocess.DEVNULL, creationflags=hostmod.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return f"writing the exact parts took more than {SIDECAR_TIMEOUT} s"
    finally:
        request.unlink(missing_ok=True)
    return shorten(run.stderr.decode(errors="replace")[-800:]) if run.returncode else None


def declared_outputs(job):
    """Extra files a job's outputs ask for; each must exist and be non-empty to publish."""
    out = job["outputs"]
    names = ["quantities.csv"] if out.get("quantities") else []
    if any(f["op"] == "pipe" for f in job["features"]):
        names.append("pipes.csv")
    if any(f["op"] in ("move_wall", "add_storey", "remove_wall", "split_room", "change_opening") for f in job["features"]):
        names.append("changes.csv")
    if out.get("step"):
        names += [out["step"]["file"], "step_readback.json"]
    if out.get("drawings"):
        names += ["drawings.png", "drawings.pdf"]
    return names


def summary(job_id: str, state: dict, folder: Path | None = None) -> dict:
    """Compact result for the agent: what happened, what failed and why, where the evidence is."""
    out = {k: state.get(k) for k in ("status", "reason", "stage", "attempt", "failure") if state.get(k) is not None}
    out["job_id"] = job_id
    if state.get("cache_hit"):
        out["cache_hit"] = True
    base = folder or (_state.RUNS / job_id / ("verified" if state.get("status") == "verified" else state.get("partial", "")))
    ev_path = base / "evidence.json"
    if ev_path.is_file():
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        out["checks_passed"] = [k for k, c in ev.get("checks", {}).items() if c.get("ok")]
        out["checks_failed"] = {k: c for k, c in ev.get("checks", {}).items() if not c.get("ok")}
        warnings = {k: c["warnings"] for k, c in ev.get("checks", {}).items() if c.get("warnings")}
        if warnings:  # nothing failed on these, but the agent should look and say so
            out["warnings"] = warnings
        if ev.get("error"):
            out["verifier_error"] = shorten(ev["error"], 800)
    nat_path = base / "native.json"
    if nat_path.is_file() and state.get("status") != "verified":
        nat = json.loads(nat_path.read_text(encoding="utf-8"))
        if nat.get("error"):
            out["worker_error"] = {"stage": nat.get("stage"), "error": shorten(nat["error"], 600)}
            call = re.search(r" api ([a-z_]+\.[a-z_]+)$", nat.get("stage") or "")
            if call:  # an IfcOpenShell call failed: point at the skills that cover it
                out["worker_error"]["read_skills"] = skill_index.for_call(call.group(1))
    files = {}
    if base.is_dir():
        for p in sorted(base.iterdir()):
            if p.suffix in (".ifc", ".png", ".step", ".stp", ".csv", ".bcf", ".pdf") and p.is_file():
                files[p.name] = str(p)
        for name in ("evidence.json", "worker.log", "verify.log"):
            if (base / name).is_file():
                files[name] = str(base / name)
    out["files"] = files
    if state.get("seconds"):
        out["seconds"] = state["seconds"]
    return out


def inspect(job_id: str) -> dict:
    folder = job_dir(job_id)
    path = folder / "job_state.json"
    if not path.is_file():
        return {"job_id": job_id, "status": "unknown"}
    state = read(path)
    if state["status"] == "verified":
        try:
            state["hashes_match"] = snapshot(folder / "verified", list(state["accepted"])) == state["accepted"]
        except (ValueError, OSError):
            state["hashes_match"] = False
    return state


def run_job(job: dict, *, probe=None, worker_timeout=HARD_TIMEOUT, verify_timeout=HARD_TIMEOUT) -> dict:
    expanded, problems = prepare(job)  # repeat/grid loops become ordinary features here, before hashing
    if problems:
        return {"job_id": job.get("job_id"), "status": "rejected", "problems": problems}
    job = expanded
    try:
        pinned, sources = resolve_dependencies(job)
    except Rejected as exc:
        return {"job_id": job["job_id"], "status": "rejected", "problems": exc.problems}
    fingerprint = digest(pinned)
    _state.RUNS.mkdir(exist_ok=True)
    folder = job_dir(job["job_id"])
    folder.mkdir(exist_ok=True)
    path = folder / "job_state.json"
    with exclusive(_state.RUNS / ".launch.lock"):
        state = inspect(job["job_id"]) if path.is_file() else {"status": "queued", "attempt": 0, "host_faults": 0}
        state.pop("cache_hit", None)
        if state.get("input_hash") not in (None, fingerprint):
            return {"job_id": job["job_id"], "status": "rejected", "problems": [
                f"job_id '{job['job_id']}' was already used for a different job (or its inputs changed). "
                "Keep that evidence and submit this one under a new job_id, e.g. ending in -r2."]}
        if state["status"] == "checkpointed":  # interrupted between hashing and publishing
            candidate = folder / "verified" if (folder / "verified").is_dir() else safe(folder / state["partial"], folder)
            if snapshot(candidate, list(state["accepted"])) != state["accepted"]:
                raise ValueError("An interrupted publication no longer matches its verified hashes")
            if candidate.name != "verified":
                candidate.rename(folder / "verified")
            refresh(path, state, "verified", "published_after_interruption")
            return summary(job["job_id"], state)
        if state["status"] == "verified":
            if not state.get("hashes_match"):
                return {"job_id": job["job_id"], "status": "rejected", "problems": [
                    "the verified files of this job were changed on disk; submit under a new job_id"]}
            refresh(path, state, "verified", "cache_hit", cache_hits=state.get("cache_hits", 0) + 1)
            state["cache_hit"] = True
            return summary(job["job_id"], state)
        engine = {p: sha(ROOT / p) for p in ENGINE}
        if state["status"] == "failed" and state.get("engine") not in (None, engine):
            # The worker/verifier code changed since this failed, so the failure may have been ours: allow a rerun.
            refresh(path, state, "retryable", "engine_changed", reason="engine_changed")
        if state["status"] == "failed":
            out = summary(job["job_id"], state)
            out["hint"] = "This exact job already failed; running it again gives the same result. Fix it and use a new job_id."
            return out
        if state["status"] == "running":
            refresh(path, state, "retryable", "interrupted", reason="supervisor_interrupted")

        for retry in range(MAX_ATTEMPTS):
            if state["attempt"] >= MAX_ATTEMPTS or state.get("host_faults", 0) >= HOST_FAULT_LIMIT:
                refresh(path, state, "blocked", "budget_or_circuit_breaker", input_hash=fingerprint)
                return summary(job["job_id"], state)
            refresh(path, state, "preflight", "host_and_inputs", input_hash=fingerprint, engine=engine)
            if probe is None:
                warm.prepare(2)  # worker and verifier, warming from now on; the first one also answers the host probe
            host = (probe or hostmod.probe)()
            if host.get("status") != "PASS":
                refresh(path, state, "blocked", "host_precondition", host=host)
                return summary(job["job_id"], state)
            index = len(list((folder / "partial").glob("attempt-*"))) + 1 if (folder / "partial").is_dir() else 1
            attempt = safe(folder / "partial" / f"attempt-{index}", folder)
            attempt.mkdir(parents=True)
            rel = attempt.relative_to(folder).as_posix()

            def progress(stage=None, **data):
                refresh(path, state, "running", stage or state.get("stage", "running"), **data)

            def not_started(exc):  # doesn't count as an attempt: the job never got its chance
                refresh(path, state, "blocked", state.get("stage", "worker"), reason="not_started", failure=str(exc), attempt=state["attempt"] - 1)
                return summary(job["job_id"], state)

            t0 = time.time()
            refresh(path, state, "running", "staging", attempt=state["attempt"] + 1, partial=rel, failure=None,
                    reason=None, accepted={}, host={k: host.get(k) for k in ("blender", "bonsai_version", "ifcopenshell", "warm_start")})
            try:
                stage_inputs(attempt, pinned, sources, progress)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                refresh(path, state, "failed", "input_staging", failure=shorten(exc))
                return summary(job["job_id"], state)
            t1 = time.time()
            try:
                code, timed_out = bounded(hostmod.blender_command(ROOT / "blender" / "worker.py", attempt),
                                          attempt / "worker.log", worker_timeout, progress)
            except NotStarted as exc:
                return not_started(exc)
            native_path = attempt / "native.json"
            native = json.loads(native_path.read_text(encoding="utf-8")) if native_path.is_file() else {}
            t2 = time.time()
            if code != 0 or timed_out or native.get("status") != "PASS":
                status, reason = classify(code, native, timed_out)
                if reason in ("host_timeout", "host_crash"):
                    state["host_faults"] = state.get("host_faults", 0) + 1
                refresh(path, state, status, native.get("stage", "worker"), reason=reason,
                        failure=shorten(native.get("error") or ("worker timed out" if timed_out else log_tail(attempt / "worker.log"))),
                        worker_exit=code, seconds={"stage": round(t1 - t0, 2), "worker": round(t2 - t1, 2)})
                if status == "retryable":
                    time.sleep(0.8)
                    continue
                return summary(job["job_id"], state)
            if pinned["outputs"].get("step"):  # independent read-back of the exported STEP for the verifier
                if (native.get("step_export") or {}).get("exact"):
                    progress(stage="step_parts")
                    wrong = place_exact(attempt, native["step_export"], pinned["outputs"]["step"]["file"])
                    if wrong:  # the verifier's step_export check misses the parts and passes this on
                        atomic(attempt / "step_error.json", {"error": wrong})
                progress(stage="step_readback")
                try:
                    subprocess.run([sys.executable, "-I", str(ROOT / "sidecar" / "check_step.py"),
                                    str(attempt / pinned["outputs"]["step"]["file"]), str(attempt / "step_readback.json")],
                                   capture_output=True, timeout=SIDECAR_TIMEOUT, stdin=subprocess.DEVNULL,
                                   creationflags=hostmod.NO_WINDOW)
                except (OSError, subprocess.TimeoutExpired):
                    pass  # no step_readback.json: the verifier's step_export check fails and says so
            if pinned["outputs"].get("drawings"):  # SVG -> PNG sheet + PDF in a browser, for the verifier and the user
                progress(stage="render_drawings")
                try:
                    render.render(attempt)
                except (OSError, TimeoutError, subprocess.SubprocessError) as exc:
                    atomic(attempt / "render_error.json", {"error": shorten(f"{type(exc).__name__}: {exc}", 600)})
                try:
                    from . import dxf  # here, not at the top: only jobs with drawings need it
                    dxf.write(attempt)
                except Exception as exc:  # the verifier's dxf check fails and passes this on
                    atomic(attempt / "dxf_error.json", {"error": shorten(f"{type(exc).__name__}: {exc}", 600)})
            try:
                vcode, vtimed = bounded(hostmod.blender_command(ROOT / "blender" / "verifier.py", attempt),
                                        attempt / "verify.log", verify_timeout, progress)
            except NotStarted as exc:
                return not_started(exc)
            t3 = time.time()
            seconds = {"stage": round(t1 - t0, 2), "worker": round(t2 - t1, 2), "verify": round(t3 - t2, 2)}
            ev_path = attempt / "evidence.json"
            evidence = json.loads(ev_path.read_text(encoding="utf-8")) if ev_path.is_file() else {}
            if vtimed or system.crashed(vcode):
                state["host_faults"] = state.get("host_faults", 0) + 1
                refresh(path, state, "retryable", "verify", reason="host_timeout" if vtimed else "host_crash", seconds=seconds)
                time.sleep(0.8)
                continue
            if evidence.get("status") != "PASS":
                refresh(path, state, "failed", "verify", reason="verification" if evidence.get("status") == "FAIL" else "verifier_error",
                        failure=", ".join(evidence.get("failed", [])) or log_tail(attempt / "verify.log"), seconds=seconds)
                return summary(job["job_id"], state)
            try:
                names = ["job.json", "native.json", "evidence.json", pinned["outputs"]["model"]]
                names += [p.name for p in attempt.glob("preview*.png")]
                names += declared_outputs(pinned)
                names += [p.name for kind in ("svg", "dxf") for p in attempt.glob(f"drawing-*.{kind}")]
                names += [p.name for p in attempt.glob("drawings-*.png")]  # many large sheets need several pictures
                names += [p.name for p in attempt.glob("clashes.bcf")]  # allowed clashes (max > 0) still get issues
                accepted = snapshot(attempt, names)
            except (OSError, ValueError) as exc:
                refresh(path, state, "failed", "artifact_validation", failure=shorten(exc), seconds=seconds)
                return summary(job["job_id"], state)
            refresh(path, state, "checkpointed", "checked_hashes", accepted=accepted, seconds=seconds)
            verified = safe(folder / "verified", folder)
            if verified.exists():
                raise FileExistsError("verified checkpoint already exists")
            attempt.rename(verified)
            refresh(path, state, "verified", "published", partial=None)
            return summary(job["job_id"], state)
        return summary(job["job_id"], state)
