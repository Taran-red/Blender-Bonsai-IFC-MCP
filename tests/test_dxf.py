"""Drawing sheets as DXF: what blender_mcp/dxf.py writes, and the verifier's own reading of it (blender/dxfcheck.py). No Blender."""
import sys
from pathlib import Path
from xml.dom import minidom

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "blender"), str(ROOT)]
pytest.importorskip("ezdxf")
pytest.importorskip("shapely")
import dxfcheck as dk  # noqa: E402
from blender_mcp import dxf  # noqa: E402

# 1:50, the model's origin at paper (100, 100): a wall 4000 x 200, a tank in front of a line, a dashed pipe, a number, a name and a title
SHEET = """<svg xmlns="http://www.w3.org/2000/svg" xmlns:ifc="http://www.ifcopenshell.org/ns" width="297.000mm" height="210.000mm" viewBox="50.000 0.000 297.000 210.000">
<defs><marker id="m"><polygon points="0 0, 10 3.5, 0 7"/></marker></defs>
<style><![CDATA[
.projection path { stroke: #222222; fill: none; stroke-opacity: 0.6; }
path { stroke-width: 0.3; } text { font-size: 2.5px; fill: #000; }
.IfcDoor path { stroke: #000; stroke-width: 0.25; fill: none; }
.blender-mcp-equipment path { fill: #fff; fill-rule: evenodd; stroke: #000; stroke-width: 0.25; }
.blender-mcp-overhead path { fill: none; stroke: #000; stroke-width: 0.18; stroke-dasharray: 1.4 0.7; }
.blender-mcp-dims path { stroke: #000; stroke-width: 0.13; fill: none; } .blender-mcp-dims text { font-size: 2.2px; text-anchor: middle; }
.blender-mcp-pipe-labels text { font-size: 2px; text-anchor: middle; stroke: #fff; stroke-width: 0.6; paint-order: stroke; }
.blender-mcp-title text { text-anchor: start; } .blender-mcp-title path { stroke: #000; stroke-width: 0.5; fill: none; }
]]></style>
<rect x="50.000" y="0.000" width="297.000" height="210.000" fill="#fff"/>
<g class="IfcBuildingStorey" ifc:guid="s" ifc:plane="[[1,0,0,0],[0,1,0,0],[0,0,1,1.2],[0,0,0,1]]" ifc:matrix3="[[20,0,100],[0,20,100],[0,0,1]]">
<g class="IfcWall" ifc:guid="w"><path d="M100,100 L180,100 L180,96 L100,96 L100,100"/></g>
<g class="IfcDoor" ifc:guid="d"><path d="M150,80 L150,90"/></g>
<g class="projection"><path d="M100,60 L180,60"/></g>
<g class="IfcTank blender-mcp-equipment" ifc:guid="t"><path d="M120,50 L140,50 L140,70 L120,70 L120,50"/></g>
<g class="blender-mcp-overheads"><g class="blender-mcp-overhead"><path d="M100,40 L180,40"/></g></g>
<g class="blender-mcp-pipe-labels"><g class="blender-mcp-pipe-label"><text x="90.000" y="50.000" transform="rotate(-90.000 90.000 50.000)">P-1 DN50</text></g></g>
</g>
<g class="blender-mcp-dims"><g class="blender-mcp-dim"><path d="M100,110 L180,110"/><text x="140.000" y="109.000">4000</text></g></g>
<g class="blender-mcp-title"><path class="frame" d="M60,10 L337,10 L337,200 L60,200 Z"/><text class="t1" x="62" y="195" style="font-size: 4.00px">Plan Ground</text></g>
</svg>"""
ISO = """<svg xmlns="http://www.w3.org/2000/svg" width="420.000mm" height="297.000mm" viewBox="0.000 0.000 420.000 297.000">
<style>.blender-mcp-iso path { fill: none; stroke: #000; stroke-width: 0.13; } .blender-mcp-iso path.gap { stroke: #fff; stroke-width: 2.6; } .blender-mcp-iso circle { fill: #000; }</style>
<rect x="0" y="0" width="420" height="297" fill="#fff"/>
<g class="blender-mcp-iso"><path class="run" d="M100,100 L200,100"/><path class="gap" d="M150,90 L150,110"/><path class="run" d="M150,90 L150,110"/>
<path class="run" d="M200,100 Q210,100 210,110"/><circle cx="50" cy="50" r="1"/>
<text x="0" y="0" style="font-size: 2.4px; text-anchor: middle" transform="matrix(0.00000 -1.00000 0.86603 0.50000 74.000 179.000)">155</text></g></svg>"""


