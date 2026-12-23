"""Does the layout make sense? Findings from element boxes and contacts: nothing floating, in the wrong storey, outside
the building or lost far away. Pure numpy (no IFC, no Blender); the verifier measures the boxes and contacts.

These are the mistakes that pass every other check: a lamp 1.5 m above the floor touching nothing, a first-floor wall
filed under the ground floor, a part placed in metres that landed a kilometre away.
"""
import numpy as np

TOUCH_MM = 5.0          # closer than this counts as touching
BELOW_MM = 600.0        # an element may hang this far under its storey (floor build-up, services) before it is odd
FAR_MM = 100_000.0      # nothing else within 100 m: almost always a unit or typing mistake
FOOTPRINT = ("IfcSlab", "IfcWall", "IfcRoof", "IfcCurtainWall")
BURIED = ("IfcFooting", "IfcPile", "IfcPipe", "IfcValve", "IfcFlow", "IfcTank", "IfcCable", "IfcDistributionChamber", "IfcReinforc",
          "IfcEarthworks", "IfcCourse", "IfcTendon")
WHAT = {
    "floating": "touches nothing and doesn't stand on the ground",
    "above_its_storey": "starts at or above the next storey up: put it in that storey, or check its height",
    "below_its_storey": "is entirely below its storey: put it in the storey below, or check its height",
    "outside_building": "is in a storey but outside the building: check its position (site equipment belongs to $site)",
    "far_away": "is more than 100 m from everything else: check its units and position",
}


def groups(items, contacts):
    """Sets of items that hold together: touching ones, and the parts of one assembly (`group`)."""
    parent = {it["id"]: it["id"] for it in items}

    def root(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in contacts:
        if a in parent and b in parent:
            parent[root(a)] = root(b)
    first = {}
    for it in items:
        if it.get("group") is not None:
            parent[root(it["id"])] = root(first.setdefault(it["group"], it["id"]))
    out = {}
    for it in items:
        out.setdefault(root(it["id"]), []).append(it)
    return list(out.values())


def box(members):
    return (np.min([m["lo"] for m in members], axis=0).astype(float), np.max([m["hi"] for m in members], axis=0).astype(float))


def gap(lo, hi, los, his):
    """Distance from one box to each of many (0 where they overlap or touch)."""
    d = np.maximum(0.0, np.maximum(np.asarray(los) - hi, lo - np.asarray(his)))
    return np.sqrt((d ** 2).sum(axis=1))


def _below(it, items, ground):
    """What is under an item: how far down the next thing (or the ground) is, or the thing whose box it stands on
    without touching it (an open frame, a grating)."""
    under = [(o["hi"][2], o["name"]) for o in items if o is not it and o["hi"][2] <= it["lo"][2] + TOUCH_MM
             and all(o["lo"][k] < it["hi"][k] and o["hi"][k] > it["lo"][k] for k in (0, 1))]
    top, name = max(under, default=(ground, None))
    drop = float(it["lo"][2] - max(top, ground))
    return {"over_a_gap_in": name} if name is not None and drop <= TOUCH_MM else {"gap_below_mm": drop}


def findings(items, contacts, storeys, only=None):
    """items: {"id", "name", "class", "lo", "hi" (world mm), "storey" (a key of storeys, or None), "group"?}.
    contacts: (id, id) pairs that touch. storeys: {key: elevation mm}. only: report just these ids (an edit isn't
    blamed for what the file already had). Returns [{"element", "class", "problem", "what", ...measurements}]."""
    if not items:
        return []
    only = {it["id"] for it in items} if only is None else set(only)
    ground = min(storeys.values()) if storeys else float(min(it["lo"][2] for it in items))
    out = []

    def add(it, problem, **measured):
        out.append({"element": it["name"], "id": it["id"], "class": it["class"], "problem": problem, "what": WHAT[problem],
                    **{k: round(v, 1) if isinstance(v, float) else v for k, v in measured.items()}})

    parts = groups(items, contacts)
    boxes = [box(p) for p in parts]
    los, his = np.array([b[0] for b in boxes]), np.array([b[1] for b in boxes])
    main = max(range(len(parts)), key=lambda i: (len(parts[i]), float(np.linalg.norm(his[i] - los[i]))))
    shell = [it for it in items if it["class"].startswith(FOOTPRINT)]
    slabs = sum(not it["class"].startswith(("IfcWall", "IfcCurtainWall")) for it in shell)
    footprint = box(shell) if slabs or len(shell) >= 3 else None

    for i, members in enumerate(parts):
        mine = sorted((m for m in members if m["id"] in only), key=lambda m: m["lo"][2])
        if not mine:
            continue
        it, lo, hi = mine[0], los[i], his[i]
        others = np.arange(len(parts)) != i
        if i != main and others.any():
            nearest = float(gap(lo, hi, los[others], his[others]).min())
            if nearest > FAR_MM:
                add(it, "far_away", distance_mm=nearest)
                continue
        if lo[2] > ground + TOUCH_MM:
            add(it, "floating", **_below(min(members, key=lambda m: m["lo"][2]), items, ground),
                **{"with": [m["name"] for m in members if m is not it][:10]} if len(members) > 1 else {})
        if footprint is not None and it["storey"] is not None and not any(m["class"].startswith(FOOTPRINT) for m in members):
            away = float(gap(lo[:2], hi[:2], [footprint[0][:2]], [footprint[1][:2]])[0])
            if away > TOUCH_MM:
                add(it, "outside_building", distance_mm=away)

    levels = sorted(set(storeys.values()))
    for it in items:
        if it["id"] not in only or it["storey"] not in storeys:
            continue
        own = storeys[it["storey"]]
        above = [z for z in levels if z > own + TOUCH_MM]
        if above and it["lo"][2] >= above[0] - TOUCH_MM:
            add(it, "above_its_storey", base_mm=float(it["lo"][2]), next_storey_mm=float(above[0]))
        elif it["hi"][2] < own - BELOW_MM and not it["class"].startswith(BURIED):
            add(it, "below_its_storey", top_mm=float(it["hi"][2]), storey_mm=float(own))
    return out
