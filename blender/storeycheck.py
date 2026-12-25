"""Is the new storey what the old model says it should be? From measured meshes only: how high a storey has to stand over the
walls below, what has to go up with the roof, and that every wall, floor, room, window and inner door of the storey it was made
from is there once more, that much higher. Shares nothing with storeys.py.
"""
import collections

import numpy as np
import shapely

import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

import movecheck as mc

NEAR, FAR = 1.0, 25.0  # mm
KINDS = ("IfcWall", "IfcSlab", "IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcCovering", "IfcSpace")


def read(ifc):
    """The measured shapes, which storey and whole each belongs to, and the storeys' levels."""
    mm = uu.calculate_unit_scale(ifc) * 1000
    shapes, levels = mc.measure(ifc), {}
    for s in ifc.by_type("IfcBuildingStorey"):
        z = float(up.get_local_placement(s.ObjectPlacement)[2, 3]) * mm if s.ObjectPlacement else None
        said = s.Elevation * mm if s.Elevation is not None else None
        levels[s.GlobalId] = {"name": s.Name or s.GlobalId, "z": z if z is not None else said or 0.0, "Elevation": said}
    for g, m in shapes.items():
        e = whole = ifc.by_guid(g)
        while (over := ue.get_aggregate(whole)) is not None and over.is_a("IfcElement"):
            whole = over
        m["whole"], m["roof"] = whole.GlobalId, whole.is_a("IfcRoof") or ue.get_predefined_type(e) == "ROOF"
        at = ue.get_container(whole) or ue.get_aggregate(whole)
        m["in"] = at.GlobalId if at is not None else None
        m["outdoors"] = at is not None and at.is_a("IfcSite")
        m["fills"] = bool(getattr(e, "FillsVoids", ()))
        if e.is_a("IfcFeatureElement") and m["host"] in shapes:
            m["in"] = None
        m["filled_by"] = [r.RelatedBuildingElement.GlobalId for r in getattr(e, "HasFillings", ())]
    for m in shapes.values():
        if m["kind"] == "opening" and m["host"] in shapes:
            m["in"], m["whole"] = shapes[m["host"]]["in"], shapes[m["host"]]["whole"]
    return {"shapes": shapes, "levels": levels}


def _ends(m):
    return float(m["v"][:, 2].min()), float(m["v"][:, 2].max())


def _apart(want, got):
    """The furthest any corner of one is from the nearest corner of the other, mm."""
    if want.shape == got.shape and np.abs(want - got).max() < NEAR:
        return float(np.abs(want - got).max())
    a, b = np.unique(np.round(want, 1), axis=0), np.unique(np.round(got, 1), axis=0)
    if len(a) > 2000 or len(b) > 2000:
        return float(max(np.abs(a.min(0) - b.min(0)).max(), np.abs(a.max(0) - b.max(0)).max()))
    d = np.linalg.norm(a[:, None] - b[None], axis=2)
    return float(max(d.min(1).max(), d.min(0).max()))


def _footprint(models):
    flat = [m["v"][m["t"]][:, :, :2] for m in models]
    if not flat:
        return shapely.Polygon()
    t = np.concatenate(flat)
    return shapely.union_all(shapely.polygons(t[mc._area(t) > 1]), grid_size=0.01)


def _indoors(walls):
    """The area the walls close in, with the walls themselves (holes for doors are not in these shapes)."""
    ring = _footprint(walls).buffer(FAR, join_style="mitre")
    parts = getattr(ring, "geoms", [ring])
    return shapely.union_all([shapely.Polygon(p.exterior) for p in parts if not p.is_empty]).buffer(-FAR, join_style="mitre")


def _leads(door, wall, indoors):
    """"out", "in", or None when the walls don't close in a building on either side."""
    c = np.cross(wall["v"][wall["t"][:, 1]] - wall["v"][wall["t"][:, 0]], wall["v"][wall["t"][:, 2]] - wall["v"][wall["t"][:, 0]])
    c = c[np.abs(c[:, 2]) < 0.1 * np.linalg.norm(c, axis=1)]
    n = c[np.argmax(np.linalg.norm(c, axis=1))][:2]
    n = n / np.linalg.norm(n)
    at, faces = (door["v"].min(0) + door["v"].max(0))[:2] / 2, wall["v"][:, :2] @ n
    here = [indoors.contains(shapely.Point(at + n * (d - at @ n))) for d in (faces.max() + 200, faces.min() - 200)]
    return "in" if all(here) else "out" if any(here) else None


