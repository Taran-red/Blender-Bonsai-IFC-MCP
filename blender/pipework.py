"""Pipe runs as IFC: one system (IfcDistributionSystem, IfcSystem in IFC2X3) per run, whose members are its pipes, bends, tees,
reducers, flanges and valves, each a solid of its own with a shared type. The numbers come from piping.py; the verifier measures with pipecheck.py.

An end is on a piece of equipment made or loaded earlier (its nozzle is found from its geometry), a tee on an earlier run of this
job, or free. finish() numbers the pieces and connects them through ports once the job's features are done, because a later branch
cuts a tee into an earlier run.
"""
import csv
import json
import math
import multiprocessing

import numpy as np
import ifcopenshell.api as api
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.api.system
import ifcopenshell.api.type
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.unit as uu

import piperoute
import pipesupport
import piping
from elements import OPENING_PAD_MM, contain, declare_radians, model_units, num, set_kind, world_si

RUNS = {}  # GlobalId of a run's system -> its numbers and the GlobalIds of its pieces, in order
KINDS = {"pipe": ("Segment", "RIGIDSEGMENT"), "bend": ("Fitting", "BEND"), "tee": ("Fitting", "JUNCTION"), "flange": ("Fitting", "CONNECTOR"),
         "reducer": ("Fitting", "TRANSITION")}
VALVES = {"gate": "ISOLATING", "globe": "REGULATING", "ball": "ISOLATING", "check": "CHECK"}


def members(system):
    """A run's pieces in order, from its start to its end."""
    here = {e.GlobalId: e for r in system.IsGroupedBy for e in r.RelatedObjects}
    return [here[g] for g in RUNS[system.GlobalId]["els"]]


# --- solids, in the piece's own axes (mm)

def _axes(ifc, at=(0, 0, 0), axis=(0, 0, 1), ref=(1, 0, 0)):
    return ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint([float(model_units(ifc, v)) for v in at]),
                                         ifc.createIfcDirection([float(v) for v in axis]), ifc.createIfcDirection([float(v) for v in ref]))


def _flat(ifc, x=0.0, y=0.0):
    return ifc.createIfcAxis2Placement2D(ifc.createIfcCartesianPoint([float(model_units(ifc, v)) for v in (x, y)]))


def _push(ifc, profile, depth, **placed):
    return ifc.createIfcExtrudedAreaSolid(profile, _axes(ifc, **placed), ifc.createIfcDirection((0.0, 0.0, 1.0)), float(model_units(ifc, depth)))


def _outline(ifc, corners):
    pts = [ifc.createIfcCartesianPoint([float(model_units(ifc, v)) for v in c]) for c in corners]
    return ifc.createIfcArbitraryClosedProfileDef("AREA", None, ifc.createIfcPolyline([*pts, pts[0]]))


def _turn(ifc, profile, angle, centre=(0, 0, 0), way=(0, 1, 0), **placed):
    axis = ifc.createIfcAxis1Placement(ifc.createIfcCartesianPoint([float(model_units(ifc, v)) for v in centre]), ifc.createIfcDirection([float(v) for v in way]))
    return ifc.createIfcRevolvedAreaSolid(profile, _axes(ifc, **placed), axis, angle / uu.calculate_unit_scale(ifc, "PLANEANGLEUNIT"))


def _cone(ifc, p):
    """(representation type, solid) of an eccentric reducer, its far end off centre along the piece's own X. IFC4 has a tapered solid for
    it. IFC2X3 has none, so there it is made of flat faces (dark on drawings, which show every edge): both ends' circles have their
    corners at the same angles, so every side is flat."""
    aside = float(np.linalg.norm(p["end"] - p["start"] - p["way_in"] * p["length"]))
    if ifc.schema != "IFC2X3":
        ends = [ifc.createIfcCircleHollowProfileDef("AREA", s["name"], _flat(ifc, x), *(float(model_units(ifc, v)) for v in (s["od"] / 2, s["wall"])))
                for s, x in zip(p["sizes"], (0, aside))]
        return "AdvancedSweptSolid", ifc.create_entity("IfcExtrudedAreaSolidTapered", ends[0], _axes(ifc), ifc.createIfcDirection((0.0, 0.0, 1.0)),
                                                       float(model_units(ifc, p["length"])), ends[1])
    turns = 2 * math.pi * np.arange(96) / 96
    ring = lambda d, x, z: [ifc.createIfcCartesianPoint([float(model_units(ifc, v)) for v in (x + d / 2 * math.cos(t), d / 2 * math.sin(t), z)])  # noqa: E731
                            for t in turns]
    a, b = p["sizes"]
    (out0, in0), (out1, in1) = ((ring(s["od"], x, z), ring(s["od"] - 2 * s["wall"], x, z)) for s, x, z in ((a, 0, 0), (b, aside, p["length"])))

    def face(*loops):
        return ifc.createIfcFace([(ifc.createIfcFaceBound if i else ifc.createIfcFaceOuterBound)(ifc.createIfcPolyLoop(loop), True)
                                  for i, loop in enumerate(loops)])
    faces = [face(out0[::-1], in0), face(out1, in1[::-1])]
    for i in range(len(turns)):
        j = (i + 1) % len(turns)
        faces += [face([out0[i], out0[j], out1[j], out1[i]]), face([in0[j], in0[i], in1[i], in1[j]])]
    return "Brep", ifc.createIfcFacetedBrep(ifc.createIfcClosedShell(faces))


