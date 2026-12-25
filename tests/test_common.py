"""Loading Bonsai must not cost other running Blenders their packages.

Blender keeps the packages of its extensions in one folder for all its processes. When an add-on fails to load and
`refresh_handled` is false, it removes them there: one Blender that ran out of memory then broke every job on the machine."""
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "blender"))
common = pytest.importorskip("common")


def loading(monkeypatch, there, works=True):
    calls = []
    fake = types.ModuleType("addon_utils")
    fake.enable = lambda name, **how: calls.append(how) or (types.ModuleType(name) if works else None)
    monkeypatch.setitem(sys.modules, "addon_utils", fake)
    monkeypatch.setattr(common.importlib.util, "find_spec", lambda name: object() if there else None)
    return calls


@pytest.mark.parametrize("there", [True, False])
def test_blender_may_only_touch_the_packages_when_they_are_missing(there, monkeypatch):
    calls = loading(monkeypatch, there)
    assert common.enable_bonsai()
    assert calls == [{"default_set": True, "persistent": False, "refresh_handled": there}]


def test_a_failure_says_what_to_do(monkeypatch):
    loading(monkeypatch, True, works=False)
    with pytest.raises(RuntimeError, match="Bonsai.*memory"):
        common.enable_bonsai()


@pytest.mark.parametrize("there", [True, False])
def test_a_blender_started_in_advance_leaves_the_packages_alone_too(there, tmp_path):
    import subprocess
    (tmp_path / "addon_utils.py").write_text("def enable(name, **how):\n    print('ENABLE', how['refresh_handled'])\n")
    names = ("ifcopenshell", "lxml", "shapely") if there else ("ifcopenshell", "lxml")
    for name in names:
        (tmp_path / f"{name}.py").write_text("")
    script = Path(__file__).parent.parent / "blender" / "standby.py"
    run = subprocess.run([sys.executable, "-I", "-S", "-c", f"import sys, runpy; sys.path.insert(0, {str(tmp_path)!r}); runpy.run_path({str(script)!r}, run_name='__main__')"],
                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert f"ENABLE {there}" in run.stdout and "BLENDER_MCP_STANDBY_FAILED bonsai" in run.stdout, run.stderr
    assert run.returncode == 4
