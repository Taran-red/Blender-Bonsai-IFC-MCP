"""Standard paper sheets: which size and scale a set of drawings gets (blender/paper.py), the title block on wide sheets,
the picture that holds them all (blender_mcp/render.py), and the verifier's own reading of a sheet (blender/drawcheck.py)."""
import sys
from xml.dom import minidom

import pytest

from blender_mcp import render, schema
from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "tests")]
import drawcheck as dc  # noqa: E402
import paper  # noqa: E402

TITLE = 24


def test_the_smallest_size_that_holds_every_view():
    assert paper.choose([(150, 120), (90, 60)], "auto", TITLE) == ("A4", 297, 210)
    assert paper.choose([(150, 120), (300, 60)], "auto", TITLE) == ("A3", 420, 297)  # one long view: the whole set is A3
    assert paper.choose([(700, 400)], "auto", TITLE) == ("A1", 841, 594)


def test_a_tall_view_turns_the_sheet():
    assert paper.choose([(150, 200)], "auto", TITLE) == ("A4", 210, 297)


def test_a_named_size_is_kept_or_refused():
    assert paper.choose([(150, 120)], "A2", TITLE) == ("A2", 594, 420)
    assert paper.choose([(400, 120)], "A4", TITLE) is None
    assert paper.choose([(5000, 120)], "auto", TITLE) is None


def test_the_finest_usual_scale_that_fits():
    # a 20 x 10 m building with 50 x 40 mm of dimensions around it
    views = [((20000, 10000), (50, 40))]
    assert paper.scales(views, "A3", TITLE)[0] == 100  # 1:50 would need 450 mm
    assert paper.scales(views, "A1", TITLE)[0] == 50
    assert paper.scales([((900, 900), (50, 40))], "A4", TITLE)[0] == 10
    assert paper.scales(views, "A3", TITLE)[1] == 200  # the next one to try


def test_too_big_says_what_would_do():
    words = paper.too_big([((20000, 10000), (50, 40))], [(450, 240)], "A3", 50, TITLE)
    assert "A3" in words and "1:50" in words and "A2" in words and "1:100" in words


# ---- the job

def job(**drawings):
    return {"job_id": "t-r1", "drawings": drawings}


@pytest.mark.parametrize("value,good", [("A3", True), ("auto", True), ("fit", True), ("A5", False), ("a3", False)])
def test_the_job_names_its_paper(value, good):
    import json
    whole = json.loads((ROOT / "jobs/examples/demo-corner-house-r1.json").read_text(encoding="utf-8"))
    whole["outputs"]["drawings"]["paper"] = value
    problems = schema.report(whole, False)
    assert ("paper" not in str(problems.get("problems"))) == good, problems


# ---- the title block

def test_a_title_block_stays_readable_on_a_wide_sheet():
    import drawings
    doc = minidom.parseString('<svg xmlns="http://www.w3.org/2000/svg"/>')
    fields = [("project", "Project", "Corner house"), ("scale", "Scale", "1:100"), ("sheet", "Sheet", "1 of 8"), ("date", "Date", "2026-12-22")]
    doc.documentElement.appendChild(drawings.title_block(doc, 10, 10, 831, 584, "Plan Ground", fields, "h.ifc", 100))
    root = minidom.parseString(doc.toxml()).documentElement
    assert dc.title_problems(root, {k: v for k, _, v in fields}) == []
    xs = [float(t.getAttribute("x")) for t in root.getElementsByTagName("text")]
    assert min(xs) > 831 - 290  # in the bottom right corner, not stretched across the sheet


# ---- every view in one picture

def test_big_sheets_make_a_compact_picture():
    boxes, w, h = render.sheet_layout([(420, 297)] * 8)
    assert max(w, h) < 5000 and max(w, h) < 2 * min(w, h)
    assert len({b[:2] for b in boxes}) == 8


def test_two_a4_sheets_go_side_by_side():
    boxes, _, _ = render.sheet_layout([(297, 210)] * 4)
    assert boxes[0][1] == boxes[1][1] and boxes[2][1] > boxes[1][1]


