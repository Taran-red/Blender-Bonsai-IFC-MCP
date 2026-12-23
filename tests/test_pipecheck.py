"""The verifier's own measuring of pipe runs (blender/pipecheck.py): what is open where, what joins what, and the sizes. The
meshes are made by the tests, not by the generator."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipecheck as pc  # noqa: E402
from pipemesh import counterbore, flange_mesh, joined, lathe, reducer, shoulder, tube  # noqa: E402

X, Y, Z = np.eye(3)
OD, WALL = 114.3, 3.6
BORE = OD - 2 * WALL


def pipe(at, way, long, od=OD, bore=BORE):
    return tube(at, way, long, od, bore)


def bend(at, way_in, way_out, radius, degrees=90, od=OD, bore=BORE, n=48):
    """A bend from `at`, leaving along way_in and turning towards way_out."""
    way_in, way_out = np.asarray(way_in, float), np.asarray(way_out, float)
    centre, side = np.asarray(at, float) + way_out * radius, np.cross(way_in, way_out)
    rings = []
    for t in np.radians(np.linspace(0, degrees, n + 1)):
        out = -way_out * np.cos(t) + way_in * np.sin(t)
        a = np.linspace(0, 2 * np.pi, 72, endpoint=False)
        rings.append([centre + out * radius + (np.outer(np.cos(a), out) + np.outer(np.sin(a), side)) * d / 2 for d in (od, bore)])
    verts = np.vstack([np.vstack(r) for r in rings])
    faces, m = [], 72
    for s in range(n):
        for i in range(m):
            j = (i + 1) % m
            for shell, flip in ((0, False), (m, True)):
                a, b = 2 * m * s + shell + i, 2 * m * s + shell + j
                c, d = b + 2 * m, a + 2 * m
                faces += [(a, c, b), (a, d, c)] if flip else [(a, b, c), (a, c, d)]
    for s, flip in ((0, True), (n, False)):
        for i in range(m):
            j, o = (i + 1) % m, 2 * m * s
            quad = [(o + i, o + j, o + m + j), (o + i, o + m + j, o + m + i)]
            faces += [q[::-1] for q in quad] if flip else quad
    return verts, np.array(faces)


def test_a_pipe_is_open_at_both_ends():
    got = sorted(pc.mouths(*pipe((0, 0, 0), X, 1000)), key=lambda m: m["at"][0])
    assert len(got) == 2 and np.allclose(got[0]["facing"], -X, atol=1e-6) and np.allclose(got[1]["at"], (1000, 0, 0), atol=0.01)
    assert got[1]["od"] == pytest.approx(OD, abs=0.2) and got[1]["bore"] == pytest.approx(BORE, abs=0.2)


def test_a_flange_is_open_at_its_face_and_its_neck_and_shows_its_bolts():
    whole = joined(flange_mesh((0, 0, 0), X, 220, BORE, 20, 180, 8, 18), pipe((20, 0, 0), X, 32))
    got = sorted(pc.mouths(*whole), key=lambda m: m["at"][0])
    assert [round(m["at"][0]) for m in got] == [0, 52]
    circle, count = got[0]["bolts"]
    assert circle == pytest.approx(180, abs=1) and count == 8 and got[1]["bolts"] is None


def test_a_straight_pipe_is_measured():
    m = pc.straight(*pipe((100, 0, 0), Z, 2500), OD, WALL)
    assert m["problems"] == [] and m["length_mm"] == pytest.approx(2500, abs=0.1)
    assert "across" in " ".join(pc.straight(*pipe((0, 0, 0), Z, 2500, 88.9, 82.5), OD, WALL)["problems"])
    assert "wall" in " ".join(pc.straight(*pipe((0, 0, 0), Z, 2500, OD, OD - 12), OD, WALL)["problems"])


def test_a_bend_is_measured():
    m = pc.bend(*bend((0, 0, 0), X, Z, 152), OD, WALL)
    assert m["problems"] == [] and m["angle"] == pytest.approx(90, abs=0.2) and m["radius_mm"] == pytest.approx(152, abs=1)
    assert pc.bend(*bend((0, 0, 0), X, Z, 152, 45), OD, WALL)["angle"] == pytest.approx(45, abs=0.2)


def run():
    return {"a": pipe((0, 0, 0), X, 848), "b": bend((848, 0, 0), X, Z, 152), "c": pipe((1000, 0, 152), Z, 1848)}


def joints(parts):
    return pc.joints({k: pc.mouths(*m) for k, m in parts.items()})


def test_pieces_that_meet_are_joined_and_the_rest_is_open():
    pairs, loose = joints(run())
    assert {frozenset(p) for p in pairs} == {frozenset("ab"), frozenset("bc")}
    assert sorted((k, tuple(np.round(m["at"]))) for k, m in loose) == [("a", (0, 0, 0)), ("c", (1000, 0, 2000))]


@pytest.mark.parametrize("moved", [(5, 0, 0), (0, 3, 0), (-4, 0, 0)])
def test_a_gap_a_step_or_an_overlap_is_not_a_joint(moved):
    parts = run()
    v, f = parts["a"]
    parts["a"] = (v + moved, f)
    pairs, loose = joints(parts)
    assert {frozenset(p) for p in pairs} == {frozenset("bc")} and len(loose) == 4


def test_a_change_of_size_is_not_a_joint():
    pairs, _ = joints({"a": pipe((0, 0, 0), X, 500), "b": pipe((500, 0, 0), X, 500, 60.3, 54.5)})
    assert pairs == []


def end(at=(0, 0, 0), facing=X, od=OD, bolts=None):
    return {"at": np.array(at, float), "facing": np.array(facing, float), "od": od, "bore": BORE, "bolts": bolts, "hole": None}


def test_an_end_on_a_nozzle():
    nozzle = pipe((-250, 0, 0), X, 250, 114, 90)
    ok = pc.meets(end(facing=-X), pc.mouths(*nozzle))
    assert ok["problems"] == [] and ok["gap_mm"] < 0.1 and ok["off_centre_mm"] < 0.1
    assert "12.0 mm short" in pc.meets(end((12, 0, 0), -X), pc.mouths(*nozzle))["problems"][0]
    assert "4.0 mm off" in pc.meets(end((0, 4, 0), -X), pc.mouths(*nozzle))["problems"][0]
    turned = np.array([-np.cos(0.05), np.sin(0.05), 0])
    assert "2.9 degrees" in pc.meets(end((0, 0, 0), turned), pc.mouths(*nozzle))["problems"][0]


def test_an_end_that_is_nowhere_near_a_nozzle():
    assert "no open end" in pc.meets(end((900, 0, 0), -X), pc.mouths(*pipe((-250, 0, 0), X, 250)))["problems"][0]


def test_flanges_must_bolt_together():
    other = joined(flange_mesh((-22, 0, 0), X, 229, 102, 22, 190.5, 8, 19), pipe((-60, 0, 0), X, 38, OD, 102))
    good = pc.meets(end(facing=-X, od=230, bolts=(190.5, 8)), pc.mouths(*other))
    assert good["problems"] == [] and good["joined"] == "bolted"
    turned = {**end(facing=-X, od=230, bolts=(190.5, 8)), "hole": pc.mouths(*other)[0]["hole"] @ [[1, 0, 0], [0, np.cos(0.2), -np.sin(0.2)], [0, np.sin(0.2), np.cos(0.2)]]}
    assert "holes" in pc.meets(turned, pc.mouths(*other))["problems"][0] and "line up" in pc.meets(turned, pc.mouths(*other))["problems"][0]
    assert "bolt circle" in pc.meets(end(facing=-X, od=220, bolts=(180, 8)), pc.mouths(*other))["problems"][0]
    assert "flange" in pc.meets(end(facing=-X), pc.mouths(*other))["problems"][0]


def test_reading_the_list(tmp_path):
    p = tmp_path / "pipes.csv"
    p.write_text("Line,Item,Size,Quantity,Unit,Cut lengths (mm)\nP-1,Pipe,DN100 (114.3 x 3.6),2.696,m,1848; 848\n"
                 "P-1,Bend 90 deg,DN100,1,pcs,\n", encoding="utf-8")
    measured = {"P-1": {"pipes": [848.0, 1848.0], "bends": [90.0], "tees": 0, "flanges": 0}}
    assert pc.list_problems(pc.read_list(p), measured) == []
    measured["P-1"]["pipes"] = [848.0, 1700.0]
    assert "1848" in pc.list_problems(pc.read_list(p), measured)[0]
    measured["P-1"] = {"pipes": [848.0, 1848.0], "bends": [90.0, 90.0], "tees": 0, "flanges": 1}
    assert len(pc.list_problems(pc.read_list(p), measured)) == 2
    assert "P-2" in pc.list_problems(pc.read_list(p), {**measured, "P-2": measured["P-1"]})[-1]


def test_the_list_s_reducers_and_flange_sizes(tmp_path):
    p = tmp_path / "pipes.csv"
    p.write_text("Line,Item,Size,Quantity,Unit,Cut lengths (mm)\nP-1,Pipe,DN150 (168.3 x 4.5),1,m,1000\n"
                 "P-1,Reducer eccentric,DN150 x DN100,1,pcs,\nP-1,Flange PN16 weld neck,DN100,1,pcs,\n", encoding="utf-8")
    good = {"pipes": [1000.0], "bends": [], "tees": 0, "flanges": 1, "flange_sizes": ["DN100"], "reducers": ["eccentric DN150 x DN100"]}
    assert pc.list_problems(pc.read_list(p), {"P-1": good}) == []
    assert "reducers" in pc.list_problems(pc.read_list(p), {"P-1": {**good, "reducers": ["concentric DN150 x DN100"]}})[0]
    assert "flanges" in pc.list_problems(pc.read_list(p), {"P-1": {**good, "flange_sizes": ["DN150"]}})[0]


def test_the_list_s_valves(tmp_path):
    p = tmp_path / "pipes.csv"
    p.write_text("Line,Item,Size,Quantity,Unit,Cut lengths (mm)\nP-1,Pipe,DN100 (114.3 x 3.6),1,m,1000\n"
                 "P-1,Valve V-1 gate PN16 190 mm,DN100,1,pcs,\n", encoding="utf-8")
    good = {"pipes": [1000.0], "bends": [], "tees": 0, "flanges": 0, "valves": ["V-1 gate PN16 190 mm DN100"]}
    assert pc.list_problems(pc.read_list(p), {"P-1": good}) == []
    assert "valves" in pc.list_problems(pc.read_list(p), {"P-1": {**good, "valves": ["V-1 globe PN16 350 mm DN100"]}})[0]


# --- room to work around equipment

BOX = (np.array([0.0, 0, 50]), np.array([1000.0, 800, 2000]))


def block(lo, hi):
    lo, hi = np.array(lo, float), np.array(hi, float)
    v = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
    f = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return v, np.array(f)


def test_what_reaches_into_a_zone():
    assert pc.reaches(*block((900, 100, 0), (1500, 200, 100)), *BOX) == pytest.approx(100, abs=0.5)
    assert pc.reaches(*block((1000, 0, 0), (1500, 800, 3000)), *BOX) == 0  # stands against it
    assert pc.reaches(*block((-500, -500, -200), (3000, 3000, 0)), *BOX) == 0  # the floor
    assert pc.reaches(*pipe((-500, 400, 1000), X, 3000), *BOX) > 100  # goes right through, with no corner inside
    assert pc.reaches(*block((-10, -10, 0), (1010, 810, 2100)), *BOX) > 0  # swallows it whole


def test_zones_beside_equipment():
    lo, hi = np.array([0.0, 0, 100]), np.array([1000.0, 600, 900])
    zones = pc.zones(lo, hi, ["+x", "-y"], 800, floor=0, height=2000)
    assert [(z["side"], z["lo"].tolist(), z["hi"].tolist()) for z in zones] == [
        ("+x", [1000, 0, 20], [1800, 600, 2000]), ("-y", [0, -800, 20], [1000, 0, 2000])]


# --- the checker's own tables against the generator's: both were typed in, so a slip in either shows

def test_both_tables_say_the_same():
    import piping
    assert pc.PIPES == {d: s[:2] for d, s in piping.SIZES.items()}
    assert pc.BENDS == {d: s[2] for d, s in piping.SIZES.items()}
    assert pc.FACES == {n: {d: (f[0], f[2], f[3]) for d, f in t.items()} for n, t in piping.FLANGES.items()}


def test_a_flange_is_measured():
    whole = joined(flange_mesh((0, 0, 0), X, 220, BORE, 20, 180, 8, 18), pipe((20, 0, 0), X, 32))
    assert pc.flange(*whole, OD, WALL, "DN100") == {"standard": "PN16", "problems": []}
    other = joined(flange_mesh((0, 0, 0), X, 200, BORE, 20, 160, 8, 18), pipe((20, 0, 0), X, 32))
    assert "no DN100 flange" in pc.flange(*other, OD, WALL, "DN100")["problems"][0]


BIG, SMALL = (168.3, 159.3), (OD, BORE)  # DN150 and DN100


def test_a_reducer_is_measured():
    got = pc.reducer(*reducer((0, 0, 0), X, 140, BIG, SMALL))
    assert got["problems"] == [] and got["sizes"] == ["DN150", "DN100"] and got["style"] == "concentric"
    assert pc.reducer(*reducer((0, 0, 0), X, 140, BIG, SMALL, (0, 0, 27)))["style"] == "eccentric_flat_top"
    assert pc.reducer(*reducer((0, 0, 0), -X, 140, SMALL, BIG, (0, 0, 27)))["style"] == "eccentric_flat_bottom"


@pytest.mark.parametrize("mesh,says", [
    (reducer((0, 0, 0), X, 120, BIG, SMALL), "120 mm long, expected 140"), (reducer((0, 0, 0), X, 140, BIG, SMALL, (0, 0, 15)), "15.0 mm off"),
    (reducer((0, 0, 0), X, 140, BIG, SMALL, (0, 27, 0)), "flat side"), (reducer((0, 0, 0), X, 140, BIG, (110, 100)), "no pipe size"),
    (reducer((0, 0, 0), X, 140, BIG, (OD, 95)), "wall"), (reducer((0, 0, 0), X, 140, BIG, BIG), "same size"),
    (tube((0, 0, 0), X, 140, 168.3, 0.5), "open")])
def test_a_wrong_reducer_is_named(mesh, says):
    assert says in " ".join(pc.reducer(*mesh)["problems"])


def test_reducers_are_the_published_ones():
    """ASME B16.9 end to end lengths, by the larger end: https://www.wermac.org/fittings/dim_reducers.html"""
    import piping
    published = {20: 38, 25: 51, 32: 51, 40: 64, 50: 76, 65: 89, 80: 89, 100: 102, 125: 127, 150: 140, 200: 152, 250: 178, 300: 203}
    smallest = {20: 15, 25: 15, 32: 15, 40: 15, 50: 20, 65: 25, 80: 32, 100: 40, 125: 50, 150: 65, 200: 100, 250: 100, 300: 125}
    assert pc.REDUCERS == published
    assert piping.REDUCERS == {d: (h, smallest[d]) for d, h in published.items()}


