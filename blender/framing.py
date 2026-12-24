"""Column and beam sections: the usual European steel profiles by name (EN 10365: HEA, HEB, IPE), or an own shape by its sizes.

Plain numbers in mm, no Blender: elements.py builds the IFC profile from section(), and check_job uses the same code to refuse an
unknown name or impossible sizes before a run. The verifier measures the result with framecheck.py, which has its own table.
"""
import math
import re

STANDARD = {  # name: (depth, width, web, flange, root radius)
    "IPE80": (80, 46, 3.8, 5.2, 5), "IPE100": (100, 55, 4.1, 5.7, 7), "IPE120": (120, 64, 4.4, 6.3, 7),
    "IPE140": (140, 73, 4.7, 6.9, 7), "IPE160": (160, 82, 5, 7.4, 9), "IPE180": (180, 91, 5.3, 8, 9),
    "IPE200": (200, 100, 5.6, 8.5, 12), "IPE220": (220, 110, 5.9, 9.2, 12), "IPE240": (240, 120, 6.2, 9.8, 15),
    "IPE270": (270, 135, 6.6, 10.2, 15), "IPE300": (300, 150, 7.1, 10.7, 15), "IPE330": (330, 160, 7.5, 11.5, 18),
    "IPE360": (360, 170, 8, 12.7, 18), "IPE400": (400, 180, 8.6, 13.5, 21), "IPE450": (450, 190, 9.4, 14.6, 21),
    "IPE500": (500, 200, 10.2, 16, 21), "IPE550": (550, 210, 11.1, 17.2, 24), "IPE600": (600, 220, 12, 19, 24),
    "HEA100": (96, 100, 5, 8, 12), "HEA120": (114, 120, 5, 8, 12), "HEA140": (133, 140, 5.5, 8.5, 12),
    "HEA160": (152, 160, 6, 9, 15), "HEA180": (171, 180, 6, 9.5, 15), "HEA200": (190, 200, 6.5, 10, 18),
    "HEA220": (210, 220, 7, 11, 18), "HEA240": (230, 240, 7.5, 12, 21), "HEA260": (250, 260, 7.5, 12.5, 24),
    "HEA280": (270, 280, 8, 13, 24), "HEA300": (290, 300, 8.5, 14, 27), "HEA320": (310, 300, 9, 15.5, 27),
    "HEA340": (330, 300, 9.5, 16.5, 27), "HEA360": (350, 300, 10, 17.5, 27), "HEA400": (390, 300, 11, 19, 27),
    "HEA450": (440, 300, 11.5, 21, 27), "HEA500": (490, 300, 12, 23, 27), "HEA550": (540, 300, 12.5, 24, 27),
    "HEA600": (590, 300, 13, 25, 27), "HEA650": (640, 300, 13.5, 26, 27), "HEA700": (690, 300, 14.5, 27, 27),
    "HEA800": (790, 300, 15, 28, 30), "HEA900": (890, 300, 16, 30, 30), "HEA1000": (990, 300, 16.5, 31, 30),
    "HEB100": (100, 100, 6, 10, 12), "HEB120": (120, 120, 6.5, 11, 12), "HEB140": (140, 140, 7, 12, 12),
    "HEB160": (160, 160, 8, 13, 15), "HEB180": (180, 180, 8.5, 14, 15), "HEB200": (200, 200, 9, 15, 18),
    "HEB220": (220, 220, 9.5, 16, 18), "HEB240": (240, 240, 10, 17, 21), "HEB260": (260, 260, 10, 17.5, 24),
    "HEB280": (280, 280, 10.5, 18, 24), "HEB300": (300, 300, 11, 19, 27), "HEB320": (320, 300, 11.5, 20.5, 27),
    "HEB340": (340, 300, 12, 21.5, 27), "HEB360": (360, 300, 12.5, 22.5, 27), "HEB400": (400, 300, 13.5, 24, 27),
    "HEB450": (450, 300, 14, 26, 27), "HEB500": (500, 300, 14.5, 28, 27), "HEB550": (550, 300, 15, 29, 27),
    "HEB600": (600, 300, 15.5, 30, 27), "HEB650": (650, 300, 16, 31, 27), "HEB700": (700, 300, 17, 32, 27),
    "HEB800": (800, 300, 17.5, 33, 30), "HEB900": (900, 300, 18.5, 35, 30), "HEB1000": (1000, 300, 19, 36, 30),
}
SIZES = {"rectangle": ("width", "depth"), "circle": ("diameter",), "i": ("width", "depth", "web", "flange"), "box": ("width", "depth", "wall"),
         "pipe": ("diameter", "wall")}
OPTIONAL = {"i": ("radius",)}


