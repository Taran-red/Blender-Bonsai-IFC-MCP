"""Pipe runs as real IFC (blender/pipework.py), in millimetre and metre models and in IFC2X3, measured from their geometry with
the verifier's code. Needs IfcOpenShell 0.9 like test_elements_ifc.py; skipped otherwise."""
import math

import numpy as np
import pytest

from test_elements_ifc import model  # noqa: I001  (also puts blender/ on the path, and skips without IfcOpenShell 0.9)

import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.geom  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.util.system as us  # noqa: E402
import ifcopenshell.validate  # noqa: E402

import elements  # noqa: E402
import pipecheck as pc  # noqa: E402
import pipework  # noqa: E402
from common import Resolver, matrix_mm  # noqa: E402
from elements import model_units  # noqa: E402

KINDS = [("IFC4", "MILLI"), ("IFC4", None), ("IFC2X3", "MILLI")]


def fine(el):
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    s.set("mesher-angular-deflection", 0.2)
    s.set("mesher-linear-deflection", 0.0005)
    g = ifcopenshell.geom.create_shape(s, el).geometry
    return np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3)


class Plant:
    """A model with equipment to pipe up."""

    def __init__(self, version="IFC4", prefix="MILLI"):
        self.ifc, make = model(version, prefix)
        self.body = next(c for c in self.ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
        self.aliases = {"g": self.ifc.by_type("IfcBuildingStorey")[0], "u": self.ifc.by_type("IfcBuildingStorey")[1]}

    def equipment(self, alias, at, turn=0, flanged=None, od=114.3, bore=107.1, long=200):
        """Something with one nozzle: a hollow stub from its origin out along its own +X, `long` mm, or a flange (od, circle, n, hole)."""
        f, u = self.ifc, lambda v: float(model_units(self.ifc, v))
        circle = lambda x, y, d: f.createIfcCircle(f.createIfcAxis2Placement2D(f.createIfcCartesianPoint((u(x), u(y)))), u(d / 2))  # noqa: E731
        holes = [circle(0, 0, bore)]
        if flanged:
            od, pcd, n, hole = flanged
            holes += [circle(pcd / 2 * math.cos(a), pcd / 2 * math.sin(a), hole) for a in (np.arange(n) + 0.5) * 2 * math.pi / n]
        profile = f.createIfcArbitraryProfileDefWithVoids("AREA", None, circle(0, 0, od), holes)
        place = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0)), f.createIfcDirection((1.0, 0.0, 0.0)),
                                            f.createIfcDirection((0.0, 1.0, 0.0)))
        solid = f.createIfcExtrudedAreaSolid(profile, place, f.createIfcDirection((0.0, 0.0, 1.0)), u(long))
        el = api.root.create_entity(f, ifc_class="IfcBuildingElementProxy", name=alias)
        api.spatial.assign_container(f, relating_structure=self.aliases["g"], products=[el])
        api.geometry.edit_object_placement(f, product=el, matrix=matrix_mm(at, turn), is_si=True)
        api.geometry.assign_representation(f, product=el, representation=f.createIfcShapeRepresentation(self.body, "Body", "SweptSolid", [solid]))
        self.aliases[alias] = el
        return el

    def pipe(self, alias, **f):
        run = pipework.pipe(self.ifc, Resolver(self.ifc, {}, self.aliases), self.body, {"name": alias.upper(), "container": "$g", "size": "DN100", **f})
        self.aliases[alias] = run
        return run

    def open_ends(self, run):
        """(pairs that meet, open mouths) over a run's pieces, measured."""
        return pc.joints({p.id(): pc.mouths(*fine(p)) for p in pipework.members(run)})