def open_at(*mouths):
    return [{"at": np.array(a, float), "facing": np.array(w, float), "od": od, "bore": od - 2 * wall, "bolts": None, "hole": None}
            for a, w, od, wall in mouths]


def test_a_tee_is_open_three_ways():
    good = open_at(((-105, 0, 0), -X, OD, WALL), ((105, 0, 0), X, OD, WALL), ((0, 0, 89), Z, 60.3, 2.9))
    m = pc.tee(good, OD, WALL)
    assert m["problems"] == [] and np.allclose(m["way"], X) or np.allclose(m["way"], -X)
    assert "open" in pc.tee(good[:2], OD, WALL)["problems"][0]


def test_moves_are_followed():
    ends = open_at(((0, 0, 500), -X, OD, WALL), ((700, 0, 652), -Z, OD, WALL), ((700, 0, 2248), Z, OD, WALL), ((852, 0, 2400), -X, OD, WALL))
    assert pc.moves_missed(ends, [{"x": 700}, {"z": 2400}, {"at": [700, 0, 2400]}]) == []
    assert pc.moves_missed(ends, [{"x": 710}, {"at": [700, 30, 2400]}]) == ["x_mm 710", "at_mm [700, 30, 2400]"]


def test_a_face_round_a_shaft_or_at_the_bottom_of_a_hole_is_not_open():
    assert pc.mouths(*shoulder()) == []
    assert [round(m["od"]) for m in pc.mouths(*counterbore())] == [400]
    assert len(pc.mouths(*lathe((0, 0, 0), X, [(0, 0), (57, 0), (57, 250), (45, 250), (45, 20), (0, 20)]))) == 1


