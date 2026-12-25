"""Every drawing-*.svg of a job also as a DXF file, to work on in CAD. A plan, an elevation or a section is drawn at real size in mm in model
space, where it is in the model (a plan at the model's x and y, the others at their heights), with its title block on a layout that shows it at
the sheet's scale. Sheets without a scale (isometrics, the schedule, the equipment list) are drawn in the size of their paper. Lines, filled areas and words
have named layers, and words stay words. What a white part of the sheet covers is cut away, since a DXF has no white paint.

The verifier reads the files back in blender/dxfcheck.py, which shares no code with this."""
import json
import math
import re
from pathlib import Path
from xml.dom import minidom

import ezdxf
import numpy as np
import shapely
from ezdxf.enums import TextEntityAlignment as Align

CAP = 0.716  # of Arial's size: the height of a capital, which is what CAD calls the height of a text
CURVE = 16  # pieces to a quadratic curve
LAYERS = {  # the class of a group, or of an element in it -> its layer
    "IfcWall": "Walls", "IfcWallStandardCase": "Walls", "IfcCurtainWall": "Walls", "IfcSlab": "Slabs", "IfcSlabStandardCase": "Slabs", "IfcRoof": "Roofs",
    "IfcDoor": "Doors", "IfcWindow": "Windows", "IfcColumn": "Columns", "IfcBeam": "Beams", "IfcMember": "Beams", "IfcPlate": "Plates",
    "IfcStair": "Stairs", "IfcStairFlight": "Stairs", "blender-mcp-stair": "Stairs", "IfcRamp": "Stairs", "IfcRampFlight": "Stairs", "blender-mcp-ramps": "Stairs", "IfcRailing": "Railings", "IfcSpace": "Rooms",
    "IfcPipeSegment": "Pipes", "IfcPipeFitting": "Pipes", "IfcFlowSegment": "Pipes", "IfcFlowFitting": "Pipes", "IfcValve": "Valves",
    "IfcFlowController": "Valves", "IfcDiscreteAccessory": "Supports", "blender-mcp-equipment": "Equipment", "projection": "Outlines",
    "blender-mcp-overhead": "Pipes above the cut", "blender-mcp-overbeam": "Beams above the cut", "blender-mcp-high": "Windows above the cut", "blender-mcp-dims": "Dimensions",
    "blender-mcp-level": "Levels", "blender-mcp-tags": "Tags", "blender-mcp-pipe-labels": "Pipe names", "blender-mcp-valve-labels": "Valve names", "blender-mcp-height-labels": "Pipe heights", "blender-mcp-equipment-labels": "Equipment names",
    "blender-mcp-title": "Title block", "blender-mcp-note": "Notes", "blender-mcp-north": "North arrow", "blender-mcp-schedule": "Schedule",
    "blender-mcp-iso": "Pipes", "blender-mcp-iso-dim": "Dimensions", "blender-mcp-iso-witness": "Dimensions", "blender-mcp-iso-list": "Parts list",
    "blender-mcp-iso-balloon": "Part numbers", "blender-mcp-iso-note": "Notes", "blender-mcp-iso-at": "Notes", "blender-mcp-iso-weld": "Welds",
    "blender-mcp-iso-support": "Supports", "blender-mcp-iso-north": "North arrow"}
ON_THE_SHEET = ("blender-mcp-title", "blender-mcp-note", "blender-mcp-north")  # drawn on the layout, not in the model
WEIGHTS = (5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100)  # hundredths of a mm: those a DXF knows
INHERITED = ("fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity", "fill-rule", "font-size", "font-weight", "text-anchor", "paint-order")


# ---- reading the sheet