def kinds(run):
    return [ue.get_predefined_type(p) or p.is_a() for p in pipework.members(run)]


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_welded_run_joins_two_nozzles(version, prefix):
    p = Plant(version, prefix)
    a, b = p.equipment("a", [0, 0, 500]), p.equipment("b", [4000, 2000, 900], 180)
    run = p.pipe("p", **{"from": {"on": "$a", "facing": "+x"}, "to": {"on": "$b", "facing": "+x"}, "via": [{"z_mm": 2400}]}, material="S235")
    pipework.finish(p.ifc)
    assert run.is_a("IfcSystem") and run.Name == "P"
    pieces = pipework.members(run)
    assert all(q.is_a("IfcFlowSegment") or q.is_a("IfcFlowFitting") for q in pieces)
    assert [m.Name for m in ue.get_materials(pieces[0])] == ["S235"]
    pairs, loose = p.open_ends(run)
    assert len(pairs) == len(pieces) - 1 and len(loose) == 2
    for _, end in loose:
        assert any(pc.meets(end, pc.mouths(*fine(e)))["problems"] == [] for e in (a, b)), end
    for q in pieces:
        m = (pc.straight if q.is_a("IfcFlowSegment") else pc.bend)(*fine(q), *pc.expected("DN100"))
        assert m["problems"] == [], (q.Name, m)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(p.ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


@pytest.mark.parametrize("version,prefix", KINDS)
def test_flanges_bolt_on_with_their_holes_in_line(version, prefix):
    p = Plant(version, prefix)
    a = p.equipment("a", [0, 0, 500], 30, flanged=(220, 180, 8, 18), long=20)
    run = p.pipe("p", **{"from": {"on": "$a", "facing": "+x"}, "to": {"at_mm": [3000, 4000, 2000], "facing": "+z"}})
    pieces = pipework.members(run)
    assert kinds(run)[0] == "CONNECTOR" or version == "IFC2X3"
    first = pc.mouths(*fine(pieces[0]))
    face = max(first, key=lambda m: m["od"])
    met = pc.meets(face, pc.mouths(*fine(a)))
    assert met["problems"] == [] and met["joined"] == "bolted"
    _, loose = p.open_ends(run)
    far = max((m for _, m in loose), key=lambda m: m["at"][2])
    assert np.allclose(far["at"], (3000, 4000, 2000), atol=0.1) and np.allclose(far["facing"], (0, 0, 1), atol=1e-3)


def test_a_branch_goes_into_a_tee():
    p = Plant()
    run = p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [3000, 0, 1000], "facing": "+x"}})
    branch = p.pipe("q", size="DN50", **{"from": {"on": "$p", "near_mm": [1200, 0, 1000], "facing": "+z"},
                                         "to": {"at_mm": [1200, 1500, 2500], "facing": "+y"}})
    assert kinds(run) == ["RIGIDSEGMENT", "JUNCTION", "RIGIDSEGMENT"] and kinds(branch) == ["RIGIDSEGMENT", "BEND", "RIGIDSEGMENT"]
    tee = pipework.members(run)[1]
    got = pc.mouths(*fine(tee))
    assert sorted(round(m["od"]) for m in got) == [60, 114, 114]
    pairs, loose = pc.joints({q.id(): pc.mouths(*fine(q)) for r in (run, branch) for q in pipework.members(r)})
    assert len(pairs) == 5 and len(loose) == 3
    assert len(p.ifc.by_type("IfcPipeSegment")) == 4  # the pipe it was cut from is gone


def test_every_joint_is_a_connection_between_ports():
    p = Plant()
    a = p.equipment("a", [0, 0, 500])
    run = p.pipe("p", **{"from": {"on": "$a", "facing": "+x"}, "to": {"at_mm": [1500, 0, 2500], "facing": "+z"}})
    pipework.finish(p.ifc)
    pieces = pipework.members(run)
    assert [q.Name for q in pieces] == ["P pipe 1", "P bend 1", "P pipe 2"]
    for one, two in zip(pieces, pieces[1:]):
        assert two in {us.get_port_element(us.get_connected_port(x)) for x in us.get_ports(one) if us.get_connected_port(x)}
    assert [r.RelatedElement for r in a.ConnectedTo] == [pieces[0]]


def test_the_nozzle_of_a_part_in_an_assembly():
    p = Plant()
    part = p.equipment("a", [1000, 0, 500])
    whole = api.root.create_entity(p.ifc, ifc_class="IfcElementAssembly", name="skid", predefined_type="NOTDEFINED")
    api.geometry.edit_object_placement(p.ifc, product=whole, matrix=matrix_mm([1000, 0, 0]), is_si=True)
    api.aggregate.assign_object(p.ifc, relating_object=whole, products=[part])
    api.geometry.edit_object_placement(p.ifc, product=part, matrix=matrix_mm([1000, 0, 500]), is_si=True)
    p.aliases["skid"] = whole
    run = p.pipe("p", **{"from": {"on": "$skid", "near_mm": [200, 0, 500], "facing": "+x"}, "to": {"at_mm": [3000, 0, 500], "facing": "+x"}})
    _, loose = p.open_ends(run)
    assert min(m["at"][0] for _, m in loose) == pytest.approx(1200, abs=0.1)


def test_a_bend_declares_what_its_angle_is_in():
    """Without a unit for angles IfcOpenShell sweeps them backwards, and other programs may read degrees."""
    p = Plant()
    assert not [u for u in p.ifc.by_type("IfcSIUnit") if u.UnitType == "PLANEANGLEUNIT"]
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [1200, 1500, 1000], "facing": "+y"}})
    assert [u.Name for u in p.ifc.by_type("IfcSIUnit") if u.UnitType == "PLANEANGLEUNIT"] == ["RADIAN"]
    assert len(p.ifc.by_type("IfcUnitAssignment")[0].Units) == 4  # and the length, area and volume units are still there