def test_a_raised_face_belongs_to_its_flange():
    raised = joined(flange_mesh((0, 0, 0), X, 220, 158, 18, 180, 8, 18), tube((18, 0, 0), X, 2, 158, BORE))
    front = [m for m in pc.mouths(*raised) if m["facing"] @ X > 0]
    assert len(front) == 1 and front[0]["at"][0] == pytest.approx(20) and front[0]["od"] == pytest.approx(220, abs=0.2)
    assert front[0]["bolts"][1] == 8 and front[0]["bolts"][0] == pytest.approx(180, abs=1)


def test_bend_radii_are_the_published_ones():
    """ASME B16.9 long radius elbows, centre to end in inches: https://texasflange.com/butt-weld-fittings/elbow-long-radius/"""
    inches = {15: 1.5, 20: 1.5, 25: 1.5, 32: 1.88, 40: 2.25, 50: 3, 65: 3.75, 80: 4.5, 100: 6, 125: 7.5, 150: 9, 200: 12, 250: 15, 300: 18}
    assert set(inches) == set(pc.BENDS)
    assert all(abs(pc.BENDS[d] - i * 25.4) <= 0.6 for d, i in inches.items())


# --- valves

def valve_mesh(long=190, handle=(0, 0, 200), od=220, circle=180, holes=8, bore=BORE):
    """Two flanges with a barrel between them along X, and a block out to `handle`."""
    lo, hi = np.minimum(handle, 0) - 5.0, np.maximum(handle, 0) + 5.0
    lo[0], hi[0] = long / 2 - 5, long / 2 + 5
    at = np.argmax(np.abs(handle))
    lo[at], hi[at] = sorted((np.sign(handle[at]) * 60.0, float(handle[at])))
    return joined(flange_mesh((0, 0, 0), X, od, bore, 20, circle, holes, 18), tube((20, 0, 0), X, long - 40, 131, bore),
                  flange_mesh((long - 20, 0, 0), X, od, bore, 20, circle, holes, 18), block(lo, hi))