def standard_name(said):
    """"HE 200 A", "hea-200" -> "HEA200" (whether or not there is such a section)."""
    plain = re.sub(r"[^A-Z0-9]", "", str(said).upper())
    m = re.fullmatch(r"HE(\d+)([AB])", plain)
    return f"HE{m[2]}{m[1]}" if m else plain


def section(profile):
    """A section worked out: {"name", "shape", "width", "depth" and what else the shape has}. profile: a standard name, or
    {"shape": rectangle, circle, i, box or pipe, and its sizes in mm}. Width runs across the member, depth is a beam's height."""
    if isinstance(profile, str):
        name = standard_name(profile)
        if name not in STANDARD:
            raise ValueError(_unknown(profile, name))
        return {"name": name, "shape": "i", **dict(zip(("depth", "width", "web", "flange", "radius"), STANDARD[name]))}
    shape, sizes = profile["shape"], {k: float(v) for k, v in profile.items() if k != "shape"}
    missing = [k for k in SIZES[shape] if k not in sizes]
    extra = [k for k in sizes if k not in SIZES[shape] + OPTIONAL.get(shape, ())]
    if missing or extra:
        raise ValueError(f"a {shape} profile needs {', '.join(k + '_mm' for k in SIZES[shape])}"
                         + (f"; {', '.join(missing)} is missing" if missing else "") + (f"; {', '.join(extra)} is not one of its sizes" if extra else ""))
    if any(v <= 0 for k, v in sizes.items() if k != "radius") or sizes.get("radius", 0) < 0:
        raise ValueError(f"a {shape} profile's sizes must be positive")
    said = {k: f"{v:g}" for k, v in sizes.items()}
    if "diameter" in sizes:
        d = sizes.pop("diameter")
        sizes.update(width=d, depth=d)
    if shape in ("box", "pipe") and 2 * sizes["wall"] >= min(sizes["width"], sizes["depth"]):
        raise ValueError(f"a wall of {said['wall']} mm leaves no hollow in this {shape}")
    if shape == "i":
        sizes.setdefault("radius", 0.0)
        if sizes["web"] >= sizes["width"]:
            raise ValueError("the web is as thick as the profile is wide")
        if 2 * sizes["flange"] >= sizes["depth"]:
            raise ValueError("the flanges fill the whole depth")
        if sizes["radius"] > min((sizes["width"] - sizes["web"]) / 2, sizes["depth"] / 2 - sizes["flange"]):
            raise ValueError("the root radius doesn't fit between web and flange")
    name = {"rectangle": "{width} x {depth}", "circle": "Round {diameter}", "box": "Box {width} x {depth} x {wall}", "pipe": "Pipe {diameter} x {wall}",
            "i": "I {depth} x {width} x {web} x {flange}"}[shape].format(**said)
    return {"name": name, "shape": shape, **sizes}


def _unknown(said, name):
    series, size = re.match(r"([A-Z]*)(\d*)", name).groups()
    known = [n for n in STANDARD if re.sub(r"\d", "", n) == series]
    own = "or give its own sizes, e.g. {\"shape\": \"i\", \"depth_mm\": 300, \"width_mm\": 150, \"web_mm\": 7, \"flange_mm\": 11}"
    if known and size:
        by = sorted(known, key=lambda n: abs(int(n[3:]) - int(size)))[:2]
        return f"there is no {said!r}; the nearest are {', '.join(sorted(by, key=lambda n: int(n[3:])))}, {own}"
    return f"{said!r} is not one of the known sections (HEA100 to HEA1000, HEB100 to HEB1000, IPE80 to IPE600); use one of these {own}"


STEEP = 80.0  # degrees: beyond this an upright end cut gets longer than makes sense


def slope(start, end, rise, plumb):
    """How a beam runs from start to end (its top's middle line on plan, mm) while its top rises by `rise`: its own axes in the world as the
    columns of a matrix (to its left, up from it, along it), its length along the slope, and the lean of its end cuts: how far along they
    move per mm of depth when they are plumb (upright), 0 when they are square to it."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    flat = math.hypot(dx, dy)
    if flat < 1:
        raise ValueError("start_mm and end_mm are the same place" + (": use a column for something upright" if rise else ""))
    if plumb and abs(rise) > flat * math.tan(math.radians(STEEP)):
        raise ValueError(f"is too steep for plumb ends ({math.degrees(math.atan2(abs(rise), flat)):.0f}°, up to {STEEP:.0f}° works): cut them square")
    long = math.hypot(flat, rise)
    along = (dx / long, dy / long, rise / long)
    left = (-dy / flat, dx / flat, 0.0)
    up = (along[1] * left[2] - along[2] * left[1], along[2] * left[0] - along[0] * left[2], along[0] * left[1] - along[1] * left[0])
    return [[left[i], up[i], along[i]] for i in range(3)], long, rise / flat if plumb else 0.0