def test_heights_are_above_the_storey():
    p = Plant()
    run = p.pipe("p", container="$u", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [3000, 0, 1000], "facing": "+x"}})
    assert fine(pipework.members(run)[0])[0][:, 2].mean() == pytest.approx(4000, abs=1)


def test_mistakes_name_the_pipe_and_the_end():
    p = Plant()
    p.equipment("a", [0, 0, 500], od=60.3, bore=54.5)
    free = {"at_mm": [3000, 0, 500], "facing": "+x"}
    with pytest.raises(ValueError, match="pipe 'P'.*from.*60.3.*DN50"):
        p.pipe("p", **{"from": {"on": "$a", "facing": "+x"}, "to": free})
    with pytest.raises(ValueError, match="pipe 'P'.*from.*no nozzle"):
        p.pipe("p", **{"from": {"on": "$a", "facing": "+y"}, "to": free})


def test_the_list_covers_every_run(tmp_path):
    p = Plant()
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [3000, 0, 1000], "facing": "+x"}})
    p.pipe("q", size="DN50", **{"from": {"on": "$p", "near_mm": [1200, 0, 1000], "facing": "+z"}, "to": {"at_mm": [1200, 0, 2500], "facing": "+z"}})
    pipework.write_list(p.ifc, tmp_path / "pipes.csv")
    measured = {"P": {"pipes": [1095.0, 1695.0], "bends": [], "tees": 1, "flanges": 0}, "Q": {"pipes": [1411.0], "bends": [], "tees": 0, "flanges": 0}}
    assert pc.list_problems(pc.read_list(tmp_path / "pipes.csv"), measured) == []


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("style,up", [("concentric", 0), ("eccentric_flat_top", -27), ("eccentric_flat_bottom", 27)])
def test_a_reducer_between_a_nozzle_and_a_larger_pipe(version, prefix, style, up):
    p = Plant(version, prefix)
    a, b = p.equipment("a", [0, 0, 500], flanged=(220, 180, 8, 18), long=20), p.equipment("b", [4000, 0, 500], 180)
    run = p.pipe("p", size="DN150", **{"from": {"on": "$a", "facing": "+x", "reducer": style}, "to": {"on": "$b", "facing": "+x", "reducer": style}})
    pipework.finish(p.ifc)
    pieces = pipework.members(run)
    assert kinds(run)[1] == "TRANSITION" or version == "IFC2X3"
    assert [q.Name for q in pieces] == ["P flange 1", "P reducer 1", "P pipe 1", "P reducer 2"]
    pairs, loose = p.open_ends(run)
    assert len(pairs) == 3 and len(loose) == 2
    for _, end in loose:
        assert any(pc.meets(end, pc.mouths(*fine(e)))["problems"] == [] for e in (a, b)), end
    for q in (pieces[1], pieces[3]):
        got = pc.reducer(*fine(q))
        assert got["problems"] == [] and got["style"] == style, got
    assert pc.straight(*fine(pieces[2]), *pc.expected("DN150"))["problems"] == []
    assert fine(pieces[2])[0][:, 2].mean() == pytest.approx(500 + up, abs=0.5)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(p.ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_a_reducer_before_a_bend():
    p = Plant()
    a = p.equipment("a", [0, 0, 500])
    run = p.pipe("p", size="DN80", **{"from": {"on": "$a", "facing": "+x", "reducer": "concentric"}, "to": {"at_mm": [1500, 0, 2500], "facing": "+z"}})
    pairs, loose = p.open_ends(run)
    assert kinds(run) == ["TRANSITION", "RIGIDSEGMENT", "BEND", "RIGIDSEGMENT"] and len(pairs) == 3
    assert any(pc.meets(m, pc.mouths(*fine(a)))["problems"] == [] for _, m in loose)


def test_a_step_left_by_an_eccentric_reducer_is_explained():
    p = Plant()
    p.equipment("a", [0, 0, 500])
    p.equipment("b", [4000, 0, 500], 180)
    with pytest.raises(ValueError, match="pipe 'P'.*leg.*from: its eccentric reducer.*27 mm lower.*the same kind at both"):
        p.pipe("p", size="DN150", **{"from": {"on": "$a", "facing": "+x", "reducer": "eccentric_flat_top"},
                                     "to": {"on": "$b", "facing": "+x", "reducer": "concentric"}})


def test_an_eccentric_reducer_is_smooth_so_drawings_show_no_strips():
    p = Plant()
    p.equipment("a", [0, 0, 500])
    run = p.pipe("p", size="DN150", **{"from": {"on": "$a", "facing": "+x", "reducer": "eccentric_flat_top"}, "to": {"at_mm": [2000, 0, 473], "facing": "+x"}})
    g = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), pipework.members(run)[0]).geometry
    z, edges = np.array(g.verts).reshape(-1, 3)[:, 2], np.array(g.edges).reshape(-1, 2)
    lengthwise = np.abs(z[edges[:, 0]] - z[edges[:, 1]]) > 0.05  # metres: from one end to the other
    assert lengthwise.sum() <= 4


