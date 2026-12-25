"""Has a room the size that was asked for? Measured with sight lines through the finished model's meshes, seen from above.
Shares nothing with roomsize.py, which worked out the distance.
"""
import numpy as np
import shapely

from movecheck import FAR, _along, _area

LINES = 60


def _above(m, way):
    tri = _along(m["v"], way)[m["t"]][:, :, :2]
    return shapely.union_all(shapely.polygons(tri[_area(tri) > 1]), grid_size=0.01)


def _way(m):
    """Square to the wall, seen from above: along the short side of the smallest rectangle round it."""
    box = shapely.minimum_rotated_rectangle(_above(m, (0, 1)))  # its first axis is -x, its second y
    c = shapely.get_coordinates(box)
    sides = sorted((c[1] - c[0], c[2] - c[1]), key=lambda s: np.hypot(*s))
    n = sides[0] / np.hypot(*sides[0])
    return np.array([-n[0], n[1]])


def _pieces(shape, u):
    lo, hi = shape.bounds[1] - 1, shape.bounds[3] + 1
    cut = shapely.LineString([(u, lo), (u, hi)]).intersection(shape)
    return [tuple(sorted(p.bounds[1::2])) for p in getattr(cut, "geoms", [cut]) if p.length > 0.01]


def _lines(model, w, size):
    """[(place along the wall, clear width, 1 when the wall lies on the + side of `way`)], way"""
    way = _way(model[w])
    wall, other = _above(model[w], way), _above(model[size.get("room") or size["wall"]], way)
    x0, y0, x1, y1 = wall.bounds
    out = []
    for u in np.linspace(x0, x1, LINES + 2)[1:-1] + 0.137:
        for a, b in _pieces(other, u):
            if "room" in size:
                out += [(u, b - a, side) for end, side in ((b, 1), (a, -1)) if y0 - FAR <= end <= y1 + FAR]
            else:
                out += [(u, gap, side) for gap, side in ((y0 - b, 1), (a - y1, -1)) if gap > -FAR]
    return out, way


def _measure(model, step):
    """(wall, widths from narrow to wide, side, way) at the first of the step's walls that the room lies against."""
    for w in step["walls"]:
        got, way = _lines(model, w, step["size"])
        if got:
            return w, sorted(x[1] for x in got), got[len(got) // 2][2], way
    return step["walls"][0], [], 0, None


def by(model, step):
    """How far the walls had to move, from the model as it was: (dx, dy), or None when there is no one answer."""
    _, widths, side, way = _measure(model, step)
    if not widths or widths[-1] - widths[0] > 1:
        return None
    return tuple(way * side * (step["size"]["mm"] - np.median(widths)))


def _names(model, step, w):
    size, name = step["size"], model[w]["name"]
    return (f"{model[size['room']]['name']} is", f"wide at {name}") if "room" in size else (f"between {model[size['wall']]['name']} and {name} it is", "wide")


def wrong(model, steps):
    """({what was measured, in words}, problems) of every size asked for, in the finished model."""
    said, problems = [], []
    for step in steps:
        if "size" not in step:
            continue
        w, widths, _, _ = _measure(model, step)
        start, end = _names(model, step, w)
        if not widths:
            problems.append(f"{start} nowhere to be measured from {model[w]['name']}")
            continue
        off = max(widths, key=lambda x: abs(x - step["size"]["mm"]))
        if abs(off - step["size"]["mm"]) > 1:
            problems.append(f"{start} {off:.0f} mm {end}, not the {step['size']['mm']:.0f} mm asked for")
        else:
            said.append(f"{start} {off:.0f} mm {end}, as asked")
    return said, problems


def gaps(model, steps):
    """Rooms that end before the walls do: the room has its size, but the space between the walls is wider."""
    out = []
    for step in steps:
        if "room" not in step.get("size", {}):
            continue
        room = model[step["size"]["room"]]
        w, widths, side, way = _measure(model, step)
        if not widths:
            continue
        z0, z1 = room["v"][:, 2].min(), room["v"][:, 2].max()
        walls = [_above(m, way) for g, m in model.items() if m["kind"] == "IfcWall" and g != w and min(m["v"][:, 2].max(), z1) - max(m["v"][:, 2].min(), z0) > 50]
        face = _above(model[w], way).bounds[1 if side > 0 else 3]
        clear = []
        for u, _, _ in _lines(model, w, step["size"])[0]:
            hits = [(face - b if side > 0 else a - face) for shape in walls if shape.bounds[0] < u < shape.bounds[2] for a, b in _pieces(shape, u)]
            hits = [h for h in hits if h > FAR]
            clear += [min(hits)] if hits else []
        if clear and abs(np.median(clear) - np.median(widths)) > FAR:
            out.append(f"{room['name']} is drawn {np.median(widths):.0f} mm wide, but it is {np.median(clear):.0f} mm between the walls: the room object ends before them")
    return out