@pytest.fixture
def made(tmp_path):
    def make(svg=SHEET, name="drawing-plan.svg"):
        (tmp_path / name).write_text(svg, encoding="utf-8")
        assert dxf.write(tmp_path) == [Path(name).with_suffix(".dxf").name]
        return dk.read(tmp_path / Path(name).with_suffix(".dxf"))
    return make


def on(d, layer, *kinds):
    return [e for e in d["entities"] if e["layer"] == layer and (not kinds or e["kind"] in kinds)]


def test_the_view_is_drawn_at_real_size_where_it_is_in_the_model(made):
    d = made()
    assert d["units"] == 4, "millimetres"
    (hatch,) = on(d, "Walls", "HATCH")
    pts = np.concatenate(hatch["rings"])
    assert np.allclose([pts.min(0), pts.max(0)], [(0, 0), (4000, 200)], atol=0.5)
    (line,) = on(d, "Dimensions", "LWPOLYLINE")
    assert np.allclose(np.ptp(line["points"], axis=0), (4000, 0), atol=0.5) and not line["paper"]


def test_a_section_keeps_the_model_s_place_along_and_heights(made):
    d = made(SHEET.replace("[[1,0,0,0],[0,1,0,0],[0,0,1,1.2],[0,0,0,1]]", "[[1,0,0,4],[0,0,-1,2.5],[0,1,0,0],[0,0,0,1]]"))
    pts = np.concatenate(on(d, "Walls", "HATCH")[0]["rings"])
    assert np.allclose([pts.min(0), pts.max(0)], [(4000, 0), (8000, 200)], atol=0.5)


def test_words_stay_words(made):
    words = {e["text"]: e for e in made()["entities"] if e["kind"] in ("TEXT", "MTEXT")}
    assert set(words) == {"4000", "P-1 DN50", "Plan Ground"}
    assert np.allclose(words["4000"]["at"], (2000, -450), atol=1) and words["4000"]["height"] == pytest.approx(2.2 * 0.716 * 50, rel=0.02)
    assert words["P-1 DN50"]["angle"] % 360 == pytest.approx(90)
    assert words["Plan Ground"]["paper"] and words["Plan Ground"]["height"] == pytest.approx(4 * 0.716, rel=0.02)


def test_what_a_white_part_covers_isn_t_drawn(made):
    lines = on(made(), "Outlines", "LWPOLYLINE")
    spans = sorted((e["points"][:, 0].min(), e["points"][:, 0].max()) for e in lines)
    assert np.allclose(spans, [(0, 1000), (2000, 4000)], atol=2), "the tank hides the middle of the line"


def test_a_pipe_above_the_cut_is_dashed_at_the_sheet_s_scale(made):
    d = made()
    (pipe,) = on(d, "Pipes above the cut")
    assert np.allclose(d["linetypes"][pipe["linetype"]], (1.4 * 50, -0.7 * 50))


def test_the_title_block_is_on_a_layout_that_shows_the_view_at_scale(made):
    d = made()
    frame = max(on(d, "Title block", "LWPOLYLINE"), key=lambda e: len(e["points"]))
    assert frame["paper"] and np.allclose([frame["points"].min(0), frame["points"].max(0)], [(10, 10), (287, 200)])
    (port,) = [e for e in d["entities"] if e["kind"] == "VIEWPORT" and e["id"] > 1]
    assert port["view_height"] / port["high"] == pytest.approx(50)
    at = np.array(port["at"]) + (np.array((0.0, 0.0)) - port["view_at"]) / 50  # the model's origin on the layout
    assert np.allclose(at, (100 - 50, 210 - 100), atol=0.01)