def place_of(port):
    import ifcopenshell.util.placement as up
    import ifcopenshell.util.unit as uu
    return up.get_local_placement(port.ObjectPlacement)[:3, 3] * uu.calculate_unit_scale(port.file) * 1000


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("kind,what", [("gate", "ISOLATING"), ("globe", "REGULATING"), ("ball", "ISOLATING"), ("check", "CHECK")])
def test_a_valve_in_a_run(version, prefix, kind, what):
    p = Plant(version, prefix)
    run = p.pipe("p", material="P235GH", valves=[{"name": "V-7", "kind": kind, "near_mm": [1500, 0, 1000]}],
                 **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [3000, 0, 1000], "facing": "+x"}})
    pipework.finish(p.ifc)
    pieces = pipework.members(run)
    assert [q.Name for q in pieces] == ["P pipe 1", "P flange 1", "V-7", "P flange 2", "P pipe 2"]
    v = pieces[2]
    assert v.is_a("IfcFlowController" if version == "IFC2X3" else "IfcValve") and ue.get_type(v).is_a("IfcValveType") and kinds(run)[2] == what
    assert not ue.get_materials(v)  # the material asked for is the pipe's
    pairs, loose = p.open_ends(run)
    assert len(pairs) == 4 and len(loose) == 2
    got = pc.valve(*fine(v), *pc.expected("DN100"), "DN100", {"kind": kind, "standard": "PN16", "stem": np.array([0, 0, 1.0])})
    assert got["problems"] == [] and np.allclose(got["at"], (1500, 0, 1000), atol=0.1)
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(p.ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_a_valve_takes_the_flanges_of_its_run():
    p = Plant()
    p.equipment("a", [0, 0, 500], flanged=(230, 190.5, 8, 19.1), long=20)
    run = p.pipe("p", valves=[{"name": "V-1", "kind": "gate", "near_mm": [1500, 0, 500], "stem": "+y", "height_mm": 420}],
                 **{"from": {"on": "$a", "facing": "+x"}, "to": {"at_mm": [3000, 0, 500], "facing": "+x"}})
    v = pipework.members(run)[3]
    want = {"kind": "gate", "standard": "CLASS150", "stem": np.array([0, 1.0, 0]), "height": 420}
    assert pc.valve(*fine(v), *pc.expected("DN100"), "DN100", want)["problems"] == []


def test_connected_ports_are_at_the_same_place():
    p = Plant()
    p.equipment("a", [0, 0, 500], flanged=(220, 180, 8, 18), long=20)
    p.equipment("b", [4000, 0, 500], 180, flanged=(220, 180, 8, 18), long=20)
    p.pipe("p", valves=[{"name": "V-1", "kind": "ball", "near_mm": [2000, 0, 500]}], **{"from": {"on": "$a", "facing": "+x"}, "to": {"on": "$b", "facing": "+x"}})
    pipework.finish(p.ifc)
    joined = [(x, us.get_connected_port(x)) for x in p.ifc.by_type("IfcDistributionPort") if us.get_connected_port(x)]
    assert len(joined) == 12
    assert [f"{a.Name} - {b.Name}" for a, b in joined if np.linalg.norm(place_of(a) - place_of(b)) > 0.1] == []


# ---- holes through walls and floors

def wall(p, name="W", start=(2000, -1000), end=(2000, 1000), thick=200, height=3000):
    el = elements.wall(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
        "name": name, "container": "$g", "start_mm": list(start), "end_mm": list(end), "height_mm": height, "thickness_mm": thick})
    p.aliases[name.lower()] = el
    return el


def straight_through(p, z=1500, **f):
    return p.pipe("p", **{"from": {"at_mm": [0, 0, z], "facing": "-x"}, "to": {"at_mm": [4000, 0, z], "facing": "+x"}, **f})


def cut_by(host):
    return [r.RelatedOpeningElement for r in host.HasOpenings]