def _rules(root):
    """The sheet's styles: [((how specific, order), steps, {property: value})]."""
    css = "\n".join("".join(c.data for c in s.childNodes) for s in root.getElementsByTagName("style"))
    out = []
    for n, (names, body) in enumerate(re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))):
        values = dict((k.strip(), v.strip()) for k, _, v in (p.partition(":") for p in body.split(";")) if v)
        for name in names.split(","):
            steps = [(re.match(r"[\w-]*", s).group(), set(re.findall(r"\.([\w-]+)", s))) for s in name.split()]
            out.append(((sum(len(c) for _, c in steps), sum(bool(t) for t, _ in steps), n), steps, values))
    return sorted(out, key=lambda r: r[0])


def _fits(steps, chain):
    """Does a selector pick the last element of this chain of (tag, classes)?"""
    hit = lambda s, e: (not s[0] or s[0] == e[0]) and s[1] <= e[1]  # noqa: E731
    if not hit(steps[-1], chain[-1]):
        return False
    left = list(steps[:-1])
    for e in reversed(chain[:-1]):
        if left and hit(left[-1], e):
            left.pop()
    return not left


def _shapes(root):
    """Everything the sheet paints, in order: [(element, its style, the classes around it from the outside in)]."""
    rules, out = _rules(root), []

    def walk(e, chain, style):
        chain = [*chain, (e.tagName, set(e.getAttribute("class").split()))]
        style = {k: v for k, v in style.items() if k in INHERITED}
        style.update({k: e.getAttribute(k) for k in INHERITED if e.hasAttribute(k)})
        for _, steps, values in rules:
            if _fits(steps, chain):
                style.update(values)
        style.update(dict((k.strip(), v.strip()) for k, _, v in (p.partition(":") for p in e.getAttribute("style").split(";")) if v))
        if e.tagName in ("path", "circle", "rect", "polygon", "text"):
            out.append((e, style, [c for _, c in chain]))
        for c in e.childNodes:
            if c.nodeType == 1 and c.tagName not in ("defs", "style"):
                walk(c, chain, style)
    walk(root, [], {})
    return out


def _rings(e):
    """The outlines of a shape on paper: [(points, is it closed)]."""
    at = lambda *names: [float(e.getAttribute(n) or 0) for n in names]  # noqa: E731
    if e.tagName == "rect":
        x, y, w, h = at("x", "y", "width", "height")
        return [(np.array([(x, y), (x + w, y), (x + w, y + h), (x, y + h)]), True)]
    if e.tagName == "circle":
        x, y, r = at("cx", "cy", "r")
        a = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        return [(np.stack([x + r * np.cos(a), y + r * np.sin(a)], 1), True)]
    if e.tagName == "polygon":
        return [(np.array([float(v) for v in re.findall(r"-?[\d.]+", e.getAttribute("points"))]).reshape(-1, 2), True)]
    out, now, key, nums = [], [], None, []

    def end(closed):
        if len(now) > 1:
            pts = np.array(now)
            if len(pts) > 2 and np.allclose(pts[0], pts[-1], atol=1e-9):
                pts, closed = pts[:-1], True
            out.append((pts, closed and len(pts) > 2))
    for t in re.findall(r"[A-Za-z]|-?\d*\.?\d+(?:e[-+]?\d+)?", e.getAttribute("d")):
        if t.isalpha():
            if t == "Z" or t == "z":
                end(True)
                now = now[:1]
            elif t not in "MLQ":
                raise ValueError(f"a path with {t!r} can't be written as DXF")
            key, nums = t, []
            continue
        nums.append(float(t))
        if key == "M" and len(nums) == 2:
            end(False)
            now, key, nums = [tuple(nums)], "L", []
        elif key == "L" and len(nums) == 2:
            now.append(tuple(nums))
            nums = []
        elif key == "Q" and len(nums) == 4:
            a, b, c = np.array(now[-1]), np.array(nums[:2]), np.array(nums[2:])
            now += [tuple((1 - k) ** 2 * a + 2 * k * (1 - k) * b + k * k * c) for k in np.arange(1, CURVE + 1) / CURVE]
            nums = []
    end(False)
    return out


