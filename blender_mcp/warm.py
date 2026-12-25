"""Warm standbys: Blender processes started ahead of time (blender/standby.py) so a job's probe, worker and verifier
don't each pay Blender + Bonsai start-up (~8 s each on the reference PC).

Each standby runs one script and exits, so every step is still a fresh process. The pool only decides *when*
processes start: `prepare(n)` at the start of an attempt (they warm while inputs are staged and while earlier steps
run), `take()` when a step starts. Taking a standby that is still warming is fine: the request waits in its stdin pipe.

BLENDER_MCP_WARM = number of standbys to keep (default 2 in long-lived servers, see `configure`; 0 = off, every step
starts cold as before). A one-shot CLI run starts only what its own job needs and leaves none behind. A server keeps
`size` standbys ready for the next job and retires them after BLENDER_MCP_WARM_IDLE seconds (default 600) unused: an
idle standby holds ~415 MB.
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from . import host as hostmod
from .state import ROOT

STANDBY = ROOT / "blender" / "standby.py"
READY = b"BLENDER_MCP_STANDBY_READY"
WARM_TIMEOUT = 120


def _boot_dir() -> Path:
    from . import state
    d = state.RUNS / ".standby"
    d.mkdir(parents=True, exist_ok=True)
    return d


_handed: list["Standby"] = []  # standbys running a step: their boot log goes once they exit


def _sweep(age=3600):
    """Boot logs of finished standbys (they hold startup output only), and any left by an earlier process."""
    for s in list(_handed):
        if not s.alive():
            try:
                s.boot.unlink(missing_ok=True)
            except OSError:  # Windows can hold it a moment longer: next time
                continue
            _handed.remove(s)
    now = time.time()
    for f in _boot_dir().glob("*.log"):
        try:
            if now - f.stat().st_mtime > age:
                f.unlink()
        except OSError:
            pass


class Standby:
    def __init__(self):
        self.boot = _boot_dir() / f"boot-{os.getpid()}-{time.time_ns()}.log"
        with self.boot.open("wb") as out:
            self.proc = subprocess.Popen(hostmod.blender_command(STANDBY), cwd=ROOT, stdin=subprocess.PIPE, stdout=out,
                                         stderr=subprocess.STDOUT, creationflags=hostmod.NO_WINDOW)
        self.born = time.monotonic()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def ready(self) -> bool:
        try:
            return READY in self.boot.read_bytes()
        except OSError:
            return False

    def wait_ready(self, timeout=WARM_TIMEOUT) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.ready():
                return True
            if not self.alive():
                return False
            time.sleep(0.1)
        return False

    def hand(self, cmd: list[str], log: Path) -> subprocess.Popen:
        """Give this standby its one script (cmd as host.blender_command builds it); its output goes to log."""
        i = cmd.index("--python")
        args = cmd[cmd.index("--") + 1:] if "--" in cmd else []
        request = {"script": str(Path(cmd[i + 1]).resolve()), "args": [str(a) for a in args], "log": str(log.resolve())}
        self.proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
        self.proc.stdin.close()
        _handed.append(self)
        return self.proc

    def retire(self, wait=5.0):
        """Close stdin: an idle standby exits without running anything; kill it if it won't."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        try:
            self.boot.unlink(missing_ok=True)
        except OSError:  # still held: _sweep removes it later
            pass


class Pool:
    def __init__(self, size: int, keep: bool, idle: float):
        self.size, self.keep, self.idle = size, keep, idle
        self.spares: list[Standby] = []
        self.lock = threading.Lock()
        self.last_used = time.monotonic()
        self.started = self.taken = 0
        if keep:
            threading.Thread(target=self._reaper, daemon=True, name="blender-mcp-standby-reaper").start()

    def prepare(self, need: int):
        """Make sure `need` standbys (at most size, or need when not keeping any) are alive or warming."""
        _sweep()
        with self.lock:
            self.last_used = time.monotonic()
            self.spares = [s for s in self.spares if s.alive()]
            want = max(need, self.size) if self.keep else need
            want = min(want, max(self.size, 0)) if self.size > 0 else 0
            while len(self.spares) < want:
                try:
                    self.spares.append(Standby())
                    self.started += 1
                except OSError:
                    break

    def take(self) -> Standby | None:
        with self.lock:
            self.last_used = time.monotonic()
            self.spares = [s for s in self.spares if s.alive()]
            if not self.spares:
                return None
            ready = [s for s in self.spares if s.ready()]
            pick = ready[0] if ready else min(self.spares, key=lambda s: s.born)
            self.spares.remove(pick)
            self.taken += 1
        if self.keep:
            threading.Thread(target=self.prepare, args=(0,), daemon=True).start()  # replace it for the next job
        return pick

    def host(self, timeout=WARM_TIMEOUT) -> dict | None:
        """The host probe result a standby printed while warming (the oldest standby, which is not taken)."""
        with self.lock:
            self.spares = [s for s in self.spares if s.alive()]
            if not self.spares:
                return None
            ready = [s for s in self.spares if s.ready()]
            sb = ready[0] if ready else min(self.spares, key=lambda s: s.born)
        if not sb.wait_ready(timeout):
            return None
        for line in sb.boot.read_bytes().decode("utf-8", "replace").splitlines():
            if line.startswith("BLENDER_MCP_HOST "):
                return json.loads(line[len("BLENDER_MCP_HOST "):])
        return None

    def close(self):
        with self.lock:
            spares, self.spares = self.spares, []
        for s in spares:
            s.retire()
        _sweep()  # at exit the steps have finished

    def _reaper(self):
        while True:
            time.sleep(15)
            if self.spares and time.monotonic() - self.last_used > self.idle:
                self.close()

    def status(self) -> dict:
        with self.lock:
            alive = [s for s in self.spares if s.alive()]
            return {"size": self.size, "keep": self.keep, "idle_s": self.idle, "spares": len(alive),
                    "ready": sum(s.ready() for s in alive), "started": self.started, "taken": self.taken}


_pool: Pool | None = None
_keep = False


def configure(keep: bool):
    """Long-lived processes (the MCP server) keep standbys for the next job; call before the first job."""
    global _keep
    _keep = keep


def pool() -> Pool | None:
    global _pool
    if _pool is None:
        size = int(os.environ.get("BLENDER_MCP_WARM", "2"))
        if size <= 0:
            return None
        import atexit
        _pool = Pool(size, _keep, float(os.environ.get("BLENDER_MCP_WARM_IDLE", "600")))
        atexit.register(_pool.close)
    return _pool


def prepare(need: int):
    p = pool()
    if p:
        p.prepare(need)


def launch(cmd: list[str], log: Path, stream) -> tuple[subprocess.Popen, bool]:
    """Start a Blender step: on a warm standby when one is alive, else cold. Returns (process, warm)."""
    p = pool()
    sb = p.take() if p else None
    if sb is not None and sb.wait_ready():
        return sb.hand(cmd, log), True
    if sb is not None:
        sb.retire(wait=1)
    proc = subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                            creationflags=hostmod.NO_WINDOW)
    return proc, False
