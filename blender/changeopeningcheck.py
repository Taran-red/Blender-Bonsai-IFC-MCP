"""Are the doors and windows of a finished building where the job wants them, at that size, in a hole that goes right through
their wall, clear of everything, and is the rest as it was? Measured meshes of the old and the new model only; shares nothing
with changeopening.py.

out_of_place looks at any model: a door or window that doesn't stand in its hole.
"""
import numpy as np
import shapely

import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

import movecheck as mc

NEAR = 1.0  # mm
SIDES = {"east": (1, 0), "west": (-1, 0), "north": (0, 1), "south": (0, -1)}
STANDS = ("IfcWall", "IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcStair", "IfcRamp", "IfcCurtainWall")


def read(ifc):
    """Shapes, what fills which hole, the sizes that doors and windows say they have, and which way they open."""
    mm, says, holes = uu.calculate_unit_scale(ifc) * 1000, {}, {}
    for r in ifc.by_type("IfcRelFillsElement"):
        e, o = r.RelatedBuildingElement, r.RelatingOpeningElement
        holes[e.GlobalId] = o.GlobalId
        m = np.array(up.get_local_placement(e.ObjectPlacement), float)[:3, :3] if e.ObjectPlacement else np.eye(3)
        kind = ue.get_type(e)
        says[e.GlobalId] = {"size": [None if getattr(e, k, None) is None else getattr(e, k) * mm for k in ("OverallWidth", "OverallHeight")],
                            "faces": m, "opens": getattr(e, "OperationType", None) or getattr(kind, "OperationType", None),
                            "type": getattr(kind, "Name", None), "at": getattr(ue.get_container(e), "GlobalId", None)}
    rooms = {s.GlobalId: s.LongName and s.Name and f"{s.LongName} ({s.Name})" or s.Name for s in ifc.by_type("IfcSpace")}
    return {"shapes": mc.measure(ifc), "hole": holes, "says": says, "rooms": rooms}


class Face:
    """A straight wall as measured: the way it runs on plan (u) and across it (n)."""

    def __init__(self, m):
        tri = m["v"][m["t"]]
        flat = shapely.union_all(shapely.polygons(tri[:, :, :2][mc._area(tri[:, :, :2]) > 1]), grid_size=0.01)
        ring = shapely.get_coordinates(shapely.minimum_rotated_rectangle(flat).exterior)
        a, b = ring[1] - ring[0], ring[2] - ring[1]
        long = a if np.linalg.norm(a) > np.linalg.norm(b) else b
        self.u = long / np.linalg.norm(long)
        self.n = np.array([-self.u[1], self.u[0]])
        p = np.dstack([tri[:, :, :2] @ self.u, tri[:, :, 2]])
        self.seen = shapely.union_all(shapely.polygons(p[mc._area(p) > 1]), grid_size=0.01)
        self.box = self.span(m)

    def span(self, m):
        """[along, across, up] from and to."""
        q = np.c_[m["v"][:, :2] @ self.u, m["v"][:, :2] @ self.n, m["v"][:, 2]]
        return np.array([q.min(0), q.max(0)])


def _want(face, box, step):
    """How far the low and the high side go: [[along, up] low, [along, up] high]."""
    run, (lo, hi) = float(np.dot(step["by"], face.u)), box
    wide = step["width"] if step["width"] is not None else hi[0] - lo[0]
    high = step["height"] if step["height"] is not None else hi[2] - lo[2]
    if step["keep"] == "middle":
        a = (lo[0] + hi[0] - wide) / 2
    else:
        a = hi[0] - wide if np.dot(SIDES[step["keep"]], face.u) > 0 else lo[0]
    z = face.box[0][2] + step["sill"] if step["sill"] is not None else lo[2]
    return np.array([[a + run - lo[0], z - lo[2]], [a + run + wide - hi[0], z + high - hi[2]]])


def _off(face, was, now, want):
    """What is wrong with where something is: sides that went another way than they should, or anything across the wall."""
    a, b = face.span(was), face.span(now)
    d = np.abs(b[:, [0, 2]] - a[:, [0, 2]] - want)
    out = []
    if d.max() > NEAR:
        out.append(f"is {d.max():.0f} mm from where it should be")
    across = np.abs(b[:, 1] - a[:, 1]).max()
    if across > NEAR:
        out.append(f"went {across:.0f} mm across the wall")
    return out


def _steps(x):
    """Where the edges of a shape are along one direction, from its low side."""
    x = np.sort(x - x.min())
    return x[np.r_[True, np.diff(x) > 0.05]]