@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_round_hole_is_cut_where_the_pipe_goes_through_a_wall(version, prefix):
    p = Plant(version, prefix)
    w = wall(p)
    straight_through(p, hole_margin_mm=25)
    pipework.finish(p.ifc)
    hole, = cut_by(w)
    v = fine(hole)[0]
    assert np.allclose((v.min(0) + v.max(0))[1:] / 2, [0, 1500], atol=0.5), "centred on the pipe"
    assert np.allclose(np.ptp(v, axis=0)[1:], 114.3 + 50, atol=1)
    assert v[:, 0].min() < 1900 and v[:, 0].max() > 2100, "right through"
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(p.ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_no_hole_unless_the_job_asks():
    p = Plant()
    w = wall(p)
    straight_through(p)
    pipework.finish(p.ifc)
    assert cut_by(w) == []


def test_only_what_the_pipe_crosses_is_cut_also_when_it_is_made_later():
    p = Plant()
    straight_through(p, hole_margin_mm=25)
    near, far, beside = wall(p, "A", (1000, -1000), (1000, 1000)), wall(p, "B", (3000, -1000), (3000, 1000)), wall(p, "C", (0, 500), (4000, 500))
    pipework.finish(p.ifc)
    assert [len(cut_by(x)) for x in (near, far, beside)] == [1, 1, 0]


def test_a_hole_that_is_already_there_is_enough():
    p = Plant()
    w = wall(p)
    elements.opening(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
        "name": "mine", "host": "$w", "offset_mm": 850, "sill_mm": 1350, "width_mm": 300, "height_mm": 300})
    straight_through(p, hole_margin_mm=25)
    pipework.finish(p.ifc)
    assert len(cut_by(w)) == 1


def test_a_riser_goes_through_a_floor():
    p = Plant()
    s = elements.slab(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {
        "name": "S", "container": "$u", "outline_mm": [[-1000, -1000], [1000, -1000], [1000, 1000], [-1000, 1000]], "depth_mm": 200})
    p.pipe("p", **{"from": {"at_mm": [0, 0, 500], "facing": "-z"}, "to": {"at_mm": [0, 0, 4500], "facing": "+z"}}, hole_margin_mm=30)
    pipework.finish(p.ifc)
    hole, = cut_by(s)
    v = fine(hole)[0]
    assert np.allclose((v.min(0) + v.max(0))[:2] / 2, 0, atol=0.5) and np.allclose(np.ptp(v, axis=0)[:2], 114.3 + 60, atol=1)


@pytest.mark.parametrize("run,says", [
    ({"from": {"at_mm": [0, 0, 1500], "facing": "-x"}, "via": [{"x_mm": 2000}], "to": {"at_mm": [4000, 3000, 1500], "facing": "+x"}}, "turns inside W"),
    ({"from": {"at_mm": [2000, 0, 1500], "facing": "-x"}, "to": {"at_mm": [4000, 0, 1500], "facing": "+x"}}, "ends inside W"),
    ({"from": {"at_mm": [0, 0, 1500], "facing": "-x"}, "to": {"at_mm": [4000, 0, 1500], "facing": "+x"},
      "valves": [{"name": "V-1", "kind": "gate", "near_mm": [2000, 0, 1500]}]}, "V-1 sits inside W")])
def test_what_a_round_hole_cannot_solve_is_said(run, says):
    p = Plant()
    wall(p, end=(2000, 4000))
    p.pipe("p", **run, hole_margin_mm=25)
    with pytest.raises(ValueError, match=says):
        pipework.finish(p.ifc)


# ---- diagonals

@pytest.mark.parametrize("version,prefix", KINDS)
def test_a_diagonal_run_through_a_wall(version, prefix):
    p = Plant(version, prefix)
    w = wall(p, end=(2000, 2000))
    run = p.pipe("p", **{"from": {"at_mm": [0, 0, 1500], "facing": "-x"}, "via": [{"x_mm": 1000}, {"y_mm": 1800, "diagonal": True}],
                         "to": {"at_mm": [5000, 1800, 1500], "facing": "+x"}}, hole_margin_mm=25,
                 valves=[{"name": "V-1", "kind": "ball", "near_mm": [1400, 400, 1500]}])
    pipework.finish(p.ifc)
    pairs, loose = p.open_ends(run)
    assert len(pairs) == len(pipework.members(run)) - 1 and len(loose) == 2
    bends = [pc.bend(*fine(q), *pc.expected("DN100")) for q in pipework.members(run) if ue.get_predefined_type(q) == "BEND"]
    assert [(b["angle"], b["radius_mm"], b["problems"]) for b in bends] == [(45.0, 152.0, [])] * 2
    hole, = cut_by(w)
    straights = [[m["at"] for m in pc.mouths(*fine(q))] for q in pipework.members(run) if q.is_a("IfcFlowSegment")]
    assert pc.hole(fine(hole)[0], straights, 114.3, 25) == []
    ends = [m for q in pipework.members(run) for m in pc.mouths(*fine(q))]
    assert pc.moves_missed(ends, [{"x": 1000}, {"y": 1800, "diagonal": True}], 152) == []
    assert pc.moves_missed(ends, [{"x": 1010}, {"y": 1790, "diagonal": True}], 152) == ["x_mm 1010", "y_mm 1790 on a diagonal"]
    ways = {round(abs(float(m["facing"][1])), 3) for q in pipework.members(run) for m in pc.mouths(*fine(q))}
    assert ways == {0.0, 0.707}


