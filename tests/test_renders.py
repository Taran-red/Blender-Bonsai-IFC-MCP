"""Presentation renders: how the background process is started and followed, and where the camera stands.
No Blender here: a render takes a processor for a while, so the real thing is tried by hand (docs/development.md)."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import present  # noqa: E402
from blender_mcp import renders, state  # noqa: E402


class Process:
    pid = 4242


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "RUNS", tmp_path)
    for name in ("house", "office"):
        folder = tmp_path / name / "verified"
        folder.mkdir(parents=True)
        (folder / "job.json").write_text(json.dumps({"outputs": {"model": "m.ifc"}}))
        (folder / "m.ifc").write_text("ifc")
    started, alive = [], set()

    def popen(cmd, **kw):
        started.append((cmd, kw))
        alive.add(Process.pid)
        return Process()

    monkeypatch.setattr(renders.subprocess, "Popen", popen)
    monkeypatch.setattr(renders, "alive", lambda pid: pid in alive)
    return tmp_path, started, alive


def finish(runs, job, ok=True):
    folder = next((runs / job / "renders").glob("*/"))
    (folder / "picture.png").write_bytes(b"png")
    (folder / "result.json").write_text(json.dumps({"ok": ok, "detail": "grey", "seconds": 9}))


def test_a_render_returns_at_once_and_is_gentle_on_the_computer(jobs):
    _, started, _ = jobs
    assert renders.render("house")["status"] == "running"
    cmd, kw = started[0]
    assert kw["creationflags"] & renders.LOW_PRIORITY
    settings = json.loads(Path(cmd[-1], "settings.json").read_text())
    assert settings["threads"] <= max(1, (renders.os.cpu_count() or 1) // 4)
    assert settings["time_limit_s"] <= 300


def test_asking_again_follows_the_same_render_and_then_gives_the_picture(jobs):
    runs, started, _ = jobs
    renders.render("house")
    assert renders.render("house")["status"] == "running"
    finish(runs, "house")
    done = renders.render("house")
    assert done["status"] == "finished" and Path(done["picture"]).is_file()
    assert len(started) == 1


def test_only_one_render_at_a_time(jobs):
    runs, started, alive = jobs
    renders.render("house")
    busy = renders.render("office")
    assert busy["status"] == "busy" and "house" in busy["detail"]
    finish(runs, "house")
    alive.clear()
    assert renders.render("office")["status"] == "running" and len(started) == 2


def test_a_render_that_died_says_so_and_can_be_tried_again(jobs):
    _, started, alive = jobs
    renders.render("house")
    alive.clear()
    assert renders.render("house")["status"] == "failed"
    assert renders.render("house")["status"] == "running" and len(started) == 2


def test_a_blank_picture_is_a_failure(jobs):
    runs, _, _ = jobs
    renders.render("house")
    finish(runs, "house", ok=False)
    out = renders.render("house")
    assert out["status"] == "failed" and "grey" in out["detail"]


def test_refusals(jobs):
    with pytest.raises(ValueError, match="no verified"):
        renders.render("nothing")
    with pytest.raises(ValueError, match="view"):
        renders.render("house", view="below")
    with pytest.raises(ValueError, match="quality"):
        renders.render("house", quality="cinema")


@pytest.mark.parametrize("view", sorted(present.VIEWS))
@pytest.mark.parametrize("size", [(10, 8, 6), (60, 5, 3), (2, 2, 30)])
def test_the_whole_building_is_in_the_picture_and_fills_it(view, size):
    pts = np.array([(x, y, z) for x in (100, 100 + size[0]) for y in (-40, -40 + size[1]) for z in (0, size[2])], float)
    eye, turn = present.camera(pts, present.VIEWS[view], 16 / 9, present.FIELD)
    seen = (pts - eye) @ turn  # along the picture's right, up, and towards the viewer
    assert (seen[:, 2] < 0).all()
    half = np.tan(present.FIELD / 2)
    x, y = abs(seen[:, 0] / seen[:, 2]) / half, abs(seen[:, 1] / seen[:, 2]) / (half * 9 / 16)
    assert max(x.max(), y.max()) == pytest.approx(1 / present.MARGIN, abs=1e-6)
    assert eye[2] > 0