def _pieces(face, m):
    """The separate parts of a mesh in the wall's directions: [(from, to, points)]."""
    q = np.c_[m["v"][:, :2] @ face.u, m["v"][:, :2] @ face.n, m["v"][:, 2]]
    _, same = np.unique(np.round(q, 1), axis=0, return_inverse=True)
    label = np.arange(same.max() + 1)
    tri = same.reshape(-1)[m["t"]]
    while True:
        least, was = label[tri].min(1), label.copy()
        for k in range(3):
            np.minimum.at(label, tri[:, k], least)
        if (label == was).all():
            break
    label = label[same.reshape(-1)]
    return [(q[label == k].min(0), q[label == k].max(0), q[label == k]) for k in np.unique(label)]


def _drawn(face, was, now):
    """Frames, bars and handles are as thick as before, the panes between them shared the change in proportion, and a door's handle is at its old height."""
    out, door = [], was["class"].startswith("IfcDoor")
    for word, pick in (("along", lambda m: m["v"][:, :2] @ face.u), ("up", lambda m: m["v"][:, 2]), ("across", lambda m: m["v"][:, :2] @ face.n)):
        a, b = _steps(pick(was)), _steps(pick(now))
        if len(a) != len(b):
            out.append(f"its parts are in other places than before ({word})")
        elif len(a) > 2:
            p, q = np.diff(a), np.diff(b)
            thick = (p <= 100) & (np.abs(p - q) > NEAR)
            out += [f"a part of {p[i]:.0f} mm is {q[i]:.0f} mm now ({word})" for i in np.flatnonzero(thick)[:3]]
    (lo, hi), (lo2, hi2) = face.span(was), face.span(now)
    small = lambda q: (q[1] - q[0])[[0, 2]].max() < 250  # noqa: E731
    old, new = _pieces(face, was), _pieces(face, now)
    for word, k in (("wide", 0), ("high", 2))[:1 if door else 2]:  # a door grows in height above its handle only
        a, b = [np.concatenate([p[2][:, k] for p in ps if not small(p)] or [np.zeros(1)]) for ps in (old, new)]
        p, q = np.diff(_steps(a)), np.diff(_steps(b))
        pane = p > 120
        if len(p) == len(q) and pane.sum() > 1:
            due = p[pane] / p[pane].sum() * q[pane].sum()
            i = np.abs(q[pane] - due).argmax()
            if abs(q[pane][i] - due[i]) > 2 * NEAR:
                out.append(f"a pane is {q[pane][i]:.0f} mm {word}, but should be {due[i]:.0f}: a bar between the panes is out of place")
    a, b = [p for p in old if small(p)], [p for p in new if small(p)]
    size = lambda ps: np.array(sorted(tuple(np.round(p[1] - p[0], 1)) for p in ps)).reshape(-1, 3)  # noqa: E731
    if len(a) == len(b) and len(a) and np.abs(size(a) - size(b)).max() > NEAR:
        out.append("a handle or other small part has another size than before")
    if door and len(a) == len(b):
        up_ = lambda ps, z: np.sort([p[0][2] - z for p in ps])  # noqa: E731
        p, q = up_(a, lo[2]), up_(b, lo2[2])
        low = p < 1200
        if low.any() and np.abs(p - q)[low].max() > NEAR:
            out.append(f"its handle is {np.abs(p - q)[low].max():.0f} mm higher or lower than before")
    return out


def _room(model, face, box):
    """The rooms that a hole opens into."""
    (a, n0, z0), (b, n1, z1) = box
    pts = shapely.multipoints([(face.u * (a + b) / 2 + face.n * n) for n in (n0 - 200, n1 + 200, face.box[0][1] - 200, face.box[1][1] + 200)])
    out = []
    for g, name in model["rooms"].items():
        m = model["shapes"].get(g)
        if m is not None and min(z1, m["v"][:, 2].max()) - max(z0, m["v"][:, 2].min()) > 100:
            tri = m["v"][m["t"]][:, :, :2]
            if shapely.union_all(shapely.polygons(tri[mc._area(tri) > 1]), grid_size=0.01).intersects(pts):
                out.append(name)
    return sorted(out)