def _area(rings, rule):
    """What a shape fills."""
    pieces = [(shapely.make_valid(shapely.Polygon(p)), float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])))
              for p, _ in rings if len(p) > 2]
    if not pieces:
        return shapely.Polygon()
    if rule == "evenodd":
        area = pieces[0][0]
        for p, _ in pieces[1:]:
            area = area.symmetric_difference(p)
        return area
    one, other = (shapely.union_all([p for p, s in pieces if (s > 0) == side]) for side in (True, False))
    return one.symmetric_difference(other)  # a ring the other way round is a hole inside another, and a piece of its own beside it


def _light(colour):
    """None for no paint, else whether it is white."""
    colour = (colour or "").strip().lower()
    if colour in ("none", "transparent"):
        return None
    if colour in ("#fff", "#ffffff", "white"):
        return True
    return False


def _size(value, other):
    return float(re.match(r"[\d.]+", value).group()) if value else other


def _layer(classes):
    for group in reversed(classes):
        for name in LAYERS:
            if name in group and not (name == "blender-mcp-equipment" and any(c in LAYERS for c in group if c.startswith("Ifc"))):
                return LAYERS[name]
        for c in group:
            if c.startswith("Ifc") and c != "IfcBuildingStorey" and "blender-mcp-equipment" not in group:
                return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", c[3:]).capitalize()
    return "Other"


def _seen(line, closed, masks):
    """What of a line isn't covered by white painted over it later: [(points, is it closed)]."""
    lo, hi = line.min(0), line.max(0)
    masks = [m for m, (x0, y0, x1, y1) in masks if x0 < hi[0] and x1 > lo[0] and y0 < hi[1] and y1 > lo[1]]
    if not masks:
        return [(line, closed)]
    whole = shapely.LineString(np.vstack([line, line[:1]]) if closed else line)
    left = whole
    for m in masks:
        left = left.difference(m)
    if left.equals(whole):
        return [(line, closed)]
    left = shapely.line_merge(left) if left.geom_type == "MultiLineString" else left
    return [(np.array(p.coords), False) for p in getattr(left, "geoms", [left]) if p.geom_type == "LineString" and p.length > 0.02]


def _painted(root):
    """The sheet as lines, filled areas and words on paper, without what white covers."""
    items, page = [], True
    for e, style, classes in _shapes(root):
        flat = set().union(*classes)
        item = {"layer": _layer(classes), "sheet": any(c in flat for c in ON_THE_SHEET)}
        if e.tagName == "text":
            words = "".join(c.data for c in e.childNodes if c.nodeType == 3)
            if words.strip():
                items.append({**item, "kind": "words", "text": words, "size": _size(style.get("font-size"), 2.5), "bold": style.get("font-weight") == "bold",
                              "anchor": style.get("text-anchor", "start"), "halo": _light(style.get("stroke", "none")) is True, "way": _way(e)})
            continue
        if page and e.tagName == "rect":  # the paper itself
            page = False
            continue
        rings, width = _rings(e), _size(style.get("stroke-width"), 0.3)
        fill, stroke = _light(style.get("fill", "#000")), _light(style.get("stroke", "none"))
        area = _area(rings, style.get("fill-rule")) if fill is not None else None
        white = [area] if fill is True and not area.is_empty else []
        if stroke is True:
            white.append(shapely.union_all([shapely.LineString(np.vstack([p, p[:1]]) if c else p) for p, c in rings]).buffer(width / 2, cap_style="flat"))
        for w in white:
            w = w.buffer(-0.01)  # what runs along its edge stays
            if not w.is_empty:
                for i in items:
                    if i["kind"] != "words" and i["sheet"] == item["sheet"]:
                        i["white"].append((w, w.bounds))
        if fill is False and not area.is_empty:
            items.append({**item, "kind": "area", "area": area, "white": []})
            if stroke is None and "blender-mcp" not in " ".join(flat):  # a wall gets its outline too, to snap to
                items += [{**item, "kind": "line", "points": p, "closed": c, "width": 0.13, "dash": None, "white": []} for p, c in rings]
        if stroke is False:
            dash = [float(v) for v in re.findall(r"[\d.]+", style.get("stroke-dasharray", ""))]
            items += [{**item, "kind": "line", "points": p, "closed": c, "width": width, "dash": tuple(dash) or None, "white": []} for p, c in rings]
    return items


