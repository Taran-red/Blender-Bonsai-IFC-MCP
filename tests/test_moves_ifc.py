"""Moving a wall of a finished building: what depends on it follows, everything else stays. Real IFC, measured from its meshes.

Needs IfcOpenShell 0.9 (Bonsai's version) like test_elements_ifc.py; skipped otherwise.
"""
import math
from pathlib import Path

import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
if tuple(int(x) for x in ifcopenshell.version.split(".")[:2]) < (0, 9):
    pytest.skip(f"needs IfcOpenShell 0.9 (this is {ifcopenshell.version})", allow_module_level=True)

import numpy as np  # noqa: E402
import ifcopenshell.api as api  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402
import ifcopenshell.validate  # noqa: E402

from test_elements_ifc import elements, matrix_mm, mesh, model  # noqa: E402
import moves  # noqa: E402
from common import Resolver  # noqa: E402

LEN, WID, T = 8000, 6000, 300


def house(roof="gable", storeys=1, between=False, **options):
    """8 x 6 m, a partition at x = 4000 with a door, a window in the south wall at x = 5000-6500, a room object on each side."""
    ifc, make = model(options.pop("version", "IFC4"), options.pop("prefix", "MILLI"))
    rect = [[0, 0], [LEN, 0], [LEN, WID], [0, WID]]
    for s in "gu"[:storeys]:
        make("slab", s + "slab", container="$" + s, outline_mm=rect, depth_mm=200)
        c = T if between else 0  # the east and west walls stand between the others
        for side, a, b in (("south", [0, 0], [LEN, 0]), ("east", [LEN, c], [LEN, WID - c]), ("north", [LEN, WID], [0, WID]), ("west", [0, WID - c], [0, c])):
            make("wall", s + side, container="$" + s, start_mm=a, end_mm=b, height_mm=2800, thickness_mm=T, align="left")
    make("wall", "part", container="$g", start_mm=[4000, T], end_mm=[4000, WID - T], height_mm=2800, thickness_mm=100)
    make("opening", "door", host="$part", offset_mm=2000, width_mm=900, height_mm=2100, fill={"ifc_class": "IfcDoor"})
    make("opening", "window", host="$gsouth", offset_mm=5000, width_mm=1500, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    make("opening", "eastwin", host="$geast", offset_mm=2000, width_mm=1200, height_mm=1200, sill_mm=900, fill={"ifc_class": "IfcWindow"})
    if roof:
        make("roof", "roof", container="$" + "gu"[storeys - 1], shape=roof, corner_mm=[0, 0], size_mm=[LEN, WID], base_mm=2800, pitch_deg=30,
             thickness_mm=200, overhang_mm=400, **({"gable_wall_mm": T} if roof != "hip" else {}), **options)
    body = next(c for c in ifc.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    for name, x0, x1 in (("left room", T, 3950), ("living", 4050, LEN - T)):
        sp = api.root.create_entity(ifc, ifc_class="IfcSpace", name=name)
        api.aggregate.assign_object(ifc, relating_object=ifc.by_type("IfcBuildingStorey")[0], products=[sp])
        api.geometry.edit_object_placement(ifc, product=sp, matrix=matrix_mm([x0, T, 0]), is_si=True)
        api.geometry.assign_representation(ifc, product=sp, representation=elements.extrusion(
            ifc, body, [[0, 0], [x1 - x0, 0], [x1 - x0, WID - 2 * T], [0, WID - 2 * T]], 2800))
    return ifc, make


def named(ifc, name):
    return next(e for e in ifc.by_type("IfcProduct") if e.Name == name)


def box(ifc, name):
    v, _ = mesh(named(ifc, name))
    return np.round(np.r_[v.min(0), v.max(0)], 1).tolist()


def boxes(ifc):
    return {e.Name: box(ifc, e.Name) for e in ifc.by_type("IfcProduct") if e.Representation}


def move(ifc, by, *names, **more):
    aliases = {f"w{i}": named(ifc, n) for i, n in enumerate(names)}
    return moves.move_wall(ifc, Resolver(ifc, {}, aliases), None, {"walls": ["$" + a for a in aliases], "by_mm": by, **more})


def grown(b, k, by):
    return [v + (by if i == k else 0) for i, v in enumerate(b)]


def test_an_outside_wall_takes_everything_that_meets_it_along():
    ifc, _ = house(roof=None, storeys=2)
    old = boxes(ifc)
    move(ifc, [1000, 0], "geast")
    new = boxes(ifc)
    for n in ("geast", "ueast", "eastwin", "Opening eastwin"):  # the wall, the one it carries, and what is in them
        assert new[n] == grown(grown(old[n], 0, 1000), 3, 1000), n
    for n in ("gsouth", "gnorth", "usouth", "unorth", "gslab", "uslab", "living"):
        assert new[n] == grown(old[n], 3, 1000), n
    for n in ("gwest", "uwest", "part", "door", "window", "Opening window", "left room"):
        assert new[n] == old[n], n
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifc, log)
    assert log.statements == []


def test_a_wall_that_now_starts_elsewhere_keeps_its_windows_where_they_were():
    ifc, _ = house(roof=None)
    old = boxes(ifc)
    move(ifc, [-1000, 0], "gwest")
    new = boxes(ifc)
    assert new["gsouth"] == grown(old["gsouth"], 0, -1000) and new["window"] == old["window"] and new["Opening window"] == old["Opening window"]
    own, _ = moves.meshes([named(ifc, "gsouth")], world=False)[named(ifc, "gsouth").id()]
    assert own[:, 0].min() == pytest.approx(0, abs=0.01)  # it still starts at its own origin, as later openings expect


def test_an_inside_wall_moves_alone_with_its_door_and_the_rooms_beside_it():
    ifc, _ = house(storeys=2)
    old = boxes(ifc)
    move(ifc, [-1000, 0], "part")
    new = boxes(ifc)
    changed = {n for n in old if new[n] != old[n]}
    assert changed == {"part", "door", "Opening door", "left room", "living"}
    assert new["living"] == grown(old["living"], 0, -1000) and new["left room"] == grown(old["left room"], 3, -1000)


def planes(ifc):
    out = {}
    for p in ue.get_parts(named(ifc, "roof")):
        v, f = mesh(p)
        n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
        n = n[np.argmax(n[:, 2])]
        out[p.Name] = v, n / np.linalg.norm(n)
    return out


def test_a_gable_end_makes_the_roof_longer():
    ifc, _ = house()
    old = boxes(ifc)
    move(ifc, [1000, 0], "geast")
    new = boxes(ifc)
    for p in ue.get_parts(named(ifc, "roof")):
        assert new[p.Name] == grown(old[p.Name], 3, 1000)
    assert new["roof Gable +x"] == grown(grown(old["roof Gable +x"], 0, 1000), 3, 1000) and new["roof Gable -x"] == old["roof Gable -x"]


def test_an_eaves_wall_lifts_the_ridge_and_keeps_the_pitch_and_the_eaves():
    ifc, _ = house()
    old, was = boxes(ifc), planes(ifc)
    move(ifc, [0, 1000], "gnorth")
    new, now = boxes(ifc), planes(ifc)
    rise = 500 * math.tan(math.radians(30))
    for n in was:
        assert np.allclose(was[n][1], now[n][1], atol=1e-6)
        assert new[n][2] == pytest.approx(old[n][2], abs=0.2) and new[n][5] == pytest.approx(old[n][5] + rise, abs=0.2)
    assert max(b[4] for n, b in new.items() if n in now) == pytest.approx(WID + 400 + 1000, abs=0.2)
    for g in ("roof Gable +x", "roof Gable -x"):
        assert new[g][4] == old[g][4] + 1000 and new[g][5] == pytest.approx(old[g][5] + rise, abs=0.2)


def test_a_hipped_roof_follows_on_its_short_side():
    ifc, _ = house("hip")
    old = boxes(ifc)
    move(ifc, [1000, 0], "geast")
    new = boxes(ifc)
    assert new["roof +x"] == grown(grown(old["roof +x"], 0, 1000), 3, 1000) and new["roof -x"] == old["roof -x"]
    assert new["roof -y"] == grown(old["roof -y"], 3, 1000)


def test_a_flat_roof_keeps_its_overhang():
    ifc, make = house(roof=None)
    make("slab", "flat", container="$g", outline_mm=[[-500, -500], [LEN + 500, -500], [LEN + 500, WID + 500], [-500, WID + 500]], depth_mm=200, top_mm=3000)
    old = boxes(ifc)
    move(ifc, [1000, 0], "geast")
    assert box(ifc, "flat") == grown(old["flat"], 3, 1000)


@pytest.mark.parametrize("wall,by,said", [
    ("geast", [-2000, 0], "window"),  # the south wall would end in its window
    ("part", [1500, 0], "window"),  # the partition would end in the window
    ("geast", [700, 700], "square"),
    ("geast", [0, 500], "square"),
    ("geast", [-7900, 0], "gsouth"),
])
def test_what_cannot_be_done_is_refused_by_name(wall, by, said):
    ifc, _ = house(roof=None)
    with pytest.raises(ValueError, match=said):
        move(ifc, by, wall)


def test_a_roof_that_slopes_one_way_only_follows_along_its_slope():
    ifc, _ = house("shed", low_side="-y")
    move(ifc, [1000, 0], "geast")
    with pytest.raises(ValueError, match="roof.*one way"):
        move(ifc, [0, 1000], "gnorth")


def test_a_curved_wall_that_meets_it_is_named():
    ifc, make = house(roof=None)
    make("wall", "bend", container="$g", start_mm=[LEN - T, 4000], through_mm=[6500, 4300], end_mm=[5500, WID - T], height_mm=2800, thickness_mm=100)
    with pytest.raises(ValueError, match="bend"):
        move(ifc, [1000, 0], "geast")


def test_a_wall_that_runs_on_in_line_must_come_along():
    ifc, make = house(roof=None)
    for n in ("geast",):
        api.root.remove_product(ifc, product=named(ifc, n))
    make("wall", "e1", container="$g", start_mm=[LEN, 0], end_mm=[LEN, 2500], height_mm=2800, thickness_mm=T, align="left")
    make("wall", "e2", container="$g", start_mm=[LEN, 2500], end_mm=[LEN, WID], height_mm=2800, thickness_mm=T, align="left")
    with pytest.raises(ValueError, match="e2"):
        move(ifc, [1000, 0], "e1")
    move(ifc, [1000, 0], "e1", "e2")
    assert box(ifc, "gslab")[3] == LEN + 1000


def test_a_square_hipped_roof_that_would_change_its_shape_is_refused():
    ifc, make = model()
    for side, a, b in (("s", [0, 0], [6000, 0]), ("e", [6000, 0], [6000, 6000]), ("n", [6000, 6000], [0, 6000]), ("w", [0, 6000], [0, 0])):
        make("wall", side, container="$g", start_mm=a, end_mm=b, height_mm=2800, thickness_mm=T, align="left")
    make("roof", "roof", container="$g", shape="hip", corner_mm=[0, 0], size_mm=[6000, 6000], base_mm=2800, pitch_deg=30, thickness_mm=200, overhang_mm=400)
    with pytest.raises(ValueError, match="roof"):
        move(ifc, [1000, 0], "e")


def test_a_file_from_another_tool_in_metres():
    ifc = ifcopenshell.open(str(Path(__file__).resolve().parents[1] / "samples" / "small-office.ifc"))
    n = {k: next(e for e in ifc.by_type(c) if e.Name.endswith(k)) for c, k in (("IfcWall", "East L1"), ("IfcWall", "East L2"), ("IfcSlab", "200 L2"), ("IfcSpace", "102"))}
    at = lambda: {k: np.round(np.r_[mesh(e)[0].min(0), mesh(e)[0].max(0)], 1).tolist() for k, e in n.items()}  # noqa: E731
    old = at()
    moves.move_wall(ifc, Resolver(ifc, {}, {"w": n["East L1"]}), None, {"walls": ["$w"], "by_mm": [1000, 0]})
    new = at()
    assert new["East L2"] == grown(grown(old["East L2"], 0, 1000), 3, 1000)
    assert new["200 L2"] == grown(old["200 L2"], 3, 1000) and new["102"] == grown(old["102"], 3, 1000)


def test_a_rectangle_stays_a_rectangle_and_the_wall_line_follows():
    ifc, _ = house(roof=None)
    south = named(ifc, "gsouth")
    solid = south.Representation.Representations[0].Items[0]
    at = ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint((LEN / 2.0, T / 2.0)), None)
    solid.SweptArea = ifc.createIfcRectangleProfileDef("AREA", None, at, float(LEN), float(T))
    plan = next(c for c in ifc.by_type("IfcGeometricRepresentationContext") if c.ContextType == "Model")
    line = ifc.createIfcPolyline([ifc.createIfcCartesianPoint((0.0, 0.0)), ifc.createIfcCartesianPoint((float(LEN), 0.0))])
    south.Representation.Representations = [*south.Representation.Representations, ifc.createIfcShapeRepresentation(plan, "Axis", "Curve2D", [line])]
    old = box(ifc, "gsouth")
    move(ifc, [1000, 0], "geast")
    assert box(ifc, "gsouth") == grown(old, 3, 1000)
    assert solid.SweptArea.is_a("IfcRectangleProfileDef") and solid.SweptArea.XDim == LEN + 1000
    axis = next(r for r in south.Representation.Representations if r.RepresentationIdentifier == "Axis")
    assert [p.Coordinates[0] for p in axis.Items[0].Points] == [0, LEN + 1000]


