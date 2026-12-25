"""Ramp geometry (blender/ramps.py) and the verifier's own measuring of it (blender/rampcheck.py), and railings beside a ramp.
Pure numpy: runs, landings and railings are turned into meshes here, so generator and checker meet without IFC or Blender."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import railings  # noqa: E402
import rampcheck as rc  # noqa: E402
import ramps  # noqa: E402
from test_railings import mesh as pieces_mesh  # noqa: E402

RAMPS = {
    "straight": dict(height=300, width=1200, slope=12),
    "with a top landing": dict(height=300, width=1200, slope=12, top=1525),
    "long: landings by itself": dict(height=1600, width=1200, slope=12, top=1525),
    "a slab": dict(height=600, width=1200, slope=14, thickness=150, top=1500),
    "left": dict(height=600, width=1200, slope=12, landings=[{"turn": "left"}], top=1525),
    "right, square": dict(height=600, width=1600, slope=12, landings=[{"turn": "right"}]),
    "back left": dict(height=900, width=1200, slope=12, landings=[{"turn": "half_left", "gap": 200}], top=1525),
    "back right, no gap": dict(height=900, width=1200, slope=12, landings=[{"turn": "half_right"}], thickness=200),
    "said heights": dict(height=1000, width=1000, slope=15, landings=[{"turn": "none", "up": 300, "length": 1800}, {"turn": "left", "up": 700}])}


def solid(outline, bottom, top):
    n = len(outline)
    v = np.array([(*p, z) for z in (bottom, top) for p in outline], float)
    f = [[0, i + 1, i] for i in range(1, n - 1)] + [[n, n + i, n + i + 1] for i in range(1, n - 1)]
    for i in range(n):
        j = (i + 1) % n
        f += [[i, j, n + j], [i, n + j, n + i]]
    return v, np.array(f)


def built(**said):
    s = ramps.layout(**said)
    w = said["width"]
    parts = [pieces_mesh([{"at": r["at"], "way": (math.cos(math.radians(r["heading"])), math.sin(math.radians(r["heading"]))),
                           "profile": r["profile"], "thick": w}]) for r in s["runs"]]
    parts += [solid(p["outline"], p["bottom"], p["top"]) for p in s["landings"]]
    vs, fs, n = [], [], 0
    for v, f in parts:
        vs.append(v)
        fs.append(f + n)
        n += len(v)
    return s, np.vstack(vs), np.vstack(fs)


@pytest.mark.parametrize("name", RAMPS)
def test_a_ramp_is_what_the_job_asks(name):
    _, v, f = built(**RAMPS[name])
    m = rc.walk(v, f, **RAMPS[name])
    assert m["problems"] == []
    assert m["slope_1_in"] == pytest.approx(RAMPS[name]["slope"], abs=0.05)


@pytest.mark.parametrize("made,asked,says", [
    (dict(slope=11), {}, "steeper or flatter|mm up"), (dict(width=1100), {}, "wide"), (dict(width=1300), {}, "wider"),
    (dict(height=320), {}, "mm up"), (dict(top=1200), {}, "landing"), (dict(top=1700), {}, "larger"),
    (dict(thickness=150), {}, "solid"), ({}, dict(thickness=150), "thick")])
def test_the_check_finds_another_ramp(made, asked, says):
    said = RAMPS["with a top landing"]
    _, v, f = built(**{**said, **made})
    problems = rc.walk(v, f, **{**said, **asked})["problems"]
    assert problems and pytest.importorskip("re").search(says, " ".join(problems)), problems


def test_the_check_finds_a_turn_the_other_way():
    said = RAMPS["left"]
    _, v, f = built(**said)
    assert rc.walk(v, f, **{**said, "landings": [{"turn": "right"}]})["problems"]


def test_a_long_ramp_gets_landings_where_a_run_would_rise_too_far():
    s = ramps.layout(1600, 1200, 12)
    assert [round(r["rise"]) for r in s["runs"]] == [533, 533, 533] and len(s["landings"]) == 2
    assert len(ramps.layout(1600, 1200, 12, landings=[])["runs"]) == 1  # asked for none
    assert len(ramps.layout(760, 1200, 12)["runs"]) == 1


def test_the_end_says_where_the_ramp_arrives():
    s = ramps.layout(600, 1200, 12, landings=[{"turn": "left", "length": 1600}], top=1500)
    # 3600 along, a 1600 square landing whose far side is the next run's outer side, 3600 and 1500 to the left
    assert s["end"] == pytest.approx((3600 + 1600 - 600, -600 + 1600 + 3600 + 1500)) and s["end_heading"] == 90


@pytest.mark.parametrize("said,says", [
    (dict(height=0, width=1200, slope=12), "positive"), (dict(height=300, width=1200, slope=2), "1 in 2"),
    (dict(height=300, width=1200, slope=12, thickness=20), "thickness"),
    (dict(height=900, width=1200, slope=12, landings=[{"turn": "none", "up": 300}, {"turn": "none"}]), "all of them or none"),
    (dict(height=900, width=1200, slope=12, landings=[{"turn": "none", "up": 900}]), "between"),
    (dict(height=900, width=1200, slope=12, landings=[{"turn": "left", "length": 1000}]), "1200"),
    (dict(height=900, width=1200, slope=12, landings=[{"turn": "none", "length": 100}]), "300"),
    (dict(height=300, width=1200, slope=12, top=100), "300")])
def test_a_ramp_that_cannot_be_built_says_why(said, says):
    with pytest.raises(ValueError, match=says):
        ramps.layout(**said)


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("name", RAMPS)
def test_a_railing_follows_every_ramp(name, side):
    said = RAMPS[name]
    v, f = pieces_mesh(railings.build(ramps.beside(ramps.layout(**said), said["width"], side), 900, 100))
    m = rc.railing(v, f, **said, side=side, rail=900, gap=100)
    assert m["problems"] == [] and m["height_mm"] == pytest.approx(900, abs=1) and m["widest_gap_mm"] <= 101


@pytest.mark.parametrize("made,says", [
    (dict(rail=850), "expected 900"), (dict(gap=150), "gap"), (dict(side="right"), "no railing"), (dict(slope=11), "expected|stand|no railing"),
    (dict(up=30), "expected|stand")])
def test_the_check_finds_a_wrong_railing(made, says):
    said = dict(RAMPS["back left"])
    s = ramps.layout(**{**said, "slope": made.get("slope", 12)})
    v, f = pieces_mesh(railings.build(ramps.beside(s, 1200, made.get("side", "left")), made.get("rail", 900), made.get("gap", 100)))
    problems = rc.railing(v + [0, 0, made.get("up", 0)], f, **said, side="left", rail=900, gap=100)["problems"]
    assert problems and pytest.importorskip("re").search(says, " ".join(problems)), problems


def test_a_landing_a_little_wider_than_the_ramp_has_no_room_for_a_railings_corner():
    s = ramps.layout(600, 1200, 12, landings=[{"turn": "left", "length": 1260}])
    with pytest.raises(ValueError, match="1350"):
        ramps.beside(s, 1200, "left")


def test_what_is_hard_with_a_wheelchair():
    ok = dict(height=600, width=1200, slope=12, top=1525)
    assert rc.hard_going(**ok, rails=2) == []
    says = lambda rails=2, **k: " ".join(rc.hard_going(**{**ok, **k}, rails=rails))  # noqa: E731
    assert "steep" in says(slope=10) and "narrow" in says(width=1000) and "1000" not in says(width=1100)
    assert "rises 900" in says(height=900, landings=[]) and "landing 1" in says(landings=[{"turn": "left", "length": 1300}])
    assert "railing" in says(rails=1) and "railing" not in says(rails=0, height=150) and "top landing" in says(top=0)


def box(x0, x1, y0, y1, z0, z1):
    v = np.array([(x, y, z) for z in (z0, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))], float)
    f = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7]] + [t for i in range(4) for j in [(i + 1) % 4] for t in ([i, j, 4 + j], [i, 4 + j, 4 + i])]
    return v, np.array(f)


def test_where_a_ramp_arrives():
    said = dict(height=300, width=1600, slope=12, top=1600)  # its top landing runs from 3600 to 5200
    floor, door = box(5400, 9000, -3000, 3000, 100, 300), box(5250, 5300, -500, 500, 300, 2400)
    assert rc.arrival({"Floor": floor}, {"Door": door}, **said) == {"floor": "Floor", "step_mm": 0.0, "door": "Door", "in_front_mm": 1000, "of_mm": 1000}
    beside = rc.arrival({}, {"Side door": box(4400, 5400, 850, 900, 300, 2400)}, **said)
    assert beside["floor"] is None and (beside["door"], beside["in_front_mm"], beside["of_mm"]) == ("Side door", 800, 1000)
    assert rc.arrival({"Low": box(5400, 9000, -3000, 3000, 100, 260)}, {}, **said)["floor"] is None
    assert rc.arrival({"Lip": box(5200, 9000, -3000, 3000, 100, 310)}, {}, **said)["step_mm"] == 10
    assert rc.arrival({}, {"Upstairs": box(5250, 5300, -500, 500, 3000, 5100), "Far": box(6500, 6550, -500, 500, 300, 2400)}, **said)["door"] is None


def test_a_railing_can_leave_the_top_landing_open_for_a_door_beside_it():
    said = RAMPS["with a top landing"]
    v, f = pieces_mesh(railings.build(ramps.beside(ramps.layout(**said), 1200, "right", open_top=True), 900, 100))
    assert v[:, 0].max() == pytest.approx(3600, abs=1)
    assert rc.railing(v, f, **said, side="right", rail=900, gap=100, open_top=True)["problems"] == []
    assert rc.railing(v, f, **said, side="right", rail=900, gap=100)["problems"], "there is none on the landing"
    v, f = pieces_mesh(railings.build(ramps.beside(ramps.layout(**said), 1200, "right"), 900, 100))
    assert any("in the way" in p for p in rc.railing(v, f, **said, side="right", rail=900, gap=100, open_top=True)["problems"])


def test_a_ramp_that_ends_at_a_wall_without_a_door():
    said = dict(height=300, width=1600, slope=12, top=1600)
    wall = box(5250, 5550, -3000, 3000, 300, 3000)
    assert rc.blocked({"Wall": wall}, **said) == "Wall"
    low, beside, far = box(5250, 5550, -3000, 3000, 300, 800), box(0, 9000, 900, 1100, 0, 3000), box(6500, 6800, -3000, 3000, 300, 3000)
    assert rc.blocked({"Low": low, "Beside": beside, "Far": far}, **said) is None
    left, right, over = box(5250, 5550, -3000, -500, 300, 3000), box(5250, 5550, 500, 3000, 300, 3000), box(5250, 5550, -500, 500, 2400, 3000)
    assert rc.blocked({"L": left, "R": right, "Over": over}, **said) is None  # a gap to walk through