# ---- supports

def slab(p, name="Floor", z=0, x=(-500, 9500), y=(-2000, 2000), thick=200):
    el = elements.slab(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {"name": name, "container": "$g", "depth_mm": thick,
                       "outline_mm": [[x[0], y[0]], [x[1], y[0]], [x[1], y[1]], [x[0], y[1]]], "top_mm": z})
    p.aliases[name.lower()] = el
    return el


def held(p, run="P"):
    return sorted((e for e in p.ifc.by_type("IfcDiscreteAccessory") if e.Name.startswith(f"{run} support")), key=lambda e: e.Name)


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("kind", ["floor", "above", "wall"])
def test_supports_touch_the_pipe_and_the_structure(version, prefix, kind):
    p = Plant(version, prefix)
    hosts = {"floor": slab(p), "above": slab(p, "Roof", 3200), "wall": wall(p, start=(-500, 700), end=(9500, 700))}
    run = p.pipe("p", **{"from": {"at_mm": [0, 0, 1500], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1500], "facing": "+x"}},
                 supports={"spacing_mm": 4000, "from": kind})
    pipework.finish(p.ifc)
    got = held(p)
    assert len(got) == 3 and kinds(run) == ["RIGIDSEGMENT"], "a support is no piece of the run"
    straights = [[m["at"] for m in pc.mouths(*fine(pipework.members(run)[0]))]]
    host = fine(hosts[kind])[0]
    side, face = {"floor": (2, host[:, 2].max()), "above": (2, host[:, 2].min()), "wall": (1, host[:, 1].min())}[kind]
    at = []
    for e in got:
        v, f = fine(e)
        m = pc.support(v, f, straights, 114.3)
        assert m["problems"] == [] and m["over"] == (kind == "above"), m
        reach = v[:, side].min() if kind == "floor" else v[:, side].max()
        assert reach == pytest.approx(face, abs=0.5), "right up to it, and no further"
        assert e.ObjectType == "PIPE SUPPORT" and ue.get_container(e) == p.aliases["g"]
        assert {r.RelatingElement for r in e.ConnectedFrom} | {r.RelatedElement for r in e.ConnectedTo} == {hosts[kind], pipework.members(run)[0]}
        at.append(m["at"][0])
    at.sort()
    assert pc.far_apart(at, 9000, (False, False), 4000) == []
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(p.ifc, log)
    assert [s for s in log.statements if "OwnerHistory" not in str(s)] == []


def test_supports_only_when_the_job_asks_and_in_the_list(tmp_path):
    p = Plant()
    slab(p)
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1000], "facing": "+x"}})
    p.pipe("q", **{"from": {"at_mm": [0, 1000, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 1000, 1000], "facing": "+x"}}, supports={})
    pipework.finish(p.ifc)
    assert held(p, "P") == [] and len(held(p, "Q")) == 3, "the table's 4250 mm for DN100"
    pipework.write_list(p.ifc, tmp_path / "pipes.csv")
    rows = pc.read_list(tmp_path / "pipes.csv")
    assert [(r["Line"], r["Item"], r["Quantity"]) for r in rows if r["Item"].startswith("Support")] == [("Q", "Support floor", "3")]


def test_a_run_that_nothing_can_hold_says_so():
    p = Plant()
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1000], "facing": "+x"}}, supports={})
    with pytest.raises(ValueError, match="pipe 'P': supports: nothing to hold it"):
        pipework.finish(p.ifc)


@pytest.mark.parametrize("version,prefix", KINDS)
def test_supports_stay_out_of_space_the_job_keeps_free(version, prefix):
    p = Plant(version, prefix)
    slab(p)
    pump = elements.slab(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {"name": "Pump", "ifc_class": "IfcFurnishingElement", "predefined_type": None, "container": "$g", "depth_mm": 500, "top_mm": 500,
                         "outline_mm": [[2000, -400], [3000, -400], [3000, 400], [2000, 400]]})
    p.aliases["pump"] = pump
    p.pipe("p", **{"from": {"at_mm": [0, 0, 2500], "facing": "-x"}, "to": {"at_mm": [9000, 0, 2500], "facing": "+x"}}, supports={"spacing_mm": 5000, "from": "floor"})
    free = pipework.kept_free(p.ifc, Resolver(p.ifc, {}, p.aliases), [{"around": "$pump", "sides": ["+x", "-x"], "distance_mm": 1000}])
    boxes = sorted((np.round(v.min(0)).tolist(), np.round(v.max(0)).tolist()) for v, _ in free)
    assert boxes == [([1000, -400, 20], [2000, 400, 2000]), ([3000, -400, 20], [4000, 400, 2000])]
    pipework.finish(p.ifc, free)
    got = held(p)
    assert got and not any(pc.reaches(*fine(e), lo, hi) for e in got for lo, hi in boxes)


