"""Stair and roof geometry (blender/shapes.py) and the verifier's own measuring of it (blender/elementcheck.py).
Pure numpy: the shapes are turned into meshes here, so generator and checker meet without IFC or Blender."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import elementcheck as ec  # noqa: E402
import shapes  # noqa: E402


def box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
    f = [[0, 1, 3], [0, 3, 2], [4, 5, 7], [4, 7, 6], [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4],
         [1, 3, 7], [1, 7, 5]]
    return v, np.array(f)


def join(*meshes):
    vs, fs, n = [], [], 0
    for v, f in meshes:
        vs.append(v)
        fs.append(np.asarray(f) + n)
        n += len(v)
    return np.vstack(vs), np.vstack(fs)


def flight_mesh(s, width=1000):
    """The steps as boxes from the ground up: same treads as the profile, solid underneath."""
    return join(*[box([k * s["going"], -width / 2, 0], [(k + 1) * s["going"], width / 2, (k + 1) * s["riser"]])
                  for k in range(s["treads"])])


def roof_mesh(planes, tv):
    """Each convex plane as a prism of vertical thickness tv."""
    out = []
    for p in planes:
        n = len(p["outline"])
        low = np.array([[x, y, z] for (x, y), z in zip(p["outline"], p["z"])], float)
        v = np.vstack([low, low + [0, 0, tv]])
        f = [[0, i, i + 1] for i in range(1, n - 1)] + [[n, n + i, n + i + 1] for i in range(1, n - 1)]
        f += [t for i in range(n) for t in ([i, (i + 1) % n, n + i], [(i + 1) % n, n + (i + 1) % n, n + i])]
        out.append((v, np.array(f)))
    return join(*out)


# ------------------------------------------------------------------ stairs

def test_risers_are_chosen_so_none_is_over_180():
    s = shapes.stair(3000, 280, 150)
    assert s["risers"] == 17 and s["riser"] == pytest.approx(3000 / 17) and s["treads"] == 16
    assert s["run"] == 16 * 280
    assert shapes.stair(3000, 280, 150, risers=16)["riser"] == 187.5
    assert shapes.stair(3060, 280, 150)["risers"] == 17  # exactly 180


def test_profile_steps_up_and_has_a_flat_foot():
    s = shapes.stair(540, 300, 100, risers=3)
    p = s["profile"]
    assert p[:5] == [(0, 0), (0, 180), (300, 180), (300, 360), (600, 360)]
    drop = 100 / math.cos(math.atan(180 / 300))
    assert p[5] == pytest.approx((600, 360 - drop))
    assert p[6] == pytest.approx((drop * 300 / 180, 0))


def test_two_risers_are_the_fewest():
    with pytest.raises(ValueError, match="at least 2 risers"):
        shapes.stair(150, 280, 150)


def test_a_right_stair_measures_right():
    s = shapes.stair(3000, 280, 150)
    m = ec.stair(*flight_mesh(s), s["risers"], 3000, 280, 1000)
    assert m["problems"] == [] and m["riser_mm"] == pytest.approx(3000 / 17, abs=0.1)


def test_wrong_stairs_are_caught():
    s = shapes.stair(3000, 280, 150)
    v, f = flight_mesh(s)
    assert any("rises" in p for p in ec.stair(v * [1, 1, 1.05], f, s["risers"], 3000, 280, 1000)["problems"])
    assert any("wide" in p for p in ec.stair(v * [1, 0.9, 1], f, s["risers"], 3000, 280, 1000)["problems"])
    assert any("long" in p for p in ec.stair(v * [1.1, 1, 1], f, s["risers"], 3000, 280, 1000)["problems"])


def test_uncomfortable_stairs_are_only_warned_about():
    assert ec.comfort(3000 / 17, 280) == []
    assert any("steep" in w for w in ec.comfort(230, 280))
    assert any("going" in w for w in ec.comfort(170, 200))


def test_headroom_finds_the_slab_over_the_stair():
    s = shapes.stair(3000, 280, 150)
    whole = box([-1000, -2000, 2800], [8000, 2000, 3000])
    r = ec.headroom(s["risers"], 3000, 280, 1000, {"Floor": whole})
    assert r["over"] == "Floor" and r["min_mm"] < 100
    # The slab starts where the stair arrives; over the first steps there is plenty of room.
    beyond = box([s["run"], -2000, 2800], [8000, 2000, 3000])
    assert ec.headroom(s["risers"], 3000, 280, 1000, {"Floor": beyond})["min_mm"] is None
    # Open from the third tread on: the slab's edge is over tread 2, 2 risers up.
    edge = box([-1000, -2000, 2800], [2 * 280, 2000, 3000])
    r = ec.headroom(s["risers"], 3000, 280, 1000, {"Floor": edge})
    assert r["min_mm"] == pytest.approx(2800 - 2 * 3000 / 17, abs=0.5) and r["tread"] == 2


def test_headroom_lists_every_tread_that_is_too_low():
    s = shapes.stair(3000, 280, 150)
    whole = box([-1000, -2000, 2800], [8000, 2000, 3000])
    r = ec.headroom(s["risers"], 3000, 280, 1000, {"Floor": whole})
    assert r["by_tread"][4] == pytest.approx(2800 - 4 * 3000 / 17, abs=0.1)
    assert ec.too_low(r, 2000) == (5, 16)  # 2800 - 5 x 176.5 is under 2000
    assert ec.too_low(r, 0) is None


def test_arrival_needs_a_floor_at_the_top():
    beyond = box([4480, -2000, 2800], [8000, 2000, 3000])
    assert ec.arrives(4480, 3000, 1000, {"Floor": beyond}) == "Floor"
    assert ec.arrives(4480, 3100, 1000, {"Floor": beyond}) is None


# ------------------------------------------------------------------ roofs

SHAPES = [("gable", dict(ridge="x")), ("gable", dict(ridge="y")), ("hip", {}), ("shed", dict(low_side="-y")),
          ("shed", dict(low_side="+x"))]


@pytest.mark.parametrize("shape,kw", SHAPES, ids=lambda v: v if isinstance(v, str) else "-".join(v.values()))
def test_every_roof_covers_its_building_at_the_pitch(shape, kw):
    r = shapes.roof(shape, 8000, 6000, 35, 200, 500, **kw)
    m = ec.roof(*roof_mesh(r["planes"], r["vertical"]), shape, 8000, 6000, 35, 200, 500, **kw)
    assert m["problems"] == [], m


def test_roof_planes():
    assert [p["side"] for p in shapes.roof("gable", 8000, 6000, 35, 200, 500)["planes"]] == ["-y", "+y"]
    assert [p["side"] for p in shapes.roof("gable", 6000, 8000, 35, 200, 500)["planes"]] == ["-x", "+x"]  # ridge: long way
    assert len(shapes.roof("hip", 8000, 6000, 30, 200, 0)["planes"]) == 4
    pyramid = shapes.roof("hip", 6000, 6000, 30, 200, 0)["planes"]
    assert [len(p["outline"]) for p in pyramid] == [3, 3, 3, 3]
    assert len(shapes.roof("shed", 8000, 6000, 10, 200, 0)["planes"]) == 1


def test_ridge_height():
    r = shapes.roof("gable", 8000, 6000, 45, 200, 500)
    assert r["ridge"] == pytest.approx(3000)
    assert ec.roof(*roof_mesh(r["planes"], r["vertical"]), "gable", 8000, 6000, 45, 200, 500)["ridge_mm"] == pytest.approx(3000)


def test_wrong_roofs_are_caught():
    good = shapes.roof("gable", 8000, 6000, 35, 200, 500)
    def problems(planes, tv=good["vertical"], shape="gable"):
        return " ".join(ec.roof(*roof_mesh(planes, tv), shape, 8000, 6000, 35, 200, 500)["problems"])
    assert "not covered" in problems(good["planes"][:1])
    assert "thick" in problems(good["planes"], tv=100)
    assert "pitch" in problems(shapes.roof("gable", 8000, 6000, 30, 200, 500)["planes"])
    assert "overhang" in problems(shapes.roof("gable", 8000, 6000, 35, 200, 300)["planes"])
    assert "pitch" in problems(good["planes"], shape="hip")


def test_gable_walls_fill_up_to_the_roof():
    walls = shapes.gable_walls("gable", 8000, 6000, 45, 250)
    assert [w["side"] for w in walls] == ["-x", "+x"]
    assert walls[0]["profile"] == [(0, 0), (6000, 0), (3000, pytest.approx(3000))]
    shed = shapes.gable_walls("shed", 8000, 6000, 45, 250, low_side="-y")
    assert [w["side"] for w in shed] == ["-x", "+x", "+y"]
    high = shed[2]
    assert high["length"] == 7500 and high["height"] == pytest.approx(5750)  # at its inner face, so it stays under the roof
    assert shapes.gable_walls("hip", 8000, 6000, 45, 250) == []


@pytest.mark.parametrize("pitch", [0, 3, 80])
def test_silly_pitches_are_refused(pitch):
    with pytest.raises(ValueError, match="pitch"):
        shapes.roof("gable", 8000, 6000, pitch, 200, 0)