def test_the_picture_never_outgrows_what_a_browser_can_draw():
    boxes, w, h = render.sheet_layout([(1189, 841)] * 9)
    assert max(w, h) <= render.PICTURE_MAX
    assert boxes[0][2] / boxes[0][3] == pytest.approx(1189 / 841, abs=0.01)


# ---- the verifier's reading

def sheet(width="420mm", height="297mm", view="0 0 420 297", line="M100,100 L200,150", dim="M100,90 L200,90"):
    return minidom.parseString(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="{view}">'
        f'<g class="section"><path d="{line}"/></g><g class="blender-mcp-dims"><path d="{dim}"/></g>'
        '<g class="blender-mcp-title"><path class="frame" d="M10,10 L410,10 L410,287 L10,287 Z"/>'
        '<path class="frame" d="M133,263 L410,263"/></g></svg>').documentElement


def test_a_good_sheet_reads_back():
    assert dc.sheet_problems(sheet(), "A3") == []
    assert dc.paper_name(sheet()) == "A3"
    assert dc.paper_name(sheet(width="297mm", height="420mm")) == "A3"
    assert dc.paper_name(sheet(width="419mm")) is None


@pytest.mark.parametrize("change,word", [
    ({"width": "594mm"}, "A3"), ({"view": "0 0 840 594"}, "scale"), ({"line": "M100,100 L415,150"}, "frame"),
    ({"dim": "M100,270 L200,270"}, "title block")])
def test_a_bad_sheet_is_caught(change, word):
    assert word in str(dc.sheet_problems(sheet(**change), "A3"))


def test_pdf_pages_are_measured():
    raw = b"<</Type /Page /MediaBox [0 0 1190.5 841.9] /X 1>> <</Type /Pages>> <</Type/Page/MediaBox[0 0 595 842]>>"
    assert dc.pdf_pages_mm(raw) == [pytest.approx((420, 297), abs=0.3), pytest.approx((210, 297), abs=0.3)]


def test_many_large_sheets_get_several_pictures_you_can_still_read():
    sizes = [(1189, 841)] * 17  # a ten-storey building at 1:100
    pictures = render.pictures(sizes)
    assert [i for first, last, *_ in pictures for i in range(first, last)] == list(range(17))  # each view once, in order
    for first, last, boxes, w, h in pictures:
        assert len(boxes) == last - first and max(w, h) <= render.PICTURE_MAX
        assert all(b[2] / 1189 >= render.MIN_PX_PER_MM - 0.01 for b in boxes)
    assert 1 < len(pictures) <= 4


def test_a_few_sheets_stay_in_one_picture():
    for sizes in ([(420, 297)] * 8, [(1189, 841)] * 2, [(5000, 4000)]):
        (first, last, boxes, w, h), = render.pictures(sizes)
        assert (first, last) == (0, len(sizes)) and (boxes, w, h) == render.sheet_layout(sizes)


def test_the_checker_reads_several_pictures_as_one():
    import numpy as np
    import drawcheck as dc
    a, b = np.ones((40, 30), np.float32), np.ones((20, 50), np.float32)
    a[12, 7] = b[5, 9] = 0
    b2 = np.repeat(np.repeat(b, 2, 0), 2, 1)  # a screen that draws two pixels for one
    layout = [{"file": "drawings.png", "px": [30, 40], "views": {"p.svg": [2, 3, 20, 30]}},
              {"file": "drawings-2.png", "px": [50, 20], "views": {"q.svg": [4, 1, 40, 15]}}]
    gray, boxes, ink = dc.stack(layout, {"drawings.png": a, "drawings-2.png": b2}.get)
    boxes = {f: b.astype(int) for f, b in boxes.items()}
    assert gray.shape == (80, 100) and ink["drawings.png"] == 1 / 1200 and ink["drawings-2.png"] == 1 / 1000
    assert gray[boxes["p.svg"][1] + 9, boxes["p.svg"][0] + 5] == 0  # (7, 12) on the first picture
    assert gray[boxes["q.svg"][1] + 8, boxes["q.svg"][0] + 10] == 0  # (9, 5) on the second, twice as large
    assert gray[60, 40] == 1  # beside the first picture: paper