def test_a_sheet_without_a_scale_is_drawn_in_paper_size(made):
    d = made(ISO, "drawing-p-1-isometric.svg")
    (word,) = [e for e in d["entities"] if e["kind"] == "TEXT"]
    assert not word["paper"] and np.allclose(word["at"], (74, 297 - 179)) and word["angle"] % 360 == pytest.approx(90)
    assert word["lean"] == pytest.approx(30, abs=0.01), "forward, the way the words run"
    root = minidom.parseString(ISO).documentElement
    assert dk.problems(root, d, None, 1.0) == []
    word["lean"] = 0.0
    assert "lean" in " ".join(dk.problems(root, d, None, 1.0))
    lines = [e for e in d["entities"] if e["kind"] == "LWPOLYLINE"]
    flat = sorted((e["points"][:, 0].min(), e["points"][:, 0].max()) for e in lines if np.ptp(e["points"][:, 1]) < 1e-6)
    assert np.allclose(flat, [(100, 148.7), (151.3, 200)], atol=0.02), "the pipe behind is broken where another crosses in front"


# ---- the check

def picture(svg, ink=0):
    """A crude rendered sheet of SHEET, 4 pixels to the mm: (grey, paper point -> pixel)."""
    from PIL import Image, ImageDraw
    im = Image.new("L", (297 * 4, 210 * 4), 255)
    dr, px = ImageDraw.Draw(im), lambda x, y: ((x - 50) * 4, y * 4)
    dr.rectangle([*px(100, 96), *px(180, 100)], fill=0)
    for a, b in (((150, 80), (150, 90)), ((100, 60), (180, 60)), ((100, 110), (180, 110)), ((60, 10), (337, 10)), ((337, 10), (337, 200)), ((337, 200), (60, 200)), ((60, 200), (60, 10))):
        dr.line([*px(*a), *px(*b)], fill=ink)
    dr.rectangle([*px(120, 50), *px(140, 70)], fill=255, outline=0)
    for x in np.arange(100, 180, 2.1):
        dr.line([*px(x, 40), *px(min(180, x + 1.4), 40)], fill=0)
    dr.rectangle([*px(137, 107.4), *px(143, 109)], fill=60)  # words
    dr.rectangle([*px(88.6, 45), *px(90, 55)], fill=60)
    dr.rectangle([*px(62, 192), *px(80, 195)], fill=60)
    return np.asarray(im, float) / 255, lambda q: px(*q)


def wrong(tmp_path, change=lambda t: t, svg=SHEET, ink=0):
    (tmp_path / "drawing-plan.svg").write_text(svg, encoding="utf-8")
    dxf.write(tmp_path)
    file = tmp_path / "drawing-plan.dxf"
    file.write_text(change(file.read_text(encoding="utf-8")), encoding="utf-8")
    gray, px = picture(svg, ink)
    root = minidom.parseString(svg).documentElement
    place = lambda q: np.array([100 + q[0] / 50, 100 - q[1] / 50])  # noqa: E731
    return " | ".join(dk.problems(root, dk.read(file), place, 50, gray, px))


def edited(tmp_path, edit, ink=0):
    """The DXF changed through ezdxf itself, so that it stays a sound file."""
    import ezdxf

    def change(text):
        import io
        doc = ezdxf.read(io.StringIO(text))
        edit(doc.modelspace(), doc)
        out = io.StringIO()
        doc.write(out)
        return out.getvalue()
    return wrong(tmp_path, change, ink=ink)


def test_a_sound_file_passes(tmp_path):
    assert wrong(tmp_path) == ""


def first(space, layer, kind="LWPOLYLINE"):
    return next(e for e in space if e.dxf.layer == layer and e.dxftype() == kind)