WANT = {"kind": "gate", "standard": "PN16", "stem": Z}


def test_a_valve_is_measured():
    got = pc.valve(*valve_mesh(), OD, WALL, "DN100", WANT)
    assert got["problems"] == [] and got["length_mm"] == 190 and got["standard"] == "PN16"
    assert np.allclose(got["at"], (95, 0, 0)) and abs(got["way"] @ X) == pytest.approx(1)
    assert pc.valve(*valve_mesh(250, (0, -300, 0)), OD, WALL, "DN100", {**WANT, "length": 250, "height": 300, "stem": -Y})["problems"] == []


@pytest.mark.parametrize("mesh,want,says", [
    (lambda: valve_mesh(210), WANT, "210 mm long, expected 190"), (lambda: valve_mesh(), {**WANT, "kind": "globe"}, "190 mm long, expected 350"),
    (lambda: valve_mesh(), {**WANT, "standard": "CLASS150"}, "CLASS150"), (lambda: valve_mesh(od=200, circle=160), WANT, "no DN100 flange"),
    (lambda: valve_mesh(), {**WANT, "height": 260}, "200 mm high, expected 260"), (lambda: valve_mesh(handle=(0, 0, -200)), WANT, "stem"),
    (lambda: valve_mesh(bore=90), WANT, "bore"), (lambda: flange_mesh((0, 0, 0), X, 220, BORE, 20, 180, 8, 18), WANT, "20 mm long"),
    (lambda: pipe((0, 0, 0), X, 190), WANT, "two bolted faces")])