def compare(old, new, step):
    """step: {"storey": the new one, "copies": {old: new}, "left": [not copied], "free": [what later steps changed]}, all GlobalIds."""
    was, now, out, free = old["shapes"], new["shapes"], [], set(step.get("free", ()))
    levels, copies, left = old["levels"], step["copies"], set(step["left"])
    top = new["levels"].get(step["storey"])
    if top is None:
        return {"problems": ["the new storey isn't in the model"], "warnings": [], "by": 0.0, "copied": {}, "raised": [], "from": None}

    def stands(s):  # the storey's walls that start near its floor
        return [m for m in was.values() if m["kind"] == "IfcWall" and m["in"] == s and _ends(m)[0] < levels[s]["z"] + 1000]

    walled = sorted((s for s in levels if stands(s)), key=lambda s: levels[s]["z"])
    like = walled[-1]
    z, walls = levels[like]["z"], stands(like)
    by, head = top["z"] - z, max(_ends(m)[1] for m in walls)
    # how high: the floor goes over these walls as the old floor lies over the walls below it, or straight onto them
    floors = [m for m in was.values() if m["kind"] == "IfcSlab" and m["in"] == like and not m["tilted"] and not m["roof"] and _ends(m)[0] < z + 500]
    if floors:
        under = min(_ends(m)[0] for m in floors)
        gap = z - max(_ends(m)[1] for m in stands(walled[-2])) if len(walled) > 1 else z - under
        if abs(head + gap - z - by) > NEAR:
            out.append(f"'{top['name']}' is {by:.0f} mm above '{levels[like]['name']}', but the walls and floors want {head + gap - z:.0f} mm")
    else:
        out.append(f"'{levels[like]['name']}' has no floor, so '{top['name']}' has none")
    for s, at in new["levels"].items():
        if at["Elevation"] is not None and abs(at["Elevation"] - at["z"]) > NEAR and (s not in levels or levels[s]["Elevation"] is not None and abs(levels[s]["Elevation"] - levels[s]["z"]) <= NEAR):
            out.append(f"the storey '{at['name']}' says its Elevation is {at['Elevation']:.0f} mm, but it is at {at['z']:.0f}")
        if s in levels:
            want = levels[s]["z"] + (by if levels[s]["z"] > z + 1 else 0)
            if abs(at["z"] - want) > NEAR:
                out.append(f"the storey '{at['name']}' is at {at['z']:.0f} mm, it should be at {want:.0f}")
    # what goes up
    ends = {}
    for m in was.values():
        if m["kind"] != "opening" and not m["fills"]:
            a, b = ends.get(m["whole"], (np.inf, -np.inf))
            ends[m["whole"]] = min(a, _ends(m)[0]), max(b, _ends(m)[1])
    sloping = {m["whole"] for m in was.values() if m["tilted"]}

    def goes_up(m):
        if m["host"] in was and (m["kind"] == "opening" or m["fills"]):
            return goes_up(was[m["host"]])
        if m["outdoors"]:
            return False
        a, b = ends[m["whole"]]
        return m["in"] in levels and levels[m["in"]]["z"] > z + 1 or (a + b) / 2 > head or m["whole"] in sloping and b > head + FAR

    lift, raised, stay = np.array([0.0, 0.0, by]), [], {}
    for g, m in was.items():
        if g not in now or g in free:
            continue
        rises = goes_up(m)
        off = _apart(m["v"] + (lift if rises else 0), now[g]["v"])
        if rises:
            raised.append(g)
            if m["in"] == like and m["kind"] != "opening" and not m["fills"] and now[g]["in"] != step["storey"]:
                out.append(f"{m['name']} is above the new storey's walls, but belongs to {_where(new, now[g]['in'])}")
        else:
            stay[g] = m
        if off > NEAR:
            still = rises and _apart(m["v"], now[g]["v"]) <= NEAR
            out.append(f"{m['name']} stayed where it was; it should be {by:.0f} mm higher" if still else
                       f"{m['name']} is {off:.0f} mm from where it should be" + (f", {by:.0f} mm up" if rises else ": it should have stayed"))
    # what has to be there again
    fresh = {g: m for g, m in now.items() if g not in was and g not in free}
    by_class = collections.defaultdict(list)
    for g, m in fresh.items():
        by_class[m["class"]].append(g)
    indoors, twins, copied = _indoors(walls), {}, collections.Counter()
    for g, m in stay.items():
        if m["in"] != like and not (m["fills"] and was.get(m["host"], {}).get("in") == like):
            continue
        host = was.get(m["host"])
        doors = [was[d] for d in ([g] if m["fills"] else m["filled_by"]) if was.get(d, {}).get("class", "").startswith("IfcDoor")]
        leads = _leads(doors[0], host, indoors) if doors and host else "in"
        needed = (m["kind"] in KINDS or m["fills"] or m["kind"] == "opening") and leads == "in"
        twin = next((x for x in by_class[m["class"]] if x not in twins and _apart(m["v"] + lift, now[x]["v"]) <= NEAR), None)
        if twin is None:
            if needed:
                out.append(f"{m['name']} isn't copied to '{top['name']}'" + (f": the nearest is {_apart(m['v'] + lift, now[copies[g]]['v']):.0f} mm off" if copies.get(g) in now else ""))
            continue
        twins[twin] = g
        t = now[twin]
        if leads == "out":
            out.append(f"{t['name']} leads outside, with nothing to step onto")
        if t["in"] != step["storey"]:
            out.append(f"{t['name']} belongs to {_where(new, t['in'])}, not to '{top['name']}'")
        if m["host"] in was and twins.get(t["host"]) != m["host"] and copies.get(m["host"]) != t["host"]:
            out.append(f"{t['name']} isn't in the copy of {was[m['host']]['name']}")
        if m["kind"] != "opening":
            copied[t["class"].replace("StandardCase", "")] += 1
    out += [f"{fresh[g]['name']} is new, but isn't {by:.0f} mm above anything of '{levels[like]['name']}'" for g in fresh if g not in twins and g in copies.values()]
    warnings = []
    ways = [_ends(m) for m in now.values() if m["class"].startswith(("IfcStair", "IfcRamp", "IfcTransport"))]
    if not any(a < z + 300 and b > top["z"] - 400 for a, b in ways):
        warnings.append(f"no stair leads up to '{top['name']}'")
    return {"problems": out, "warnings": warnings, "by": by, "from": like, "copied": dict(copied), "raised": raised, "twins": {o: n for n, o in twins.items()}, "left": sorted(left)}


