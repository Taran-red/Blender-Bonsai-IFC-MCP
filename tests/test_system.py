"""What differs between Windows, macOS and Linux (blender_mcp/system.py). The other two are played here: their paths, their exit
codes and a stand-in for fcntl. Run on a Mac or a Linux machine, the same tests use the real thing."""
import os
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

from blender_mcp import state, system


def test_blender_is_looked_for_where_each_system_installs_it():
    there = {"/Applications/Blender.app/Contents/MacOS/Blender", "/usr/bin/blender", r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"}
    find = lambda platform, which=lambda n: None: system.blender_default(platform, which, lambda p: p in there)
    assert find("win32").endswith("blender.exe")
    assert find("darwin") == "/Applications/Blender.app/Contents/MacOS/Blender"
    assert find("linux") == "/usr/bin/blender"
    assert find("linux", lambda n: "/opt/blender-5.2/blender" if n == "blender" else None) == "/opt/blender-5.2/blender"
    assert system.blender_default("linux", lambda n: None, lambda p: False)  # still names a place, for the message


def test_browsers_of_each_system():
    names = lambda platform, which=lambda n: None: [str(p) for p in system.browsers(platform, which)]
    assert any(n.endswith("msedge.exe") for n in names("win32"))
    assert "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" in names("darwin")
    assert names("linux", {"chromium": "/usr/bin/chromium"}.get) == ["/usr/bin/chromium"]


def test_a_crash_is_told_from_an_error_on_each_system():
    assert system.crashed(0xC0000005, "win32") and system.crashed(-1073741819, "win32")
    assert system.crashed(-11, "linux") and system.crashed(-10, "darwin") and system.crashed(139, "linux")
    assert not any(system.crashed(c, p) for c in (0, 1, 3) for p in ("win32", "linux", "darwin"))
    assert not system.crashed(-9, "linux")  # killed: by us or for want of memory, not a crash


def test_links_are_seen_without_windows_attributes():
    assert system.is_link(types.SimpleNamespace(st_mode=stat.S_IFLNK | 0o777))
    assert not system.is_link(types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o755))
    assert system.is_link(types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT))


def test_only_one_supervisor_at_a_time(tmp_path):
    with state.exclusive(tmp_path / "a.lock", tmp_path):
        with pytest.raises(BlockingIOError):
            with state.exclusive(tmp_path / "a.lock", tmp_path):
                pass
    with state.exclusive(tmp_path / "a.lock", tmp_path):
        pass


def test_the_lock_where_there_is_no_msvcrt(tmp_path, monkeypatch):
    calls = []
    fake = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda fd, how: calls.append(how))
    monkeypatch.setitem(sys.modules, "fcntl", fake)
    with (tmp_path / "l").open("a+b") as f:
        system.lock(f, "linux")
        system.unlock(f, "linux")
    assert calls == [6, 8]


def test_a_process_is_followed_to_its_end():
    proc = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert system.alive(proc.pid)
    proc.stdin.close()
    proc.wait(20)
    assert not system.alive(proc.pid)


def test_a_finished_child_that_nobody_waited_for_is_not_alive(monkeypatch):
    """Outside Windows such a child keeps its process id until its parent asks."""
    monkeypatch.setattr(os, "WNOHANG", 1, raising=False)
    monkeypatch.setattr(os, "waitpid", lambda pid, how: (pid, 0))
    assert not system.alive(4242, "linux")
    monkeypatch.setattr(os, "waitpid", lambda pid, how: (0, 0))
    assert system.alive(4242, "linux")

    def stranger(pid, how):
        raise ChildProcessError
    monkeypatch.setattr(os, "waitpid", stranger)
    monkeypatch.setattr(os, "kill", lambda pid, sig: None)
    assert system.alive(4242, "linux")

    def gone(pid, sig):
        raise ProcessLookupError
    monkeypatch.setattr(os, "kill", gone)
    assert not system.alive(4242, "linux")


@pytest.mark.parametrize("path", [r"C:\Users\someone\x.ifc", "/Users/someone/x.ifc", "/home/someone/x.ifc"])
def test_messages_leave_out_who_is_signed_in(path):
    assert "someone" not in state.shorten(f"no such file: {path}") and "x.ifc" in state.shorten(path)


def test_nothing_else_asks_for_windows():
    """Windows-only modules and calls stay in system.py (and behind the check in mcp_server.detach_stdin)."""
    root = Path(system.__file__).resolve().parents[1]
    for p in [*(root / "blender_mcp").glob("*.py"), *(root / "blender").glob("*.py"), *(root / "sidecar").glob("*.py")]:
        text = p.read_text(encoding="utf-8")
        if p.name != "system.py":
            assert not any(w in text for w in ("msvcrt", "WinDLL", "st_file_attributes", "taskkill", "os.O_BINARY)", "Program Files")), p.name