def test_a_wrong_valve_is_named(mesh, want, says):  # made in the test: a flange needs scipy, which would skip this whole file
    assert says in " ".join(pc.valve(*mesh(), OD, WALL, "DN100", want)["problems"])


def test_valve_lengths_are_the_published_ones():
    """PN16: EN 558 series 14 (gate), 1 (globe, check) and 27 (ball), as on
    https://wissen.buschjostventile.de/en/valve-design/flanged-connection (to DN200) and in table 2 of
    https://cdn.australianpipelinevalve.com.au/wpblob99a4365f49/wp-content/uploads/2023/04/Valve-Face-to-Face-Dimension-Comparison.pdf
    Class 150: ASME B16.10, https://www.wermac.org/valves/dim_valves_ff.html (its table has no short ball valve in NPS 5)."""
    import piping
    dns = [15, 20, 25, 32, 40, 50, 65, 80, 100, 125, 150, 200, 250, 300]
    globe = [130, 150, 160, 180, 200, 230, 290, 310, 350, 400, 480, 600, 730, 850]
    inch = [108, 117, 127, 140, 165, 178, 190, 203, 229, 254, 267, 292, 330, 356]
    lift = [108, 117, 127, 140, 165, 203, 216, 241, 292, 356, 406, 495, 622, 698]
    published = {"PN16": {"gate": [115, 120, 125, 130, 140, 150, 170, 180, 190, 200, 210, 230, 250, 270], "globe": globe, "check": globe,
                          "ball": [115, 120, 125, 130, 140, 150, 170, 180, 190, 325, 350, 400, 450, 500]},
                 "CLASS150": {"gate": inch, "globe": lift, "check": [330 if d == 125 else 356 if d == 150 else v for d, v in zip(dns, lift)],
                              "ball": [None if d == 125 else v for d, v in zip(dns, inch)]}}
    for table in (pc.VALVES, piping.VALVES):
        assert {s: {k: [t.get(d) for d in dns] for k, t in kinds.items()} for s, kinds in table.items()} == published


