"""What run_job sends back to the agent: the result, and by default the pictures it should look at."""
import json

import pytest

from blender_mcp import mcp_server


@pytest.fixture
def finished(monkeypatch, tmp_path):
    def result(*names, **extra):
        files = {}
        for n in names:
            (tmp_path / n).write_bytes(b"\x89PNG\r\n\x1a\n")
            files[n] = str(tmp_path / n)
        monkeypatch.setattr(mcp_server.supervisor, "run_job", lambda job: {"job_id": "t", "files": files, **extra})
    return result


def sent(**kw):
    out = mcp_server.run_job(job={"dependencies": {}}, **kw)
    return out if isinstance(out, dict) else (json.loads(out[0]), [i.path.name for i in out[1:]])


def test_the_sheet_comes_back_by_default(finished):
    finished("preview.png", "preview_sheet.png", status="verified")
    result, images = sent()
    assert result["status"] == "verified" and images == ["preview_sheet.png"]


def test_the_focus_view_and_drawings_come_along(finished):
    finished("drawings.png", "preview.png", "preview_focus.png", "preview_sheet.png")
    assert sent()[1] == ["preview_sheet.png", "preview_focus.png", "drawings.png"]


def test_without_a_sheet_the_plain_preview_is_sent(finished):
    finished("preview.png")
    assert sent()[1] == ["preview.png"]


def test_no_pictures_on_request_or_when_there_are_none(finished):
    finished("preview.png", "preview_sheet.png")
    assert isinstance(sent(include_preview=False), dict)
    finished()
    assert isinstance(sent(), dict)