def _disc(ifc, p, size, first=0.0, **placed):
    """A flange's disc with its bore and bolt holes, the first of them at this angle from its own X."""
    across, thick, circle, count, hole, _, _ = piping.FLANGES[p["standard"]][size["dn"]]
    ring = lambda x, y, d: ifc.createIfcCircle(_flat(ifc, x, y), float(model_units(ifc, d / 2)))  # noqa: E731
    turns = first + 2 * math.pi * np.arange(count) / count
    return _push(ifc, ifc.createIfcArbitraryProfileDefWithVoids("AREA", None, ring(0, 0, across), [
        ring(0, 0, size["od"] - 2 * size["wall"]), *(ring(circle / 2 * math.cos(t), circle / 2 * math.sin(t), hole) for t in turns)]), thick, **placed)


def _valve(ifc, p):
    """A valve's shape, true in its length, flanges and height only: a barrel between two flanges and a bonnet, with a handwheel (gate,
    globe), a lever along the pipe (ball) or a cover (check). Its stem is along the piece's own X."""
    u = lambda v: float(model_units(ifc, v))  # noqa: E731
    size, long, high = p["size"], p["length"], p["height"]
    across, thick, circle, _, hole, _, _ = piping.FLANGES[p["standard"]][size["dn"]]
    bore, body = size["od"] / 2 - size["wall"], circle / 2 - 0.9 * hole  # radii
    first = math.atan2(p["hole"] @ np.cross(p["way_in"], p["stem"]), p["hole"] @ p["stem"])
    rod = lambda r: ifc.createIfcCircleProfileDef("AREA", None, _flat(ifc), u(r))  # noqa: E731
    out = {"axis": (1, 0, 0), "ref": (0, 0, 1)}  # up the stem, with the profile's X along the pipe
    wide = min(0.95 * math.sqrt(body ** 2 - bore ** 2), (long - 2 * thick) / 2)
    top = 0.08 * high
    solids = [_disc(ifc, p, size, first), _disc(ifc, p, size, first, at=(0, 0, long - thick)),
              _push(ifc, ifc.createIfcCircleHollowProfileDef("AREA", None, _flat(ifc), u(body), u(body - bore)), long - 2 * thick, at=(0, 0, thick))]
    if p["valve"] == "check":
        return [*solids, _push(ifc, rod(wide), high - top - bore, at=(bore, 0, long / 2), **out),
                _push(ifc, rod(1.25 * wide), top, at=(high - top, 0, long / 2), **out)]
    neck = 0.65 * high
    solids += [_push(ifc, rod(wide), neck - bore, at=(bore, 0, long / 2), **out),
               _push(ifc, rod(0.3 * wide), high - top - neck, at=(neck, 0, long / 2), **out)]
    if p["valve"] == "ball":
        lever = ifc.createIfcRectangleProfileDef("AREA", None, _flat(ifc), u(across), u(0.6 * wide))
        return [*solids, _push(ifc, lever, top, at=(high - top, 0, long / 2 + across / 2 - 0.3 * wide), **out)]
    return [*solids, _push(ifc, rod(0.4 * across), top, at=(high - top, 0, long / 2), **out)]


def _solids(ifc, p, size):
    """(representation type, items) of one piece."""
    u = lambda v: float(model_units(ifc, v))  # noqa: E731
    pipe = lambda s: ifc.createIfcCircleHollowProfileDef("AREA", s["name"], _flat(ifc), u(s["od"] / 2), u(s["wall"]))  # noqa: E731
    if p["kind"] == "pipe":
        return "SweptSolid", [_push(ifc, pipe(size), np.linalg.norm(p["end"] - p["start"]))]
    if p["kind"] == "bend":
        return "SweptSolid", [_turn(ifc, pipe(size), math.radians(p["angle"]), centre=(p["radius"], 0, 0))]
    if p["kind"] == "tee":
        rod = lambda d: ifc.createIfcCircleProfileDef("AREA", None, _flat(ifc), u(d / 2))  # noqa: E731
        half, up, small, spare = p["half"], p["up"], p["branch"], size["od"] / 10
        along = {"axis": (1, 0, 0), "ref": (0, 1, 0)}
        both = ifc.createIfcBooleanResult("UNION", _push(ifc, rod(size["od"]), 2 * half, at=(-half, 0, 0), **along), _push(ifc, rod(small["od"]), up))
        for bore in (_push(ifc, rod(size["od"] - 2 * size["wall"]), 2 * (half + spare), at=(-half - spare, 0, 0), **along),
                     _push(ifc, rod(small["od"] - 2 * small["wall"]), up + spare)):
            both = ifc.createIfcBooleanResult("DIFFERENCE", both, bore)
        return "CSG", [both]
    if p["kind"] == "reducer":
        if p["style"] != "concentric":
            kind, solid = _cone(ifc, p)
            return kind, [solid]
        (a, b), long = p["sizes"], p["length"]
        outline = [(a["od"] / 2 - a["wall"], 0), (a["od"] / 2, 0), (b["od"] / 2, long), (b["od"] / 2 - b["wall"], long)]
        return "SweptSolid", [_turn(ifc, _outline(ifc, outline), 2 * math.pi, axis=(0, -1, 0))]
    if p["kind"] == "valve":
        return "SweptSolid", _valve(ifc, p)
    size = p["size"]
    _, thick, _, _, _, long, neck = piping.FLANGES[p["standard"]][size["dn"]]
    bore = size["od"] - 2 * size["wall"]
    end = 0.15 * long  # straight part where it is welded to the pipe
    outline = [(bore / 2, thick), (neck / 2, thick), (size["od"] / 2, long - end), (size["od"] / 2, long), (bore / 2, long)]
    return "SweptSolid", [_disc(ifc, p, size), _turn(ifc, _outline(ifc, outline), 2 * math.pi, axis=(0, -1, 0))]


