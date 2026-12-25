"""Warm standby pool (blender_mcp/warm.py) against a Python stand-in that speaks blender/standby.py's protocol:
probe line + READY on stdout, one JSON request on stdin, output to the request's log, the script's exit code."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from blender_mcp import state, warm

FAKE = r'''
import json, sys
print('BLENDER_MCP_HOST {"status": "PASS", "blender": "fake"}', flush=True)
print("BLENDER_MCP_STANDBY_READY", flush=True)
line = sys.stdin.readline()
if not line.strip():
    sys.exit(0)
r = json.loads(line)
with open(r["log"], "a") as f:
    f.write("ran " + r["script"].replace("\\", "/").split("/")[-1] + " " + " ".join(r["args"]) + "\n")
sys.exit(int(r["args"][-1]))
'''


@pytest.fixture
def fake_pool(tmp_path, monkeypatch):
    script = tmp_path / "fake_standby.py"
    script.write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(state, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(warm.hostmod, "blender_command", lambda s, *a: [sys.executable, str(script)])
    monkeypatch.setattr(warm, "_pool", None)
    monkeypatch.setattr(warm, "_keep", False)
    monkeypatch.setenv("BLENDER_MCP_WARM", "2")
    yield
    if warm._pool:
        warm._pool.close()


def step(tmp_path, code):
    """A step command as host.blender_command builds it (only --python <script> -- <args> is read by a standby)."""
    return ["blender.exe", "-b", "--python-exit-code", "1", "--python", str(tmp_path / "worker.py"), "--", "attempt-1", str(code)]


def test_standby_runs_one_step_and_passes_its_exit_code(fake_pool, tmp_path):
    warm.prepare(2)
    assert warm.pool().status()["spares"] == 2
    assert warm.pool().host()["blender"] == "fake"  # the probe line, read without taking the standby
    log = tmp_path / "worker.log"
    log.write_bytes(b"")
    with log.open("ab") as stream:
        proc, was_warm = warm.launch(step(tmp_path, 3), log, stream)
    assert was_warm and proc.wait(timeout=30) == 3
    assert log.read_text().strip() == "ran worker.py attempt-1 3"
    assert warm.pool().status()["spares"] == 1  # a one-shot run does not replace it


def test_close_retires_idle_standbys_and_removes_boot_logs(fake_pool, tmp_path):
    warm.prepare(2)
    spares = list(warm.pool().spares)
    log = tmp_path / "v.log"
    log.write_bytes(b"")
    proc, _ = warm.launch(step(tmp_path, 0), log, None)
    proc.wait(timeout=30)
    warm.pool().close()
    assert all(s.proc.poll() == 0 for s in spares)  # the idle one exited on stdin EOF, having run nothing
    assert list((tmp_path / "runs" / ".standby").glob("*.log")) == []


def test_server_pool_replaces_what_it_hands_out(fake_pool, tmp_path):
    warm.configure(keep=True)
    warm.prepare(1)
    assert warm.pool().status()["spares"] == 2  # keeps `size` standbys, not just what this job needs
    log = tmp_path / "w.log"
    log.write_bytes(b"")
    proc, was_warm = warm.launch(step(tmp_path, 0), log, None)
    assert was_warm and proc.wait(timeout=30) == 0
    deadline = time.monotonic() + 10
    while warm.pool().status()["spares"] < 2 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert warm.pool().status()["spares"] == 2


def test_warm_off_starts_cold(fake_pool, tmp_path, monkeypatch):
    monkeypatch.setenv("BLENDER_MCP_WARM", "0")
    assert warm.pool() is None
    cmd = [sys.executable, "-c", "import sys; sys.exit(7)", "--python", "x", "--"]
    log = tmp_path / "c.log"
    with log.open("wb") as stream:
        proc, was_warm = warm.launch(cmd, log, stream)
    assert not was_warm and proc.wait(timeout=30) == 7


def test_dead_standby_falls_back_to_cold(fake_pool, tmp_path):
    warm.prepare(1)
    sb = warm.pool().spares[0]
    sb.proc.kill()
    sb.proc.wait(timeout=10)
    cmd = [sys.executable, "-c", "import sys; sys.exit(0)", "--python", "x", "--"]
    with (tmp_path / "d.log").open("wb") as stream:
        proc, was_warm = warm.launch(cmd, tmp_path / "d.log", stream)
    assert not was_warm and proc.wait(timeout=30) == 0


def test_a_boot_log_still_in_use_does_not_stop_the_next_standby(fake_pool, tmp_path, monkeypatch):
    """Windows keeps the log locked for a moment after its process has ended."""
    class Ended:
        boot = tmp_path / "boot-locked.log"

        def alive(self):
            return False
    ended, unlink = Ended(), Path.unlink
    ended.boot.write_text("startup")

    def locked(self, missing_ok=False):
        if self == ended.boot:
            raise PermissionError(32, "in use")
        return unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(warm, "_handed", [ended])
    monkeypatch.setattr(Path, "unlink", locked)
    warm._sweep()
    assert warm._handed == [ended]  # tried again next time
    monkeypatch.setattr(Path, "unlink", unlink)
    warm._sweep()
    assert warm._handed == [] and not ended.boot.exists()
