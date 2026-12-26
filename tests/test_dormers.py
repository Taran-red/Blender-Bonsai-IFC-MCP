"""Where a dormer's roof, walls and hole go (blender/dormers.py), in the main slope's own axes: u along the eaves to the right as seen from
outside, n outwards, z up. No IFC here."""
import sys
from pathlib import Path

import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import dormers  # noqa: E402

RING = [(0, 0), (10000, 0), (10000, 5000), (0, 5000)]  # ridge at n = 0, eaves at n = 5000
MAIN = {"ring": RING, "z0": 6000.0, "slope": 0.8, "deep": 260.0}  # underside z = z0 - n * slope


def lay(**kw):
    args = {"shape": "gable", "width": 2000, "at": (5000, 4000), "window": (1200, 1000), "sill": 150, "head": 100, "wall": 150, "overhang": 200, "slope": None}
    return dormers.layout(MAIN, **{**args, **kw})


def under(n):
    return 6000 - 0.8 * n


def test_the_front_stands_where_asked_and_is_high_enough_for_its_window():
    d = lay()
    assert d["front"] == 4000 and (d["a"], d["b"]) == (4000, 6000)
    assert d["eaves"] == pytest.approx(under(4000) + 260 + 150 + 1000 + 100)  # roof surface, sill, window, head
    assert d["window"] == pytest.approx({"offset": 400, "sill": under(4000) + 260 + 150 - d["foot"]})


def test_a_gable_meets_the_roof_along_two_valleys():
    d = lay()
    assert [p["side"] for p in d["planes"]] == ["left", "right"]
    left = d["planes"][0]["corners"]
    ridge = d["eaves"] + 1000 * 0.8  # the main roof's pitch, unless asked otherwise
    top = min(left, key=lambda p: p[1])
    assert top == pytest.approx((5000, (6000 - ridge) / 0.8, ridge))
    for u, n, z in left:
        assert z == pytest.approx(d["eaves"] + (u - 4000) * 0.8)
    hole = shapely.Polygon(d["hole"])
    assert hole.bounds == pytest.approx((3800, top[1], 6200, 4000))
    slabs = [shapely.Polygon([p[:2] for p in q["corners"]]) for q in d["planes"]]
    assert slabs[0].intersection(slabs[1]).area < 1 and hole.difference(shapely.union_all(slabs)).area < 1


@pytest.mark.parametrize("shape, slope", [("gable", None), ("shed", 0.2)])
def test_the_overhang_runs_into_the_roof_and_leaves_one_layer_of_it(shape, slope):
    """Beside the walls the dormer's roof lies over the main one while it is clear of it, and takes its place from where they touch, up to where
    their tops meet: no upright end that shows."""
    d = lay(shape=shape, slope=slope)
    hole, slabs = shapely.Polygon(d["hole"]), [shapely.Polygon([p[:2] for p in q["corners"]]) for q in d["planes"]]
    rise = 0.8 if shape == "gable" else 0.2
    own = (lambda u, n: d["eaves"] + min(u - 4000, 6000 - u) * rise) if shape == "gable" else (lambda u, n: d["eaves"] + (4000 - n) * rise)
    for u in (3805, 3900, 3995, 6005, 6100, 6195):
        for n in range(1500, 4000, 7):
            gap, over = own(u, n) - under(n), any(s.contains(shapely.Point(u, n)) for s in slabs)
            if min(abs(gap), abs(gap - 260)) < 12:
                continue
            assert over == (gap > 0), (u, n)
            assert hole.contains(shapely.Point(u, n)) == (0 < gap < 260), (u, n)


def test_a_shed_runs_back_to_where_it_meets_the_slope():
    d = lay(shape="shed", slope=0.2)
    (plane,) = d["planes"]
    back = min(p[1] for p in plane["corners"])
    assert d["eaves"] + (4000 - back) * 0.2 == pytest.approx(under(back))
    assert d["side"][0] == pytest.approx((back, under(back)))


def test_the_sides_follow_the_roof_below_and_reach_the_roof_above():
    d = lay()
    want = [((6000 - d["eaves"]) / 0.8, d["eaves"]), (3850, under(3850)), (3850, d["eaves"])]
    assert [x for p in d["side"] for x in p] == pytest.approx([x for p in want for x in p])
    assert d["foot"] == pytest.approx(under(3850))


@pytest.mark.parametrize("change, said", [
    ({"at": (5000, 1400)}, "ridge"), ({"at": (700, 4000)}, "end"), ({"at": (5000, 4950)}, "low edge"), ({"window": (1800, 1000)}, "window"),
    ({"shape": "shed", "slope": 0.8}, "flatter"), ({"wall": 400}, "wall_mm"), ({"overhang": 2500}, "overhang"), ({"width": 3900, "window": (1200, 1400)}, "ridge")])
def test_what_does_not_fit_is_refused_and_says_what_to_change(change, said):
    with pytest.raises(ValueError, match=said):
        lay(**change)


def test_it_keeps_clear_of_other_holes_in_the_roof():
    with pytest.raises(ValueError, match="Dormer 1"):
        dormers.layout(MAIN, "gable", 2000, (5000, 4000), (1200, 1000), 150, 100, 150, 200, None, taken={"Dormer 1": shapely.box(6100, 2000, 8000, 4000)})
    dormers.layout(MAIN, "gable", 2000, (5000, 4000), (1200, 1000), 150, 100, 150, 200, None, taken={"Dormer 1": shapely.box(6600, 2000, 8000, 4000)})


def test_a_roof_window_lies_in_the_slope():
    """Its hole goes square through the slab, so underneath it is a bit further up the slope than on top."""
    w = dormers.in_slope(MAIN, 780, 1180, at=(3000, 3000))
    leans = (1 + 0.8 ** 2) ** 0.5
    run, thick = 1180 / leans, 260 / leans
    top = [(2610, 3000 + run / 2), (3390, 3000 + run / 2), (3390, 3000 - run / 2), (2610, 3000 - run / 2)]
    assert [x for p in w["corners"] for x in p[:2]] == pytest.approx([x for p in top for x in p])
    assert all(z == pytest.approx(under(n) + 260) for _, n, z in w["corners"])
    assert w["thick"] == pytest.approx(thick)
    assert shapely.Polygon(w["hole"]).bounds == pytest.approx((2610, 3000 - run / 2 - thick * 0.8 / leans, 3390, 3000 + run / 2))
    with pytest.raises(ValueError, match="ridge"):
        dormers.in_slope(MAIN, 780, 1180, at=(3000, 700))