def _placed(p):
    """The piece's own axes in the world, in metres: Z along a pipe, a reducer or a valve, into a bend, out of a tee's branch, into the run at a flange."""
    if p["kind"] == "flange":
        at, z, x = p["at"], -p["facing"], p["hole"]
    elif p["kind"] == "tee":
        at, z, x = p["at"], p["facing"], p["way"]
    elif p["kind"] == "bend":
        at, z, x = p["start"], p["way_in"], p["way_out"]
    elif p["kind"] == "reducer" and p["style"] != "concentric":  # its far end is off centre along X
        at, z, x = p["start"], p["way_in"], p["end"] - p["start"]
    elif p["kind"] == "valve":
        at, z, x = p["start"], p["way_in"], p["stem"]
    else:
        at, z = p["start"], (p["end"] - p["start"]) / np.linalg.norm(p["end"] - p["start"])
        x = np.eye(3)[0 if abs(z[0]) < 0.9 else 1]
    x = x - (x @ z) * z
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, np.cross(z, x), z, np.asarray(at) / 1000
    m[np.abs(m) < 1e-12] = 0
    return m


def _openings(p):
    """Where a piece is open, start first: (point, way out)."""
    if p["kind"] == "flange":
        return [(p["at"], p["facing"]), (p["at"] - p["facing"] * p["length"], -p["facing"])]
    if p["kind"] == "tee":
        return [(p["at"] - p["way"] * p["half"], -p["way"]), (p["at"] + p["way"] * p["half"], p["way"]), (p["at"] + p["facing"] * p["up"], p["facing"])]
    way = (p["end"] - p["start"]) / np.linalg.norm(p["end"] - p["start"])
    return [(p["start"], -p.get("way_in", way)), (p["end"], p.get("way_out", way))]


def _type(ifc, p, size, material):
    ifc_class, kind = ("IfcValveType", VALVES[p["valve"]]) if p["kind"] == "valve" else ("IfcPipe{}Type".format(KINDS[p["kind"]][0]), KINDS[p["kind"]][1])
    material = None if p["kind"] == "valve" else material  # the job's material is the pipe's
    name = {"pipe": lambda: f"{size['name']} pipe {size['od']:g} x {size['wall']:g}", "bend": lambda: f"{size['name']} bend {p['angle']:.0f} deg",
            "tee": lambda: f"{size['name']} x {p['branch']['name']} tee", "flange": lambda: f"{p['size']['name']} {p['standard']} weld neck flange",
            "reducer": lambda: "{0[name]} x {1[name]} ".format(*sorted(p["sizes"], key=lambda s: -s["dn"])) + p["style"].split("_")[0] + " reducer",
            "valve": lambda: f"{size['name']} {p['valve']} valve {p['standard']} {p['length']:g} x {p['height']:g}"}[p["kind"]]()
    for t in ifc.by_type(ifc_class):
        mats = [m.Name for m in ue.get_materials(t)]
        if t.Name == name and t.PredefinedType == kind and mats == ([material] if material else []):
            return t
    made = api.root.create_entity(ifc, ifc_class=ifc_class, name=name, predefined_type=kind)
    if material:
        stuff = next((m for m in ifc.by_type("IfcMaterial") if m.Name == material), None) or api.material.add_material(ifc, name=material)
        api.material.assign_material(ifc, products=[made], type="IfcMaterial", material=stuff)
    return made


def _element(ifc, body, run, p):
    old = ifc.schema == "IFC2X3"
    if p["kind"] == "valve":
        ifc_class, kind = "IfcFlowController" if old else "IfcValve", VALVES[p["valve"]]
    else:
        what, kind = KINDS[p["kind"]]
        ifc_class = f"IfcFlow{what}" if old else f"IfcPipe{what}"
    el = api.root.create_entity(ifc, ifc_class=ifc_class, name=f"{run['name']} {p['kind']}")
    if not old:
        set_kind(el, kind)
    contain(ifc, ifc.by_guid(run["container"]), el)
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=_placed(p))
    api.type.assign_type(ifc, related_objects=[el], relating_type=_type(ifc, p, run["size"], run["material"]))
    kind, items = _solids(ifc, p, run["size"])
    api.geometry.assign_representation(ifc, product=el, representation=ifc.createIfcShapeRepresentation(body, body.ContextIdentifier, kind, items))
    return el


# --- the ends

def _point(res, p):
    return np.array([num(res, c) for c in p])


def _nozzles(ifc, el):
    """Every nozzle of an element or an assembly's parts, in its own axes (mm)."""
    s = ifcopenshell.geom.settings()
    s.set("mesher-angular-deflection", 0.2)
    s.set("mesher-linear-deflection", 0.0005)
    into, found = np.linalg.inv(world_si(ifc, el)), []
    parts = [p for p in [el, *ue.get_decomposition(el)] if getattr(p, "Representation", None)]
    if not parts:
        raise ValueError(f"{el.Name or el.is_a()} has no geometry to find a nozzle on")
    for part in parts:
        g = ifcopenshell.geom.create_shape(s, part).geometry
        m = into @ world_si(ifc, part)
        verts = (np.array(g.verts).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]) * 1000
        found += piping.rings(verts, np.array(g.faces).reshape(-1, 3))
    return piping.outermost(found)