def _way(e):
    """Where words start on paper and how they run: (point, along one mm of words, down one mm)."""
    at = np.array([float(e.getAttribute("x") or 0), float(e.getAttribute("y") or 0)])
    turn = re.match(r"\s*(\w+)\(([^)]*)\)", e.getAttribute("transform"))
    if not turn:
        return at, np.array([1.0, 0]), np.array([0, 1.0])
    v = [float(x) for x in re.findall(r"-?[\d.]+(?:e-?\d+)?", turn.group(2))]
    if turn.group(1) == "rotate":
        c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
        m, about = np.array([[c, -s], [s, c]]), np.array(v[1:3] or (0, 0))
        return m @ (at - about) + about, m[:, 0], m[:, 1]
    if turn.group(1) == "matrix":
        m = np.array([[v[0], v[2]], [v[1], v[3]]])
        return m @ at + v[4:6], m[:, 0], m[:, 1]
    raise ValueError(f"words with {turn.group(1)} can't be written as DXF")


# ---- writing the file

class _Out:
    """One space of the file: paper points become its own, and mm of paper its own size."""

    def __init__(self, doc, space, place, scale):
        self.doc, self.space, self.place, self.scale = doc, space, place, scale

    def attribs(self, item):
        if item["layer"] not in self.doc.layers:
            self.doc.layers.add(item["layer"], color=8 if item["layer"] == "Outlines" else 7)
        return {"layer": item["layer"]}

    def line(self, item):
        attribs = {**self.attribs(item), "lineweight": min(WEIGHTS, key=lambda w: abs(w - item["width"] * 100))}
        if item["dash"]:
            sizes = [v * self.scale for v in item["dash"]]
            name = "DASHED " + " ".join(f"{v:g}" for v in sizes)
            if name not in self.doc.linetypes:
                self.doc.linetypes.add(name, [sum(sizes), *(v * (-1) ** i for i, v in enumerate(sizes))], description="Above the cut")
            attribs.update(linetype=name, flags=128)  # the dashes run on round its corners
        for points, closed in _seen(item["points"], item["closed"], item["white"]):
            self.space.add_lwpolyline(self.place(points), close=closed, dxfattribs=attribs)

    def area(self, item):
        area = item["area"]
        for w, _ in item["white"]:
            area = area.difference(w)
        for p in getattr(area, "geoms", [area]):
            if p.geom_type == "Polygon" and p.area > 1e-4:
                hatch = self.space.add_hatch(color=256, dxfattribs=self.attribs(item))
                hatch.set_solid_fill(color=256, style=0)
                hatch.paths.add_polyline_path(self.place(np.array(p.exterior.coords)[:-1]), is_closed=True, flags=1)
                for r in p.interiors:
                    hatch.paths.add_polyline_path(self.place(np.array(r.coords)[:-1]), is_closed=True, flags=16)

    def words(self, item):
        at, along, down = item["way"]
        along, up = along * (1, -1), -down * (1, -1)  # paper runs down, CAD up
        angle = math.atan2(along[1], along[0])
        square = np.array([-math.sin(angle), math.cos(angle)])
        high = float(up @ square)  # leaning words are as high as they reach square to their line
        lean = math.degrees(math.atan2(up @ (math.cos(angle), math.sin(angle)), high))
        height = item["size"] * CAP * high * self.scale
        attribs = {**self.attribs(item), "style": "Arial bold" if item["bold"] else "Arial"}
        x, y = self.place(np.array([at]))[0]
        n = ("start", "middle", "end").index(item["anchor"])
        if item["halo"] and abs(lean) < 0.01:  # a background of the paper's colour keeps the lines behind them off the words
            x, y = np.array([x, y]) + square * height / 2
            text = item["text"].replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
            words = self.space.add_mtext(text, dxfattribs={**attribs, "char_height": height, "rotation": math.degrees(angle), "attachment_point": 4 + n})
            words.dxf.insert = (x, y)
            words.set_bg_color("canvas", scale=1.2)
            return
        text = self.space.add_text(item["text"].replace("%%", "%%%%%%"), height=height, rotation=math.degrees(angle),
                                   dxfattribs={**attribs, "oblique": lean, "width": float(np.linalg.norm(along)) / high})
        text.set_placement((x, y), align=(Align.LEFT, Align.CENTER, Align.RIGHT)[n])


