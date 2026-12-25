"""Ramps on the floor plans: the engine draws a ramp's outline but not which way it climbs. Here every run gets an arrow up its slope
with how steep it is ("UP 1:12"), measured from its own surface, so ramps from other programs get one too. The verifier reads them back
in rampcheck.py, which shares no code with this."""
import numpy as np

import pipeplan

HIGH, LETTER, HEAD, SHORT = 2.5, 1.55, 1.6, 4.0  # mm of paper: the words' size, how wide a letter is, the arrow's head, too short for an arrow
CSS = (".blender-mcp-ramp path { fill: none; stroke: #000; stroke-width: 0.18; }\n"
       f".blender-mcp-ramp text {{ font-size: {HIGH}px; font-family: Arial, sans-serif; text-anchor: middle; fill: #000; stroke: none; }}\n")


def _storey(el):
    import ifcopenshell.util.element as ue
    while el is not None and not el.is_a("IfcBuildingStorey"):
        el = ue.get_container(el, should_get_direct=True) or ue.get_aggregate(el)
    return el


def climb(verts, faces):
    """The sloping top of a run: {"from", "to" (its middle line on plan, upwards), "low", "high", "slope" (1 in this)}, or None."""
    t = verts[faces]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    size = np.linalg.norm(n, axis=1)
    tilt = np.hypot(n[:, 0], n[:, 1]) / np.maximum(n[:, 2], 1e-9)
    ok = (n[:, 2] > 0.5 * size) & (size > 1) & (tilt > 0.008) & (tilt < 0.3)  # facing up, between 1:125 and 1:3
    if not ok.any():
        return None
    keys = [tuple(np.round(k / s, 3)) for k, s in zip(n[ok], size[ok])]
    best = max(set(keys), key=lambda k: sum(s for q, s in zip(keys, size[ok]) if q == k))
    points = t[ok][[k == best for k in keys]].reshape(-1, 3)
    m = n[ok][keys.index(best)]
    flat = float(np.hypot(m[0], m[1]))
    way = -m[:2] / flat
    side = np.array([-way[1], way[0]])
    along, across = points[:, :2] @ way, points[:, :2] @ side
    middle = side * (across.min() + across.max()) / 2
    return {"from": middle + way * along.min(), "to": middle + way * along.max(), "low": float(points[:, 2].min()), "high": float(points[:, 2].max()),
            "slope": float(m[2] / flat)}


def collect(ifc, model):
    """[(guid, its storey's guid, climb)] of every sloping run of a ramp."""
    out = []
    for el in [*ifc.by_type("IfcRampFlight"), *(r for r in ifc.by_type("IfcRamp") if r.Representation)]:
        storey = _storey(el)
        if not el.Representation or storey is None:
            continue
        verts, faces = (np.array(x).reshape(-1, 3) for x in model.mesh(el))
        up = climb(verts, faces) if len(faces) else None
        if up:
            out.append((el.GlobalId, storey.GlobalId, up))
    return out


def drawn(doc, ramps, storey, cut, spot):
    """The arrows of a storey's ramps as a group: each over the part of its run that the plan shows."""
    group = pipeplan._node(doc, "g", cls="blender-mcp-ramps")
    for guid, on, r in ramps:
        share = min(1.0, (cut - r["low"]) / (r["high"] - r["low"]))
        if on != storey or share <= 0:
            continue
        a, b = (np.asarray(spot((*p, 0.0)), float) for p in (r["from"], r["from"] + (r["to"] - r["from"]) * share))
        long = float(np.linalg.norm(b - a))
        if long < SHORT:
            continue
        way = (b - a) / long
        inset = min(2.0, 0.1 * long)
        a, b = a + way * inset, b - way * inset
        long -= 2 * inset
        words = f"UP 1:{round(r['slope'], 1):g}"
        half = LETTER * len(words) / 2 + 0.6
        g = pipeplan._node(doc, "g", cls="blender-mcp-ramp", data_ramp=guid)
        middle = (a + b) / 2
        if long >= 2 * half + 2 * HEAD + 2:
            g.appendChild(pipeplan._node(doc, "path", d=_path(a, middle - way * half)))
            g.appendChild(pipeplan._node(doc, "path", d=_path(middle + way * half, b)))
            turn = float(np.degrees(np.arctan2(way[1], way[0])))
            turn = (turn + 90) % 180 - 90 if abs(turn) != 90 else -90.0  # read from below or from the right
            down = np.array([-np.sin(np.radians(turn)), np.cos(np.radians(turn))])
            x, y = middle + down * 0.36 * HIGH
            text = pipeplan._node(doc, "text", x=float(x), y=float(y), transform=f"rotate({turn:.3f} {x:.3f} {y:.3f})")
            text.appendChild(doc.createTextNode(words))
            g.appendChild(text)
        else:
            g.appendChild(pipeplan._node(doc, "path", d=_path(a, b)))
        side, head = np.array([-way[1], way[0]]), min(HEAD, 0.4 * long)
        last = g.getElementsByTagName("path")[-1]
        wings = [b - way * head + side * s * head / 2.6 for s in (-1, 1)]
        last.setAttribute("d", last.getAttribute("d") + " " + " ".join(_path(w, b) for w in wings))
        group.appendChild(g)
    return group


def _path(a, b):
    return f"M{a[0]:.3f},{a[1]:.3f} L{b[0]:.3f},{b[1]:.3f}"