# ---- a way round what a run hits

def post(p, name, at, wide=400, height=3000, base=0, container="$g"):
    el = elements.column(p.ifc, Resolver(p.ifc, {}, p.aliases), p.body, {"name": name, "container": container, "at_mm": at, "height_mm": height,
                         "base_mm": base, "profile": {"shape": "rectangle", "width_mm": wide, "depth_mm": wide}})
    p.aliases[name.lower()] = el
    return el


def hits(p):
    """The pairs of solid things that run into each other, by name."""
    tree, s = ifcopenshell.geom.tree(backend="opencascade.trianglebvh"), ifcopenshell.geom.settings()
    els = [e for e in p.ifc.by_type("IfcElement") if e.Representation and not e.is_a("IfcFeatureElement")]
    it = ifcopenshell.geom.iterator(s, p.ifc, 1, include=els)
    assert it.initialize()
    while True:
        tree.add_element(it.get())
        if not it.next():
            break
    pairs = {frozenset((h.a.id(), h.b.id())) for h in tree.clash_intersection_many(els, els, tolerance=0.001, check_all=True)}
    return {frozenset(p.ifc.by_id(i).Name.split()[0] for i in k) for k in pairs if len(k) == 2}


def blocked(version="IFC4", prefix="MILLI", via=None, storey="$g", **more):
    p = Plant(version, prefix)
    slab(p)
    post(p, "Post", [4000, 0], container=storey)
    p.pipe("p", **{"container": storey, "from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1000], "facing": "+x"}},
           **({"via": via} if via else {}), **more)
    return p


@pytest.mark.parametrize("version,prefix", KINDS)
@pytest.mark.parametrize("storey", ["$g", "$u"])
def test_a_blocked_run_gets_moves_that_go_round(version, prefix, storey):
    p = blocked(version, prefix, storey=storey)
    way = pipework.finish(p.ifc)["P"]
    assert frozenset(("P", "Post")) in hits(p) and set(way) == {"via"}
    again = blocked(version, prefix, via=way["via"], storey=storey)
    assert pipework.finish(again.ifc) == {} and frozenset(("P", "Post")) not in hits(again)
    assert all(set(m) <= {"x_mm", "y_mm", "z_mm"} for m in way["via"]) and len(way["via"]) <= 3


def test_nothing_is_suggested_for_a_run_that_is_fine():
    p = Plant()
    wall(p)
    straight_through(p)  # through a wall: a warning, and an opening is what it needs
    p.equipment("one", [0, 2000, 1000])
    p.equipment("two", [5000, 2000, 1000], turn=180)
    p.pipe("q", **{"from": {"on": "$one", "facing": "+x"}, "to": {"on": "$two", "facing": "+x"}})
    p.pipe("r", **{"from": {"on": "$q", "near_mm": [2500, 2000, 1000], "facing": "+y"}, "to": {"at_mm": [2500, 4000, 1000], "facing": "+y"}})
    assert pipework.finish(p.ifc) == {}


def two(via=None):
    p = Plant()
    slab(p)
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [6000, 0, 1000], "facing": "+x"}})
    p.pipe("q", **{"from": {"at_mm": [3000, -1800, 1000], "facing": "-y"}, "to": {"at_mm": [3000, 1800, 1000], "facing": "+y"}}, **({"via": via} if via else {}))
    return p


def test_when_two_runs_cross_the_later_one_gives_way():
    way = pipework.finish(two().ifc)
    assert set(way) == {"Q"}
    p = two(way["Q"]["via"])
    assert pipework.finish(p.ifc) == {} and not hits(p) - {frozenset(("P",)), frozenset(("Q",))}


def test_a_run_through_space_to_keep_free_gets_a_way_round_it():
    p = Plant()
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1000], "facing": "+x"}})
    free = [(np.array([[(4000, 5000)[i & 1], (-500, 500)[i >> 1 & 1], (20, 2000)[i >> 2]] for i in range(8)], float), pipework.BOX)]
    via = pipework.finish(p.ifc, free)["P"]["via"]
    p = Plant()
    run = p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [9000, 0, 1000], "facing": "+x"}}, via=via)
    assert pipework.finish(p.ifc, free) == {}
    assert not any(pc.reaches(*fine(e), free[0][0].min(0), free[0][0].max(0)) for e in pipework.members(run))