def compare(model, after, steps, rows, free=()):
    """steps: [{"opening": GlobalId, "by": [x, y], "width", "height", "sill": mm or None, "keep"}]. free: what later steps of the job changed
    or made. {"problems", "warnings", "changed"}."""
    old, new, bad, warn, said, may = model["shapes"], after["shapes"], [], [], [], set()
    for step in steps:
        g = step["opening"]
        fills = [e for e, o in model["hole"].items() if o == g]
        name = old[(fills or [g])[0]]["name"] if (fills or [g])[0] in old else g
        if g not in new or any(e not in after["says"] or e not in new and e in old for e in fills):
            bad.append(f"{name} or its hole isn't in the model any more")
            continue
        host = old[g]["host"]
        face = Face(old[host])
        want = _want(face, face.span(old[g]), step)
        box = face.span(old[g])
        # holes of other leaves of the wall, in line with this one
        line = [o for o, m in old.items() if m["kind"] == "opening" and o != g and m["host"] != host and m["host"] in old and old[m["host"]]["kind"] == "IfcWall"
                and np.abs(face.span(m) - box)[:, [0, 2]].max() <= 100 and max(face.span(m)[0][1], box[0][1]) - min(face.span(m)[1][1], box[1][1]) <= 400]
        for o in (g, *line):
            may.add(o)
            what = f"the hole of {name}" + (f" in {old[old[o]['host']]['name']}" if o != g else "")
            if o not in new:
                bad.append(f"{what} is gone")
                continue
            bad += [f"{what} {x}" for x in _off(face, old[o], new[o], want)]
            wall = old[old[o]["host"]]
            bad += _clear(old, new, face if o == g else Face(wall), wall, old[o]["host"], new[o], o, name, free)
        for e, o in model["hole"].items():
            if o not in (g, *line):
                continue
            may.add(e)
            m, n = old.get(e), new.get(e)
            a, b = model["says"][e], after["says"].get(e)
            if b is None or after["hole"].get(e) != o:
                bad.append(f"{name} isn't in its hole any more")
                continue
            if m is not None:
                bad += [f"{m['name']} {x}" for x in _off(face, m, n, want)]
                if len(m["v"]) != len(n["v"]):
                    bad.append(f"{m['name']} has another shape than before, not just another size")
                else:
                    bad += [f"{m['name']}: {x}" for x in _drawn(face, m, n)]
            called = m["name"] if m is not None else name
            if a["opens"] != b["opens"] or np.abs(a["faces"] - b["faces"]).max() > 1e-4:
                bad.append(f"{called} opens another way than before")
            if a["at"] != b["at"]:
                bad.append(f"{called} is in another storey or room of the model's list than before")
            for word, k in (("wide", 0), ("high", 1)):
                if a["size"][k] is not None:
                    due = a["size"][k] + want[1][k] - want[0][k]
                    if b["size"][k] is None or abs(b["size"][k] - due) > NEAR:
                        bad.append(f"{called} says it is {b['size'][k] or 0:.0f} mm {word}, but should say {due:.0f}")
                    digits = f"{a['size'][k]:.0f}"
                    if abs(want[1][k] - want[0][k]) > NEAR and any(digits in (x or "") for x in (called, b["type"])):
                        warn.append(f"{called}{' (type ' + b['type'] + ')' if digits in (b['type'] or '') else ''} still has its old size of {digits} mm in its name")
        size = lambda q: f"{q[1][0] - q[0][0]:.0f} x {q[1][2] - q[0][2]:.0f}"  # noqa: E731
        now = face.span(new[g])
        there = _room(model, face, box), _room(after, face, now)
        run = abs(np.dot(step["by"], face.u))
        said.append(f"{name}: {size(box)} mm" + (f" -> {size(now)} mm" if size(box) != size(now) else "") + (f", moved {run:.0f} mm along {old[host]['name']}" if run > 0.5 else "")
                    + f", sill {now[0][2] - face.box[0][2]:.0f} mm" + (f"; in {' and '.join(there[1])}" if there[1] else ""))
        if there[0] != there[1]:
            warn.append(f"{name} is in {' and '.join(there[1]) or 'no room'} now, before in {' and '.join(there[0]) or 'no room'}")

    known = {**{g: m["name"] for g, m in old.items()}, **{g: old[g]["name"] for g in model["hole"] if g in old}}
    bad += [f"{known[g]} is gone" for g in sorted(known.keys() - new.keys() - set(free))]
    bad += [f"{new[g]['name']} is new" for g in sorted(new.keys() - old.keys() - set(free))]
    bad += [f"{old[g]['name']} changed, but nothing asked for that" for g in sorted(old.keys() & new.keys() - may - set(free)) if not mc._same(old[g]["v"], new[g]["v"])]
    bad += mc.list_problems(rows, old, new, free)
    return {"problems": list(dict.fromkeys(bad)), "warnings": list(dict.fromkeys(warn)), "changed": said}