def _end(ifc, res, body, e, size, floor):
    """One end of a run: {"at", "way" (the run leaves along it), "flange", "hole", "out", "meets", "reducer"}."""
    out = {"flange": None, "hole": None, "out": num(res, e["out_mm"]) if "out_mm" in e else None, "meets": None, "reducer": None}
    spot = lambda k: np.array([num(res, c) for c in e[k]]) if k in e else None  # noqa: E731
    lift = np.array([0, 0, floor])
    if "on" not in e:
        return {**out, "at": spot("at_mm") + lift, "way": -piping.FACINGS[e["facing"]], "flange": e.get("flange")}
    target = res.element(e["on"])
    if target.GlobalId in RUNS:
        run = RUNS[target.GlobalId]
        i, new, at = piping.tee(run["pieces"], spot("near_mm") + lift, piping.FACINGS[e["facing"]], run["size"], size)
        api.root.remove_product(ifc, product=ifc.by_guid(run["els"][i]))
        made = [_element(ifc, body, run, p) for p in new]
        api.system.assign_system(ifc, products=made, system=target)
        run["pieces"][i:i + 1], run["els"][i:i + 1] = new, [m.GlobalId for m in made]
        return {**out, "at": at, "way": piping.FACINGS[e["facing"]], "meets": next(m.GlobalId for m, p in zip(made, new) if p["kind"] == "tee")}
    ring = piping.pick_ring(_nozzles(ifc, target), e.get("facing"), spot("near_mm"))
    m = world_si(ifc, target)
    way = m[:3, :3] @ ring["facing"]
    red = piping.reducer(size, ring, e["reducer"], way) if "reducer" in e else None
    return {**out, "at": m[:3, :3] @ ring["at"] + m[:3, 3] * 1000 + (red["shift"] if red else 0), "way": way, "reducer": red,
            "flange": piping.joint(red["size"] if red else size, ring, e.get("flange")),
            "hole": m[:3, :3] @ ring["hole"] if ring["bolts"] else None, "meets": target.GlobalId}


# --- the run

def pipe(ifc, res, body, f):
    """A run of pipe from one end to the other: straight out of each nozzle, along the moves in `via`, and along the axes for the rest."""
    say = f"pipe '{f['name']}': "
    try:
        size = piping.pipe_size(f["size"], num(res, f["wall_mm"]) if "wall_mm" in f else None)
        container = res.element(f["container"])
        floor = world_si(ifc, container)[2, 3] * 1000
        ends = []
        for which in ("from", "to"):
            try:
                ends.append(_end(ifc, res, body, f[which], size, floor))
            except ValueError as exc:
                raise ValueError(f"{which}: {exc}") from None
        a, b = ends
        moves = [{"at": np.array([num(res, c) for c in m["at_mm"]]) + [0, 0, floor]} if "at_mm" in m else
                 {k.removesuffix("_mm"): v if k == "diagonal" else num(res, v) + (floor if k == "z_mm" else 0) for k, v in m.items()} for m in f.get("via", [])]
        hold = tuple((piping.FLANGES[e["flange"]][(e["reducer"]["size"] if e["reducer"] else size)["dn"]][5] if e["flange"] else 0.0)
                     + (e["reducer"]["length"] if e["reducer"] else 0.0) for e in ends)
        try:
            line = piping.route(a["at"], a["way"], b["at"], b["way"], moves, size["radius"], hold, (a["out"], b["out"]))
        except ValueError as exc:
            steps = [(which, float(e["reducer"]["shift"][2])) for which, e in zip(("from", "to"), ends) if e["reducer"]]
            moved = [f"{which}: its eccentric reducer puts the pipe {abs(up):.0f} mm {'higher' if up > 0 else 'lower'} than the nozzle"
                     for which, up in steps if up]
            raise ValueError("; ".join([str(exc), *moved]) + ("; between nozzles at one height use the same kind at both ends" if moved else "")) from None
        parts = piping.pieces(line, size, a["flange"], b["flange"], (a["hole"], b["hole"]), (a["reducer"], b["reducer"]))
        asked_valves = []
        for v in f.get("valves", []):
            asked = {"name": v["name"], "kind": v["kind"], "near": _point(res, v["near_mm"]) + [0, 0, floor], "stem": piping.FACINGS.get(v.get("stem")),
                     **{k: num(res, v[f"{k}_mm"]) for k in ("length", "height") if f"{k}_mm" in v}}
            asked["standard"] = v.get("flange") or a["flange"] or b["flange"] or "PN16"
            asked_valves.append(asked)
            i, new = piping.valve(parts, asked, size, asked["standard"])
            parts[i:i + 1] = new
    except ValueError as exc:
        raise ValueError(say + str(exc)) from None
    declare_radians(ifc)
    system = api.system.add_system(ifc)
    system.Name = f["name"]
    run = {"name": f["name"], "size": size, "container": container.GlobalId, "material": f.get("material"),
           "pieces": parts, "meets": (a["meets"], b["meets"]), "hole_margin": num(res, f["hole_margin_mm"]) if "hole_margin_mm" in f else None,
           "supports": None, "held": [], "line": line, "ends": (a, b), "hold": hold, "floor": floor,
           "valves": [], "standard": a["flange"] or b["flange"] or "PN16"}
    run["valves"] = asked_valves
    if "supports" in f:
        run["supports"] = (num(res, f["supports"]["spacing_mm"]) if "spacing_mm" in f["supports"] else pipesupport.SPANS[size["dn"]], f["supports"].get("from"))
    made = [_element(ifc, body, run, p) for p in run["pieces"]]
    api.system.assign_system(ifc, products=made, system=system)
    run["els"] = [m.GlobalId for m in made]
    RUNS[system.GlobalId] = run
    return system