def test_no_way_round_says_so_and_a_later_error_still_carries_the_way():
    p = Plant()
    slab(p)
    post(p, "Post", [3000, 0], wide=20000, height=9000, base=-1000)
    p.pipe("p", **{"from": {"at_mm": [-9000, 0, 1000], "facing": "-x"}, "to": {"at_mm": [15000, 0, 1000], "facing": "+x"}})
    assert pipework.finish(p.ifc) == {"P": {"via": None}}
    p = blocked(supports={"spacing_mm": 4000, "from": "above"})
    with pytest.raises(ValueError, match=r"supports: nothing to hold it.*P also runs into something; a way round: \"via\": \[\{"):
        pipework.finish(p.ifc)


def test_a_valve_that_loses_its_place_is_mentioned():
    p = blocked(valves=[{"name": "V-1", "kind": "gate", "near_mm": [4000, 0, 1000]}])
    way = pipework.finish(p.ifc)["P"]
    assert way["via"] and "V-1" in way["note"]


@pytest.mark.parametrize("version,prefix", KINDS)
def test_quantities_of_a_member_without_a_material(version, prefix):
    """IfcOpenShell looks for the material's density and fell over when there is none."""
    qto = pytest.importorskip("ifc5d.qto")
    from common import quantify
    p = Plant(version, prefix)
    el = post(p, "Post", [4000, 0])
    got = quantify(p.ifc, {el}, qto.rules["IFC4QtoBaseQuantities"])[el]["Qto_ColumnBaseQuantities"]
    assert got["Length"] == pytest.approx(float(model_units(p.ifc, 3000))) and not got.get("GrossWeight")


def branched(at, via=None, far=None, **more):
    """P with a post in its way at x = 6000, and Q off it at x = `at` with a post in its own way."""
    p = Plant()
    slab(p, x=(-500, 12500), y=(-2000, 6000))
    post(p, "Post", [6000, 0])
    post(p, "Pole", [at, 3000])
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [12000, 0, 1000], "facing": "+x"}}, **({"via": via} if via else {}), **more)
    p.pipe("q", **{"from": {"on": "$p", "near_mm": [at, 0, 1000], "facing": "+y"}, "to": {"at_mm": [at, 6000, 1000], "facing": "+y"}}, **({"via": far} if far else {}))
    return p


def test_a_branch_whose_tee_stays_put_gets_its_own_way_in_the_same_go():
    ways = pipework.finish(branched(2500).ifc)
    assert set(ways) == {"P", "Q"} and all(set(w) == {"via"} for w in ways.values()), "and P needs no word about Q"
    p = branched(2500, ways["P"]["via"], ways["Q"]["via"])
    assert pipework.finish(p.ifc) == {}


def test_a_branch_of_a_line_with_a_valve_gets_its_own_way_too():
    valve = [{"name": "V-1", "kind": "gate", "near_mm": [1000, 0, 1000]}]
    ways = pipework.finish(branched(2500, valves=valve).ifc)
    assert set(ways) == {"P", "Q"} and all(set(w) == {"via"} for w in ways.values())


def test_a_branch_whose_tee_has_to_move_waits():
    ways = pipework.finish(branched(6200).ifc)
    assert "Q branches off it" in ways["P"]["note"] and ways["Q"] == {"wait": "P"}
    assert pipework.say_way("Q", ways["Q"]) == "it branches off P: move that first, then run the job again"


def beside_a_machine(via=None, machines=(2950,), tall=3000):
    """A post in the way of P; the shorter way round it lies over a low machine, where no support can stand."""
    p = Plant()
    slab(p, x=(-500, 12500), y=(-6000, 6000))
    post(p, "Post", [6000, -100], wide=1000, height=tall)
    for i, y in enumerate(machines):
        post(p, f"Machine{i}", [6000, y], wide=5000, height=700)
    p.pipe("p", **{"from": {"at_mm": [0, 0, 1000], "facing": "-x"}, "to": {"at_mm": [12000, 0, 1000], "facing": "+x"}},
           supports={"spacing_mm": 1400, "from": "floor"}, **({"via": via} if via else {}))
    return p


def test_the_way_round_can_be_held_up_too():
    way = pipework.finish(beside_a_machine().ifc)["P"]
    assert set(way) == {"via"}
    p = beside_a_machine(way["via"])
    assert pipework.finish(p.ifc) == {} and not hits(p) - {frozenset(("P",))}


def test_a_way_that_cannot_be_held_up_says_so():
    way = pipework.finish(beside_a_machine(machines=(2950, -3150), tall=9000).ifc)["P"]  # tall: or it goes over the post
    assert way["via"] and "its supports don't fit there: nothing to hold it within" in way["note"]