@pytest.mark.parametrize("edit,said", [
    (lambda m, d: m.delete_entity(first(m, "Doors")), "missing"),
    (lambda m, d: first(m, "Doors").translate(100, 0, 0), "in the wrong place"),
    (lambda m, d: m.delete_entity(first(m, "Walls", "HATCH")), "missing"),
    (lambda m, d: m.add_lwpolyline([(1000, 2000), (2000, 2000)], dxfattribs={"layer": "Outlines"}), "hidden"),
    (lambda m, d: setattr(first(m, "Dimensions", "TEXT").dxf, "text", "4100"), "4000"),
    (lambda m, d: first(m, "Dimensions", "TEXT").translate(0, 500, 0), "4000"),
    (lambda m, d: setattr(first(m, "Doors").dxf, "layer", "Walls"), "layer"),
    (lambda m, d: d.header.__setitem__("$INSUNITS", 1), "millimetres"),
    (lambda m, d: setattr(next(v for v in d.paperspace() if v.dxftype() == "VIEWPORT" and v.dxf.id > 1).dxf, "view_height", 20000), "1:50"),
])
def test_the_check_finds_what_is_wrong(tmp_path, edit, said):
    assert said in edited(tmp_path, edit)


def test_words_held_at_their_end_stay_there(made):
    d = made(SHEET.replace('<text class="t1" x="62" y="195" style="font-size: 4.00px">', '<text x="300" y="195" style="text-anchor: end">'))
    (word,) = [e for e in d["entities"] if e.get("text") == "Plan Ground"]
    assert word["before"] == 1 and np.allclose(word["at"], (250, 15), atol=0.01)


@pytest.mark.parametrize("second,filled", [
    ("M190,100 L190,96 L200,96 L200,100 L190,100", 4000 * 200 + 500 * 200),  # the rest of the wall beyond a door, drawn the other way round
    ("M120,97 L130,97 L130,99 L120,99 L120,97", 4000 * 200 - 500 * 100),  # a duct inside it
])
def test_a_wall_in_two_pieces_or_with_a_hole_is_filled_as_on_the_sheet(made, second, filled):
    import shapely
    d = made(SHEET.replace("L100,96 L100,100", f"L100,96 L100,100 {second}"))
    area = shapely.Polygon()
    for h in on(d, "Walls", "HATCH"):
        for r in h["rings"]:
            area = area.symmetric_difference(shapely.Polygon(r))
    assert area.area == pytest.approx(filled, rel=0.001)


def test_many_faults_on_one_sheet_are_kept_short(tmp_path):
    def edit(m, d):
        for i in range(9):
            m.add_text(f"stray {i}", height=100, dxfattribs={"layer": "Walls"}).set_placement((0, 300 * i))
    said = edited(tmp_path, edit).split(" | ")
    assert len(said) == 4 and said[-1].endswith("more"), "so that the other sheets' faults are seen too"


def test_a_missing_line_is_found_where_thin_lines_are_only_grey(tmp_path):
    assert wrong(tmp_path, ink=190) == ""
    assert "missing" in edited(tmp_path, lambda m, d: m.delete_entity(first(m, "Doors")), ink=190)


def test_a_mixed_up_layer_is_found_where_a_wall_s_outline_is_drawn_twice(tmp_path, monkeypatch):
    twice = SHEET.replace('<g class="projection">', '<g class="projection"><path d="M100,100 L180,100 L180,96 L100,96 L100,100"/>')
    monkeypatch.setitem(globals(), "SHEET", twice)
    monkeypatch.setattr(sys.modules[__name__], "wrong", lambda p, change=lambda t: t, svg=twice, ink=0, was=wrong: was(p, change, svg, ink))

    def edit(m, d):
        for e in m:
            if e.dxf.layer == "Dimensions":
                e.dxf.layer = "Walls"
    assert wrong(tmp_path) == ""
    assert "same layer" in edited(tmp_path, edit)