def _lines(run, els):
    """A run's straight lines: [(start, way, [(from, to, kind, name)] in mm along it)]. A bend, or a step to the side, ends one."""
    out = []
    for p, el in zip(run["pieces"], els):
        if p["kind"] == "bend":
            out.append(None)
            continue
        (one, _), (two, _) = _openings(p)[:2]
        last = out[-1] if out else None
        if last is None or np.linalg.norm(np.cross(one - last[0], last[1])) > 0.5 or np.linalg.norm(np.cross(two - last[0], last[1])) > 0.5:
            last = (one, (two - one) / np.linalg.norm(two - one), [])
            out.append(last)
        last[2].append((*sorted(((one - last[0]) @ last[1], (two - last[0]) @ last[1])), p["kind"], el.Name))
    return [x for x in out if x]


def _holes(ifc, runs):
    """Cut a round hole, centred on the pipe, wherever a run that asks for it goes through a wall, floor, roof or covering. One that is
    open there already is left alone."""
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    hosts = []
    for host in (e for c in ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering") for e in ifc.by_type(c)):
        if host.Representation:
            g = ifcopenshell.geom.create_shape(s, host).geometry
            v = np.array(g.verts).reshape(-1, 3) * 1000
            hosts.append((host, v, np.array(g.faces).reshape(-1, 3), v.min(0), v.max(0)))
    for run, els in runs:
        body = els[0].Representation.Representations[0].ContextOfItems
        wide, lines = run["size"]["od"] + 2 * run["hole_margin"], _lines(run, els)
        for i, (start, way, parts) in enumerate(lines):
            long = max(q for _, q, _, _ in parts)
            box = np.sort([start, start + way * long], axis=0)
            for host, v, tri, lo, hi in hosts:
                if (box[1] < lo - 1).any() or (box[0] > hi + 1).any():
                    continue
                for a, b, slope in piping.crossings(v, tri, start, way):
                    if b < 1 or a > long - 1:
                        continue
                    say, name = f"pipe '{run['name']}': ", host.Name or host.is_a()
                    if a < -1 or b > long + 1:
                        end = (a < -1 and i == 0) or (b > long + 1 and i == len(lines) - 1)
                        raise ValueError(f"{say}it {'ends' if end else 'turns'} inside {name}, where a round hole can't help: move that "
                                         f"{'end' if end else 'turn'} out of it, or cut an opening yourself and leave out hole_margin_mm")
                    stuck = sorted((kind != "valve", n) for p, q, kind, n in parts if kind != "pipe" and q > a + 1 and p < b - 1)
                    if stuck:
                        raise ValueError(f"{say}{stuck[0][1]} sits inside {name}: move it, so that only plain pipe goes through")
                    if slope < 0.7:
                        raise ValueError(f"{say}it meets {name} at too flat an angle for a round hole: cut an opening yourself")
                    pad = OPENING_PAD_MM + wide / 2 * math.sqrt(1 - min(slope, 1) ** 2) / slope
                    op = api.root.create_entity(ifc, ifc_class="IfcOpeningElement", name=f"Hole for {run['name']}")
                    m = _placed({"kind": "pipe", "start": start + way * (a - pad), "end": start + way * (b + pad)})
                    api.geometry.edit_object_placement(ifc, product=op, matrix=m, is_si=True)
                    disc = ifc.createIfcCircleProfileDef("AREA", None, _flat(ifc), float(model_units(ifc, wide / 2)))
                    api.geometry.assign_representation(ifc, product=op, representation=ifc.createIfcShapeRepresentation(
                        body, "Body", "SweptSolid", [_push(ifc, disc, b - a + 2 * pad)]))
                    api.feature.add_feature(ifc, feature=op, element=host)


def _support(ifc, body, run, s, name):
    """One support as IFC, in its own axes: from the middle of the pipe towards what holds it."""
    od, m, far = run["size"]["od"], pipesupport.sizes(s["kind"], run["size"]["od"]), s["face"]
    u = lambda v: float(model_units(ifc, v))  # noqa: E731
    rect = lambda x, y, down=0.0: ifc.createIfcRectangleProfileDef("AREA", None, _flat(ifc, 0, down), u(x), u(y))  # noqa: E731
    t, plate = m["thick"], m["plate"]
    if s["kind"] == "floor":
        post = ifc.createIfcCircleHollowProfileDef("AREA", None, _flat(ifc), u(m["post"] / 2), u(4))
        solids = [_push(ifc, rect(0.6 * plate, od), t, at=(0, 0, od / 2)), _push(ifc, post, far - od / 2 - 2 * t, at=(0, 0, od / 2 + t)),
                  _push(ifc, rect(plate, plate), t, at=(0, 0, far - t))]
    elif s["kind"] == "above":
        ring = ifc.createIfcCircleHollowProfileDef("AREA", None, _flat(ifc), u(od / 2 + m["ring"]), u(m["ring"]))
        hung = ifc.createIfcCircleProfileDef("AREA", None, _flat(ifc), u(pipesupport.rod(run["size"]["dn"]) / 2))
        solids = [_push(ifc, ring, m["wide"], at=(-m["wide"] / 2, 0, 0), axis=(1, 0, 0), ref=(0, 1, 0)),
                  _push(ifc, hung, far - t - od / 2 - m["ring"] / 2, at=(0, 0, od / 2 + m["ring"] / 2)), _push(ifc, rect(plate, plate), t, at=(0, 0, far - t))]
    else:
        solids = [_push(ifc, rect(m["arm"], m["high"], od / 2 + m["high"] / 2), far - t + od / 2, at=(0, 0, -od / 2)),
                  _push(ifc, rect(plate, 2 * m["high"], od / 2 + m["high"]), t, at=(0, 0, far - t))]
    el = api.root.create_entity(ifc, ifc_class="IfcDiscreteAccessory", name=name, predefined_type="PIPE SUPPORT")
    contain(ifc, ifc.by_guid(run["container"]), el)
    x, y, z = pipesupport.axes(s["way"], s["to"], s["kind"])
    place = np.eye(4)
    place[:3, 0], place[:3, 1], place[:3, 2], place[:3, 3] = x, y, z, s["at"] / 1000
    place[np.abs(place) < 1e-12] = 0
    api.geometry.edit_object_placement(ifc, product=el, is_si=True, matrix=place)
    api.geometry.assign_representation(ifc, product=el, representation=ifc.createIfcShapeRepresentation(body, body.ContextIdentifier, "SweptSolid", solids))
    return el


def kept_free(ifc, res, wanted):
    """The space the job keeps free beside equipment (validation.clearance), as closed boxes in the world, in mm: no support goes there.
    From just above the floor, as the verifier measures it: a foot plate is no obstacle."""
    settings, out = ifcopenshell.geom.settings(), []
    settings.set("use-world-coords", True)
    for item in wanted:
        el = res.element(item["around"])
        parts = [p for p in [el, *ue.get_decomposition(el)] if getattr(p, "Representation", None)]
        if not parts:
            continue  # the verifier says so
        m, storey = world_si(ifc, el), ue.get_container(el)
        while storey is not None and not storey.is_a("IfcBuildingStorey"):
            storey = ue.get_aggregate(storey)
        verts = np.vstack([np.array(ifcopenshell.geom.create_shape(settings, p).geometry.verts).reshape(-1, 3) for p in parts])
        own = (verts - m[:3, 3]) @ m[:3, :3] * 1000
        floor = ((world_si(ifc, storey)[2, 3] if storey else 0) - m[2, 3]) * 1000
        for side in item["sides"]:
            k, far = "xy".index(side[1]), item["distance_mm"]
            lo, hi = np.array([*own.min(0)[:2], floor + 20]), np.array([*own.max(0)[:2], floor + item.get("height_mm", 2000)])
            lo[k], hi[k] = (hi[k], hi[k] + far) if side[0] == "+" else (lo[k] - far, lo[k])
            corners = np.array([[(lo, hi)[i >> n & 1][n] for n in range(3)] for i in range(8)])
            out.append((corners @ m[:3, :3].T + m[:3, 3] * 1000, BOX))
    return out


BOX = np.array([(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)])


def _to_hold(pieces, keys):
    """A run's pieces from start to end the way pipesupport.plan takes them."""
    parts = []
    for p, key in zip(pieces, keys):
        one, two = (at for at, _ in _openings(p)[:2])
        way, long = two - one, float(np.linalg.norm(two - one))
        if len(parts) and np.linalg.norm(two - parts[-1]["end"]) < np.linalg.norm(one - parts[-1]["end"]):  # a flange met from its neck
            one, two = two, one
        if p["kind"] == "bend":
            long = p["radius"] * math.radians(p["angle"])
        parts.append({"start": one, "end": two, "key": key, "plain": p["kind"] == "pipe" and abs(way[2]) < 0.001 * long,
                      "long": 0.0 if p["kind"] != "bend" and abs(way[2]) > 0.9 * long else long})
    return parts


def _supports(ifc, runs, free):
    """Hold up the runs that ask for it, from what is nearest and has a clear way, outside the space to keep free."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)

    def solid(el):
        g = ifcopenshell.geom.create_shape(settings, el).geometry
        return pipesupport.solid(el.GlobalId, el.is_a(), np.array(g.verts).reshape(-1, 3) * 1000, np.array(g.faces).reshape(-1, 3))

    solids = [solid(e) for e in ifc.by_type("IfcElement") if e.Representation and not e.is_a("IfcFeatureElement")]
    solids += [pipesupport.solid(None, "", *box) for box in free]
    for run, els in runs:
        body = els[0].Representation.Representations[0].ContextOfItems
        parts = _to_hold(run["pieces"], [el.GlobalId for el in els])
        spacing, only = run["supports"]
        try:
            found = pipesupport.plan(parts, [g is not None for g in run["meets"]], run["size"]["od"], spacing, only, solids)
        except ValueError as exc:
            raise ValueError(f"pipe '{run['name']}': supports: {exc}") from None
        for i, s in enumerate(found, 1):
            el = _support(ifc, body, run, s, f"{run['name']} support {i}")
            held = next(e for e in els if e.GlobalId == next(p["key"] for p in parts if p["plain"] and np.linalg.norm(
                np.cross(s["at"] - p["start"], p["end"] - p["start"])) < 0.01 * p["long"] and 0 < (s["at"] - p["start"]) @ (p["end"] - p["start"]) < p["long"] ** 2))
            api.geometry.connect_element(ifc, relating_element=ifc.by_guid(s["host"]), related_element=el)
            api.geometry.connect_element(ifc, relating_element=el, related_element=held)
            solids.append(solid(el))
            run["held"].append(s["kind"])


HOSTS = ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcCurtainWall")  # a pipe may go through these


OPEN_BELOW = (0.0, 2.0, 6.0)  # what to add for each mm of a way round that has something below it, until supports fit


def _ways_round(ifc, runs, free):
    """{name of a run that hits something: {"via": moves that keep clear of everything, or None when there are none, "note": what else to look
    at}}. When two runs meet, the later one gives way. free: space to keep free, as closed boxes."""
    tree, shapes = ifcopenshell.geom.tree(backend="opencascade.trianglebvh"), {}
    els = [e for e in ifc.by_type("IfcElement") if e.Representation and not e.is_a("IfcFeatureElement")]
    it = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), ifc, multiprocessing.cpu_count(), include=els)
    if not it.initialize():
        return {}
    while True:
        sh = it.get()
        tree.add_element(sh)
        m, local = np.array(sh.transformation.matrix).reshape(4, 4).T, np.array(sh.geometry.verts).reshape(-1, 3)
        if len(local):
            shapes[sh.id] = ((local @ m[:3, :3].T + m[:3, 3]) * 1000, np.array(sh.geometry.faces).reshape(-1, 3))
        if not it.next():
            break
    order = {el.id(): n for n, (_, mine) in enumerate(runs) for el in mine}
    joined, fixed = set(), []  # fixed: for each run, what its two ends are on
    for run, mine in runs:
        on = [{p.id() for e in [ifc.by_guid(g)] for p in [e, *ue.get_decomposition(e)]} if g and _there(ifc, g) else set() for g in run["meets"]]
        fixed.append(on)
        joined |= {frozenset((end.id(), i)) for end, ids in zip((mine[0], mine[-1]), on) for i in ids}
        joined |= {frozenset((one.id(), two.id())) for one, two in zip(mine, mine[1:])}
    pieces = [ifc.by_id(i) for i in order if i in shapes]
    pairs = {(h.a.id(), h.b.id()) for h in tree.clash_intersection_many(pieces, els, tolerance=0.001, check_all=True)}
    pairs = {(a, b) for a, b in pairs if a != b and frozenset((a, b)) not in joined and not any(ifc.by_id(b).is_a(c) for c in HOSTS)}
    zones, solids = [piperoute.solid(*z) for z in free], {}
    for i, (v, t) in shapes.items():
        if i not in order:
            solids[i] = piperoute.solid(v, t, host=any(ifc.by_id(i).is_a(c) for c in HOSTS))
    out, moved, new = {}, {}, {}  # moved: the runs that have a new line, as solids; new: those lines
    for n, (run, mine) in enumerate(runs):
        ids = {e.id() for e in mine}
        w, (a, b) = piperoute.half_width(run["size"]), run["ends"]
        shut = [z for z in zones if not any(np.all(z["lo"] < e["at"] + w) and np.all(z["hi"] > e["at"] - w) for e in (a, b))]
        others = {b for a, b in pairs if a in ids and b not in ids and order.get(b, -1) < n and order.get(b) not in moved}
        parents = [{order[i] for i in on if i in order} for on in fixed[n]]
        if not (others or any(piperoute.runs_into(run["line"], run["size"], z) for z in shut)
                or any(piperoute.runs_into(run["line"], run["size"], s) for k in moved if k not in parents[0] | parents[1] for s in moved[k])):
            continue
        leaning = {k for k, on in enumerate(fixed) if k != n and (on[0] | on[1]) & ids}  # runs that branch off this one move with it
        first = next((k for e, on in zip((a, b), fixed[n]) for k in {order.get(i) for i in on} & set(moved) if not _stays(e["at"], runs[k][0]["line"], new[k])), None)
        if first is not None:
            out[run["name"]] = {"wait": runs[first][0]["name"]}
            continue
        room = [{**s, "near": next((k for k in (0, 1) if i in fixed[n][k]), None)} for i, s in solids.items()] + shut
        side = lambda k: next((e for e in (0, 1) if k in parents[e]), None)  # noqa: B023,E731
        room += [{**s, "near": side(k)} for k in moved for s in moved[k]]
        for i, k in order.items():
            if k != n and k not in moved and k not in leaning and i in shapes:
                room.append(piperoute.solid(*shapes[i], near=side(k)))
        ends = (a["at"], a["way"], b["at"], b["way"])
        at = np.array([*run["line"], a["at"], b["at"]])
        tops = [s["hi"][2] for i, s in solids.items() if ifc.by_id(i).is_a("IfcWall")]
        low, high = at.min(0) - piperoute.ASIDE, at.max(0) + piperoute.ASIDE
        low[2] = min(run["floor"], *at[:, 2] - w)
        high[2] = min(high[2], max(*at[:, 2] + w, *tops)) if tops else high[2]  # not over the walls
        best = None
        for open_below in OPEN_BELOW if run["supports"] else OPEN_BELOW[:1]:
            line = piperoute.way_round(*ends, run["size"], run["hold"], (a["out"], b["out"]), room, (low, high), open_below)
            moves = line and piperoute.as_moves(line, *ends, run["size"]["radius"], run["hold"], (a["out"], b["out"]))
            if moves is None:
                continue
            parts, notes = _refit(run, line)
            loose = run["supports"] and _loose(run, parts, [pipesupport.solid(None, ifc.by_id(i).is_a(), *s) for i, s in shapes.items()
                                                            if order.get(i) != n and order.get(i) not in moved],
                                               [pipesupport.solid(None, "", *z) for z in free])
            if best is None or not loose:
                best = line, moves, notes + ([f"its supports don't fit there: {loose}"] if loose else [])
            if not loose:
                break
        if best is None:
            out[run["name"]] = {"via": None}
            continue
        line, moves, notes = best
        moved[n], new[n] = piperoute.along(line, run["size"]["od"] / 2), line
        leaning = {k for k in leaning if any(ids & on and not _stays(e["at"], run["line"], line) for e, on in zip(runs[k][0]["ends"], fixed[k]))}
        if leaning:
            notes.append(f"{', '.join(runs[k][0]['name'] for k in sorted(leaning))} branch{'es' if len(leaning) == 1 else ''} off it: check near_mm there")
        lift = [0, 0, run["floor"]]
        plain = lambda v: int(round(v)) if abs(v - round(v)) < 1e-3 else round(float(v), 3)  # noqa: E731
        out[run["name"]] = {"via": [{"at_mm": [plain(c) for c in m["at"] - lift]} if "at" in m else
                                    {f"{k}_mm": plain(v - (run["floor"] if k == "z" else 0)) for k, v in m.items()} for m in moves],
                            **({"note": "; ".join(notes)} if notes else {})}
    return out


def _refit(run, line):
    """The pieces a run would have along another line, its valves included, and what to say about those that lose their place."""
    a, b = run["ends"]
    parts, notes = piping.pieces(line, run["size"], a["flange"], b["flange"], (a["hole"], b["hole"]), (a["reducer"], b["reducer"])), []
    for v in run["valves"]:
        away = min(float(np.linalg.norm(p + np.clip((v["near"] - p) @ (q - p) / ((q - p) @ (q - p)), 0, 1) * (q - p) - v["near"])) for p, q in zip(line, line[1:]))
        try:
            i, fitted = piping.valve(parts, v, run["size"], v["standard"])
            parts[i:i + 1] = fitted
            if away > max(run["size"]["od"], 100):
                notes.append(f"valve {v['name']} needs a new near_mm: the pipe is {away:.0f} mm away there")
        except ValueError as exc:
            notes.append(f"valve {v['name']} needs a new near_mm: {exc}")
    return parts, notes


def _loose(run, parts, solids, free):
    """Why a run with these pieces can't be held up the way the job asks, or None."""
    spacing, only = run["supports"]
    try:
        pipesupport.plan(_to_hold(parts, range(len(parts))), [g is not None for g in run["meets"]], run["size"]["od"], spacing, only, solids + free)
    except ValueError as exc:
        return str(exc)
    return None


def _stays(at, old, new):
    """Whether a branch that ends here is still on the same spot of its parent after that has moved."""
    def foot(line):
        near = [p + np.clip((at - p) @ (q - p) / ((q - p) @ (q - p)), 0, 1) * (q - p) for p, q in zip(line, line[1:])]
        return min(near, key=lambda p: np.linalg.norm(p - at))
    return bool(np.linalg.norm(foot(old) - foot(new)) < 1)


def _there(ifc, guid):
    try:
        return bool(ifc.by_guid(guid))
    except RuntimeError:
        return False  # removed later


def say_way(name, way):
    """A suggestion in words, ready for the job."""
    if "wait" in way:
        return f"it branches off {way['wait']}: move that first, then run the job again"
    if way["via"] is None:
        return f"no way round found within {piperoute.ASIDE / 1000:g} m of it: move the equipment, or steer it with `via`"
    return f'a way round: "via": {json.dumps(way["via"])}' + (f" ({way['note']})" if "note" in way else "")


def _mine(ifc):
    """The runs made in this file whose pieces are all still there."""
    for guid, run in RUNS.items():
        try:
            yield run, [ifc.by_guid(g) for g in run["els"]], ifc.by_guid(guid)
        except RuntimeError:
            pass  # another file's, or a later feature removed some of it


def finish(ifc, free=()):
    """Number each run's pieces, give each a port at every opening, connect what meets, and make the holes and supports the runs ask for.
    Returns ways round for the runs that hit something, see _ways_round."""
    ports = {}
    for run, els, _ in _mine(ifc):
        count, here = {}, None
        for p, el in zip(run["pieces"], els):
            count[p["kind"]] = count.get(p["kind"], 0) + 1
            el.Name = p["name"] if p["kind"] == "valve" else f"{run['name']} {p['kind']} {count[p['kind']]}"
            ports[el.GlobalId] = []
            ends = _openings(p)
            if here is not None and np.linalg.norm(ends[1][0] - here) < np.linalg.norm(ends[0][0] - here):  # a flange met from its neck
                ends[:2] = ends[1::-1]
            here = ends[1][0]
            for at, way in ends:
                port = api.system.add_port(ifc)
                port.Name = f"{el.Name} port {len(ports[el.GlobalId]) + 1}"
                m = _placed({"kind": "pipe", "start": at, "end": at + way})
                api.geometry.edit_object_placement(ifc, product=port, matrix=m, is_si=True)
                api.system.assign_port(ifc, element=el, port=port)
                api.geometry.edit_object_placement(ifc, product=port, matrix=m, is_si=True)
                ports[el.GlobalId].append(port)
        for one, two in zip(els, els[1:]):
            api.system.connect_port(ifc, ports[one.GlobalId][1], ports[two.GlobalId][0])
    for run, els, _ in _mine(ifc):
        for guid, el, k in zip(run["meets"], (els[0], els[-1]), (0, 1)):
            if guid in ports:  # a tee: its third opening
                api.system.connect_port(ifc, ports[guid][2], ports[el.GlobalId][k])
            elif guid:
                try:
                    api.geometry.connect_element(ifc, relating_element=ifc.by_guid(guid), related_element=el)
                except RuntimeError:
                    pass  # the equipment was removed later
    ways = _ways_round(ifc, [(run, els) for run, els, _ in _mine(ifc)], free)
    try:
        if asked := [(run, els) for run, els, _ in _mine(ifc) if run["hole_margin"] is not None]:
            _holes(ifc, asked)
        if asked := [(run, els) for run, els, _ in _mine(ifc) if run["supports"]]:
            _supports(ifc, asked, free)
    except ValueError as exc:
        raise ValueError("; ".join([str(exc), *(f"{name} also runs into something; {say_way(name, way)}" for name, way in ways.items())])) from None
    return ways


def write_list(ifc, path):
    """pipes.csv: per run its metres of pipe with the cut lengths, and its fittings."""
    rows = [r for run, _, _ in _mine(ifc) for r in piping.listed(run["name"], run["size"], run["pieces"], run["held"])]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["Line", "Item", "Size", "Quantity", "Unit", "Cut lengths (mm)"])
        w.writeheader()
        w.writerows(rows)
    return len(rows)