def convert(svg: Path, out: Path) -> None:
    root = minidom.parse(str(svg)).documentElement
    x0, y0, wide, high = (float(v) for v in root.getAttribute("viewBox").split())
    group = next((g for g in root.getElementsByTagName("g") if g.getAttribute("ifc:plane") and g.getAttribute("ifc:matrix3")), None)
    doc = ezdxf.new("R2010", units=4)
    doc.header["$MEASUREMENT"], doc.header["$LWDISPLAY"], doc.header["$LTSCALE"] = 1, 1, 1.0
    doc.header["$PSLTSCALE"] = 0  # dashes are as long as the file says, in the model and on the layout
    doc.styles.add("Arial", font="arial.ttf")
    doc.styles.add("Arial bold", font="arialbd.ttf")
    sheet = lambda p: np.stack([p[:, 0] - x0, y0 + high - p[:, 1]], 1)  # noqa: E731
    model, page = doc.modelspace(), doc.paperspace()
    items = _painted(root)
    if group is None:
        inside = _Out(doc, model, sheet, 1.0)
        on_page = inside
    else:
        page_m, plane = np.array(json.loads(group.getAttribute("ifc:matrix3")), float), np.array(json.loads(group.getAttribute("ifc:plane")), float)
        scale, start = 1000 / page_m[0, 0], np.array([plane[:3, 3] @ plane[:3, 0], plane[:3, 3] @ plane[:3, 1]]) * 1000
        real = lambda p: np.stack([(p[:, 0] - page_m[0, 2]) * scale + start[0], (page_m[1, 2] - p[:, 1]) * scale + start[1]], 1)  # noqa: E731
        inside, on_page = _Out(doc, model, real, scale), _Out(doc, page, sheet, 1.0)
        page.page_setup(size=(wide, high), margins=(0, 0, 0, 0), units="mm")
        doc.layers.add("Viewport", color=8).dxf.plot = 0
        middle = real(np.array([[x0 + wide / 2, y0 + high / 2]]))[0]
        page.add_viewport(center=(wide / 2, high / 2), size=(wide, high), view_center_point=tuple(middle), view_height=high * scale, status=2,
                          dxfattribs={"layer": "Viewport", "flags": 16384 | 32768})  # its scale is locked
    for kind in ("area", "line", "words"):  # areas first: CAD draws in this order
        for item in items:
            if item["kind"] == kind:
                getattr(on_page if item["sheet"] else inside, kind)(item)
    centre = inside.place(np.array([[x0 + wide / 2, y0 + high / 2]]))[0]
    doc.set_modelspace_vport(height=high * inside.scale, center=tuple(centre))
    doc.saveas(out)


def write(folder: Path) -> list[str]:
    """A DXF beside every drawing-*.svg of the folder; their names."""
    out = []
    for svg in sorted(Path(folder).glob("drawing-*.svg")):
        convert(svg, svg.with_suffix(".dxf"))
        out.append(svg.with_suffix(".dxf").name)
    return out