# --- holes

def test_a_hole_is_round_centred_and_as_wide_as_asked():
    run = [((0, 0, 0), (4000, 0, 0)), ((4000, 0, 0), (4000, 0, 3000))]
    drum = lambda y=0, r=82.15, z=0: tube((1850, y, z), X, 300, 2 * r, 2 * r - 0.1)[0]  # noqa: E731
    assert pc.hole(drum(), run, 114.3, 25) == []
    assert "4 mm off" in pc.hole(drum(y=4), run, 114.3, 25)[0]
    assert "leaves 15 mm" in pc.hole(drum(r=72.15), run, 114.3, 25)[0]
    square = np.array([(x, y, z) for x in (1850, 2150) for y in (-82, 82) for z in (-82, 82)], float)
    assert "round" in pc.hole(square, run, 114.3, 25)[0]
    assert "nowhere near" in pc.hole(drum(z=900), run, 114.3, 25)[0]


# --- diagonals

def corner(at, one, two, radius=152):
    """The two open ends of a bend with its corner at `at`, going along `one` and leaving along `two`."""
    one, two = (np.asarray(v, float) / np.linalg.norm(v) for v in (one, two))
    tangent = radius * np.tan(np.arccos(np.clip(one @ two, -1, 1)) / 2)
    return [{"at": at - one * tangent, "facing": -one}, {"at": at + two * tangent, "facing": two}]


def test_a_diagonal_move_is_followed_at_45_degrees():
    move = [{"y": 1000, "diagonal": True}]
    slant = np.array([1.0, 1, 0])
    good = [*corner(np.array([2000.0, 0, 0]), X, slant), *corner(np.array([3000.0, 1000, 0]), slant, X)]
    assert pc.moves_missed(good, move, 152) == []
    assert pc.moves_missed([*good[:2], *corner(np.array([3000.0, 1000, 0]), slant, Z)], move, 152) == [], "and turns square to it"
    flat = np.array([1300.0, 1000, 0])
    wrong = [*corner(np.array([2000.0, 0, 0]), X, flat), *corner(np.array([3300.0, 1000, 0]), flat, X)]
    assert pc.moves_missed(wrong, move, 152) == ["y_mm 1000 on a diagonal"]
    short = [*good[:2], *corner(np.array([2900.0, 900, 0]), slant, X)]
    assert pc.moves_missed(short, move, 152) == ["y_mm 1000 on a diagonal"]


def test_a_joint_on_the_way_is_not_where_a_move_goes():
    ends = open_at(((0, 0, 500), -X, OD, WALL), ((548, 0, 500), X, OD, WALL), ((548, 0, 500), -X, OD, WALL), ((700, 0, 652), Z, OD, WALL))
    assert pc.moves_missed(ends, [{"x": 700}, {"x": 548}], 152) == ["x_mm 548"]
    assert pc.moves_missed(ends[:2], [{"x": 548}], 152) == [], "but the run's own end is"


