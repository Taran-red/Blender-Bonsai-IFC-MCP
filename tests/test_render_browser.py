"""The browser that renders the drawings sometimes writes its file and then never exits: that must not fail the job."""
import subprocess
import sys
import time

import pytest

from blender_mcp import render

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="uses a .cmd as the browser")
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 5000 + b"\x00\x00\x00\x00IEND\xaeB`\x82"


def browser(tmp_path, monkeypatch, does):
    """A browser that runs this Python code, with `out` the file it was asked for."""
    script = tmp_path / "browser.py"
    script.write_text(f"import sys, time, pathlib, os\nout = pathlib.Path(sys.argv[1])\npathlib.Path(r'{tmp_path}', 'pid').write_text(str(os.getpid()))\n{does}\n")
    cmd = tmp_path / "browser.cmd"
    cmd.write_text(f'@"{sys.executable}" "{script}" "{tmp_path / "out.png"}"\n')
    monkeypatch.setattr(render, "browser_exe", lambda: cmd)
    return tmp_path / "out.png"


def running(tmp_path):
    pid = (tmp_path / "pid").read_text()
    return pid in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout


def test_a_browser_that_never_exits_is_stopped_once_its_file_is_whole(tmp_path, monkeypatch):
    out = browser(tmp_path, monkeypatch, f"out.write_bytes({PNG!r}); time.sleep(40)")
    start = time.monotonic()
    render._headless([], out, 25)
    assert time.monotonic() - start < 15 and out.read_bytes() == PNG and not running(tmp_path)


def test_half_a_file_still_fails(tmp_path, monkeypatch):
    out = browser(tmp_path, monkeypatch, f"out.write_bytes({PNG[:2000]!r}); time.sleep(40)")
    with pytest.raises(TimeoutError):
        render._headless([], out, 4)
    assert not running(tmp_path)


def test_a_browser_that_exits_first_and_writes_later(tmp_path, monkeypatch):
    (tmp_path / "late.py").write_text(f"import sys, time\ntime.sleep(2)\nopen(sys.argv[1], 'wb').write({PNG!r})\n")
    out = browser(tmp_path, monkeypatch, f"import subprocess; subprocess.Popen([sys.executable, r'{tmp_path / 'late.py'}', str(out)])")
    render._headless([], out, 20)
    assert out.read_bytes() == PNG