def _clear(old, new, face, wall, host, hole, guid, name, free):
    """What the new hole runs into, and whether it goes right through its wall and stays inside its outline."""
    bad, (lo, hi) = [], face.span(hole)
    if lo[1] > face.box[0][1] + NEAR or hi[1] < face.box[1][1] - NEAR:
        bad.append(f"the hole of {name} doesn't go right through {wall['name']}")
    here = shapely.box(lo[0], lo[2], hi[0], hi[2]).buffer(-NEAR)
    if here.is_empty or here.difference(face.seen).area > 1:
        bad.append(f"the hole of {name} isn't all inside {wall['name']}")
    for g, m in new.items():
        if g == guid or m["host"] == host and m["kind"] == "opening" and shapely.box(*face.span(m)[0][[0, 2]], *face.span(m)[1][[0, 2]]).intersection(here).area <= 1:
            continue
        if m["kind"] == "opening" and m["host"] == host:
            bad.append(f"the hole of {name} runs into {m['name']}")
        elif g != host and any(m["class"].startswith(c) for c in STANDS):
            p = m["v"][m["t"]]
            q = np.dstack([p[:, :, :2] @ face.u, p[:, :, :2] @ face.n, p[:, :, 2]])
            before = face.span(old[guid])
            if _meets(q, lo, hi, face) and not (g in old and _meets(q, *before, face)):
                bad.append(f"{m['name']} stands in the hole of {name}")
    return bad


def _meets(q, lo, hi, face):
    """Does a mesh reach into the hole, or stand right against the wall in front of it? Points on its faces, 20 mm apart at most."""
    a = np.array([lo[0] + NEAR, min(lo[1], face.box[0][1]) - 4, lo[2] + NEAR])
    b = np.array([hi[0] - NEAR, max(hi[1], face.box[1][1]) + 4, hi[2] - NEAR])
    q = q[(q.max(1) > a).all(1) & (q.min(1) < b).all(1)]
    while len(q):
        middle = q.mean(1)
        if ((middle > a) & (middle < b)).all(1).any() or ((q > a) & (q < b)).all(2).any():
            return True
        edge = np.linalg.norm(q - np.roll(q, -1, axis=1), axis=2)
        q = q[edge.max(1) > 20]
        if not len(q):
            return False
        k = np.argmax(np.linalg.norm(q - np.roll(q, -1, axis=1), axis=2), axis=1)
        i = np.arange(len(q))
        p, r, s = q[i, k], q[i, (k + 1) % 3], q[i, (k + 2) % 3]
        half = (p + r) / 2
        q = np.concatenate([np.stack([p, half, s], 1), np.stack([half, r, s], 1)])
        q = q[(q.max(1) > a).all(1) & (q.min(1) < b).all(1)]
    return False


def out_of_place(ifc, shapes=None):
    """{GlobalId: what is wrong} for doors and windows that don't stand in their hole: their middle is outside it, along, up or across."""
    fills, out = ifc.by_type("IfcRelFillsElement"), {}
    if shapes is None:
        need = [x for r in fills for x in (r.RelatedBuildingElement, r.RelatingOpeningElement, *(v.RelatingBuildingElement for v in r.RelatingOpeningElement.VoidsElements))]
        shapes = mc.measure(ifc, {x.id(): x for x in need}.values())
    for r in fills:
        e, o = shapes.get(r.RelatedBuildingElement.GlobalId), shapes.get(r.RelatingOpeningElement.GlobalId)
        wall = shapes.get(o["host"]) if o is not None else None
        if e is None or wall is None or wall["kind"] != "IfcWall":
            continue
        face = Face(wall)
        a, b = face.span(e), face.span(o)
        gap = np.maximum(b[0] - a[0], a[1] - b[1])  # how far it stands out of its hole on either side
        least = np.abs((a[0] + a[1] - b[0] - b[1]) / 2)
        wide = np.minimum(a[1] - a[0], b[1] - b[0])
        apart = np.maximum(a[0], b[0]) - np.minimum(a[1], b[1])
        if apart.max() > -0.01 or (least[[0, 2]] > np.maximum(100, 0.1 * wide[[0, 2]])).any() and gap[[0, 2]].max() > 100:
            out[r.RelatedBuildingElement.GlobalId] = f"{e['name']} stands {least.max():.0f} mm beside its hole"
    return out