def test_a_straight_move_that_turns_off_at_a_slant_is_followed():
    for slant in ((1.0, 1, 0), (1300.0, 1000, 0)):  # 45 degrees, and an odd angle
        ends = [{"at": np.array([2000 - 152 * np.tan(np.arctan2(slant[1], slant[0]) / 2), 0, 0]), "facing": X},  # the pipe before the bend
                *corner(np.array([2000.0, 0, 0]), X, slant), *corner(np.array([2000.0, 0, 0]) + np.array(slant) / slant[1] * 1000, slant, X)]
        assert pc.moves_missed(ends, [{"x": 2000}], 152) == []
        assert pc.moves_missed(ends, [{"x": 2010}, {"x": 1937}], 152) == ["x_mm 2010", "x_mm 1937"]


def test_bends_that_are_no_standard_fitting():
    assert pc.odd_bends([90.0, 45.02, 89.98]) == []
    assert pc.odd_bends([90.0, 37.57, 20.0, 37.6]) == ["20", "37.6"]


# --- supports

def block(lo, hi):
    lo, hi = np.array(lo, float), np.array(hi, float)
    v = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
    return v, np.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])


def test_a_support_touches_its_pipe():
    straights = [((0, 0, 1000), (3000, 0, 1000)), ((3200, 0, 1200), (3200, 0, 3000))]
    top = 1000 - OD / 2
    got = pc.support(*block((950, -60, 0), (1050, 60, top)), straights, OD)
    assert got["problems"] == [] and got["on"] == 0 and got["at"][0] == pytest.approx(1000) and not got["over"]
    assert "8 mm short of the pipe" in pc.support(*block((950, -60, 0), (1050, 60, top - 8)), straights, OD)["problems"][0]
    assert "10 mm into the pipe" in pc.support(*block((950, -60, 0), (1050, 60, top + 10)), straights, OD)["problems"][0]
    assert pc.support(*block((950, -60, 1000 + OD / 2), (1050, 60, 2500)), straights, OD)["over"]
    assert pc.support(*block((5950, -60, 0), (6050, 60, top)), straights, OD)["problems"] == ["is nowhere near the pipe"]


def test_how_far_supports_are_apart():
    assert pc.far_apart([3000, 6000], 9000, (True, True), 3000) == []
    assert pc.far_apart([3000, 6500], 9000, (True, True), 3000) == ["3500 mm between two supports, at most 3000"]
    assert pc.far_apart([1500, 4500], 6500, (False, False), 3000) == ["2000 mm from the last support to the open end, at most 1500"]
    assert pc.far_apart([], 2900, (True, True), 3000) == []
    assert pc.far_apart([], 1000, (False, False), 3000) == ["no support, and neither end is held"]
    assert pc.far_apart([], 4000, (True, True), 3000) == ["4000 mm from one end to the other with no support, at most 3000"]


def test_the_way_along_a_run_counts_level_pipe_only():
    pieces = {1: ("pipe", [(0, 0, 0), (1000, 0, 0)]), 2: ("bend", [(1000, 0, 0), (1152, 0, 152)], 238.8), 3: ("pipe", [(1152, 0, 152), (1152, 0, 3000)])}
    got = pc.way_along(pieces, [(2, 1), (2, 3)])
    assert [i for i, *_ in got["order"]] in ([1, 2, 3], [3, 2, 1]) and got["long"] == pytest.approx(1238.8)
    assert abs(pc.station(got, 1, (400, 0, 0)) - (400 if got["order"][0][0] == 1 else 838.8)) < 0.1


def test_the_list_counts_the_supports():
    rows = [{"Line": "P", "Item": "Pipe", "Size": "DN100 (114.3 x 3.6)", "Quantity": "1.0", "Unit": "m", "Cut lengths (mm)": "1000"},
            {"Line": "P", "Item": "Support floor", "Size": "DN100", "Quantity": "2", "Unit": "pcs", "Cut lengths (mm)": ""}]
    m = {"pipes": [1000], "bends": [], "tees": 0, "flanges": 0}
    assert pc.list_problems(rows, {"P": {**m, "supports": ["floor", "floor"]}}) == []
    assert "supports" in pc.list_problems(rows, {"P": {**m, "supports": ["floor", "wall"]}})[0]
