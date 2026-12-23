"""Where pipe supports go (blender/pipesupport.py): pure numpy, on boxes."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import pipecheck as pc  # noqa: E402
import pipesupport as ps  # noqa: E402

OD = 114.3


def box(kind, lo, hi, key="box"):
    lo, hi = np.array(lo, float), np.array(hi, float)
    v = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
    f = np.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])
    return ps.solid(key, kind, v, f)


FLOOR = box("IfcSlab", (-1000, -3000, -200), (13000, 3000, 0), "floor")
ROOF = box("IfcSlab", (-1000, -3000, 3000), (13000, 3000, 3200), "roof")
WALL = box("IfcWall", (-1000, 400, 0), (13000, 600, 3000), "wall")


def level(long, z=1000, **more):
    return [{"start": np.array([0.0, 0, z]), "end": np.array([long, 0.0, z]), "long": long, "plain": True, **more}]


def test_supports_are_spread_evenly_between_held_ends():
    got = ps.plan(level(10000), (True, True), OD, 4000, None, [FLOOR])
    assert [round(s["at"][0]) for s in got] == [3330, 6670] or np.allclose([s["at"][0] for s in got], [3333, 6667], atol=15)
    assert {s["kind"] for s in got} == {"floor"} and {s["host"] for s in got} == {"floor"}
    assert np.allclose([s["face"] for s in got], 1000), "from the pipe's middle down to the floor"


def test_an_open_end_gets_one_within_half_the_spacing():
    x = [s["at"][0] for s in ps.plan(level(6000), (False, False), OD, 4000, None, [FLOOR])]
    assert x[0] <= 2000 and 6000 - x[-1] <= 2000 and len(x) == 2
    assert ps.plan(level(1900), (True, False), OD, 4000, None, [FLOOR]) == []
    assert len(ps.plan(level(1900), (False, False), OD, 4000, None, [FLOOR])) == 1, "nothing else holds it"


def test_the_nearest_structure_holds_it_unless_the_job_says():
    assert {s["kind"] for s in ps.plan(level(9000, 2700), (True, True), OD, 4000, None, [FLOOR, ROOF])} == {"above"}
    assert {s["kind"] for s in ps.plan(level(9000, 1500), (True, True), OD, 4000, None, [FLOOR, ROOF, WALL])} == {"wall"}
    got = ps.plan(level(9000, 2700), (True, True), OD, 4000, "floor", [FLOOR, ROOF, WALL])
    assert {s["kind"] for s in got} == {"floor"}


def test_a_support_keeps_clear_of_what_is_in_its_way():
    tank = box("IfcBuildingElementProxy", (4000, -500, 0), (5000, 500, 700), "tank")
    got = ps.plan(level(9000), (True, True), OD, 4700, None, [FLOOR, tank])
    assert len(got) >= 1 and all(not 3950 < s["at"][0] < 5050 for s in got)
    pit = box("IfcSlab", (-1000, -3000, -200), (2000, 3000, 0), "floor")
    with pytest.raises(ValueError, match="nothing to hold it"):
        ps.plan(level(9000), (True, True), OD, 4000, None, [pit])


def test_a_support_inside_a_thick_wall_is_none():
    thick = box("IfcWall", (4000, -1000, 0), (5000, 1000, 3000), "thick")
    assert all(not 3950 < s["at"][0] < 5050 for s in ps.plan(level(9000), (True, True), OD, 4700, "floor", [FLOOR, thick]))


def test_only_level_plain_pipe_is_held_and_risers_do_not_count():
    riser = {"start": np.array([0.0, 0, 1000]), "end": np.array([0.0, 0, 9000]), "long": 0.0, "plain": False}
    top = {"start": np.array([0.0, 0, 9000]), "end": np.array([3000.0, 0, 9000]), "long": 3000.0, "plain": True}
    assert ps.plan([riser, top], (True, True), OD, 4000, None, [FLOOR]) == []
    fitting = [*level(4400), {"start": np.array([4400.0, 0, 1000]), "end": np.array([5000.0, 0, 1000]), "long": 600.0, "plain": False},
               {"start": np.array([5000.0, 0, 1000]), "end": np.array([9400.0, 0, 1000]), "long": 4400.0, "plain": True}]
    got = ps.plan(fitting, (True, True), OD, 4900, None, [FLOOR])
    assert all(not 4335 < s["at"][0] < 5065 for s in got) and got


def test_the_spacing_table_is_the_published_one():
    # engineeringtoolbox.com/piping-support-d_362.html, steel pipe with water, feet; sizes it leaves out (DN32, DN125) take the next smaller one's
    feet = {15: 7, 20: 7, 25: 7, 32: 7, 40: 9, 50: 10, 65: 11, 80: 12, 100: 14, 125: 14, 150: 17, 200: 19, 250: 22, 300: 23}
    for table in (ps.SPANS, pc.SPANS):
        assert set(table) == set(feet)
        assert all(0 <= feet[d] * 304.8 - table[d] < 50 for d in feet), "rounded down to 50 mm"
    inches = {15: 3 / 8, 50: 3 / 8, 65: 1 / 2, 100: 1 / 2, 150: 5 / 8, 200: 3 / 4, 300: 3 / 4}
    assert all(0 <= ps.rod(d) - inches[d] * 25.4 < 1.5 for d in inches)


def test_only_the_post_itself_counts_in_space_to_keep_free():
    """The foot plate lies under the space people walk in: a post may stand right beside it, not in it."""
    def free(edge):  # from just above the floor, up to `edge` across the pipe
        b = box("", (-1000, -900, 20), (13000, edge, 2000))
        return {**b, "key": None}
    assert len(ps.plan(level(9000, 2600), (True, True), OD, 4700, "floor", [FLOOR, free(-40)])) == 1
    with pytest.raises(ValueError, match="nothing to hold it"):
        ps.plan(level(9000, 2600), (True, True), OD, 4700, "floor", [FLOOR, free(-20)])
    pump = {**free(-40), "key": "pump"}
    with pytest.raises(ValueError, match="nothing to hold it"):
        ps.plan(level(9000, 2600), (True, True), OD, 4700, "floor", [FLOOR, pump])  # equipment keeps its distance from the plates too