def _where(model, s):
    return f"'{model['levels'][s]['name']}'" if s in model["levels"] else "no storey"


def unlike(ifc, twins):
    """Copies whose type, material, look or properties differ from what they were made from."""
    def of(g):
        e = ifc.by_guid(g)
        kind, stuff = ue.get_type(e), ue.get_material(e)
        look = sorted(s.id() for x in (ifc.traverse(e.Representation) if e.Representation else ()) for y in getattr(x, "StyledByItem", ()) for s in y.Styles)
        sets = {n: {k: v for k, v in p.items() if k != "id"} for n, p in ue.get_psets(e, psets_only=True).items()}
        layers = [(getattr(m, "Name", None)) for m in ue.get_materials(e)] if stuff is not None else []
        return {"type": kind.GlobalId if kind else None, "material": layers, "look": look, "properties": sets}
    out = []
    for o, n in twins.items():
        a, b = of(o), of(n)
        out += [f"{ifc.by_guid(n).Name} has another {k} than {ifc.by_guid(o).Name}" for k in a if a[k] != b[k]]
    return out


def new_collisions(pairs_was, pairs_now, old, new, copies):
    """Pairs that run into each other now, didn't before, and aren't the old building's own habit one storey down."""
    origin = {n: o for o, n in copies.items()}
    kind = lambda g: old["shapes"][g]["class"].replace("StandardCase", "")  # noqa: E731
    habits = {frozenset(p) for p in pairs_was}
    below = {(a, kind(b)) for p in pairs_was for a, b in (p, p[::-1])}
    out = []
    for a, b in sorted(pairs_now - pairs_was):
        x, y = origin.get(a, a), origin.get(b, b)
        if x == y or frozenset((x, y)) in habits or x in old["shapes"] and y in old["shapes"] and ((x, kind(y)) in below or (y, kind(x)) in below):
            continue
        if mc.depth(new["shapes"][a], new["shapes"][b]) > NEAR:
            out.append((a, b))
    return out