def test_stored_quantities_are_taken_again():
    pytest.importorskip("ifc5d")
    import ifc5d.qto as qto
    from common import quantify
    ifc, _ = house(roof=None)
    els = {named(ifc, n) for n in ("gsouth", "gslab", "living")}
    qto.edit_qtos(ifc, quantify(ifc, els, qto.rules["IFC4QtoBaseQuantities"]))
    of = lambda n, s, q: ue.get_pset(named(ifc, n), s, q)  # noqa: E731
    before = of("gsouth", "Qto_WallBaseQuantities", "Length"), of("gslab", "Qto_SlabBaseQuantities", "GrossArea")
    changed = move(ifc, [1000, 0], "geast")
    assert moves.requantify(ifc, [e.GlobalId for e in changed]) == []
    assert of("gsouth", "Qto_WallBaseQuantities", "Length") == pytest.approx(before[0] + 1000)
    assert of("gslab", "Qto_SlabBaseQuantities", "GrossArea") == pytest.approx(before[1] + 6)
    assert ue.get_psets(named(ifc, "gnorth"), qtos_only=True) == {}  # none where there were none


def test_a_beam_that_meets_the_wall_at_an_angle_is_refused():
    ifc, make = house(roof=None)
    make("beam", "brace", container="$g", start_mm=[4000, 1000], end_mm=[LEN - T / 2, 3000], top_mm=2700, profile={"shape": "rectangle", "width_mm": 100, "depth_mm": 100})
    with pytest.raises(ValueError, match="'brace' meets the wall at an angle"):
        move(ifc, [1000, 0], "geast")


def test_a_beam_from_the_wall_is_followed_at_its_start():
    ifc, make = house(roof=None)
    make("beam", "joist", container="$g", start_mm=[LEN - T, 3000], end_mm=[4000, 3000], top_mm=2700, profile={"shape": "rectangle", "width_mm": 100, "depth_mm": 100})
    was = box(ifc, "joist")
    move(ifc, [700, 0], "geast")
    assert box(ifc, "joist") == [*was[:3], was[3] + 700, *was[4:]]
