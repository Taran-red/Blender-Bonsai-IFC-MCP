"""The door and window schedule: marks, tags on a plan, the table's pages (blender/schedule.py), and the verifier's own
reading of them (blender/schedulecheck.py). Plain numbers and SVG, no IFC."""
import math
import sys
from xml.dom import minidom

import numpy as np
import pytest

from blender_mcp.state import ROOT

sys.path[:0] = [str(ROOT / "blender")]
import schedule  # noqa: E402
import schedulecheck as sc  # noqa: E402


def item(guid, kind="door", width=900, height=2100, storey="Ground", level=0.0, sill=0, words="", **kw):
    return {"guid": guid, "kind": kind, "width": width, "height": height, "sill": sill, "words": words, "storey": storey,
            "level": level, **kw}


# ---- marks

def test_equal_doors_share_a_mark_and_are_counted():
    rows = schedule.rows([item("a"), item("b"), item("c", width=800), item("w", "window", 1200, 1200, sill=900)])
    assert [(r["mark"], r["width"], r["quantity"]) for r in rows] == [("D1", 800, 1), ("D2", 900, 2), ("W1", 1200, 1)]
    assert rows[1]["guids"] == ["a", "b"]


def test_a_left_and_a_right_door_are_different():
    rows = schedule.rows([item("a", words="Single swing, hinged left"), item("b", words="Single swing, hinged right")])
    assert [r["mark"] for r in rows] == ["D1", "D2"]


def test_marks_start_on_the_lowest_storey():
    rows = schedule.rows([item("a", width=700, storey="Upper", level=3000.0), item("b", width=900)])
    assert [(r["mark"], r["width"]) for r in rows] == [("D1", 900), ("D2", 700)]


def test_storeys_and_sills_are_gathered():
    windows = [item("a", "window", sill=900), item("b", "window", sill=1500.2), item("c", "window", sill=900, storey="Upper", level=3000.0)]
    row, = schedule.rows(windows)
    assert row["where"] == "Ground 2, Upper 1" and row["sills"] == "900, 1500" and row["quantity"] == 3


# ---- tags

def quad(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def edges(q):
    return list(zip(q, q[1:] + q[:1]))


def wall_with_gap():
    """A wall 2.5 mm thick on paper along y 0 to 2.5, open from x 20 to 29."""
    return [edges(quad(0, 0, 20, 2.5)), edges(quad(29, 0, 60, 2.5))]


def far(p, q):
    return min(math.dist(p, (min(max(p[0], x0), x1), min(max(p[1], y0), y1))) for x0, y0, x1, y1 in [(q[0][0], q[0][1], q[2][0], q[2][1])])


def test_a_tag_stands_beside_its_door_and_off_the_wall():
    door = quad(20, 0, 29, 2.5)
    (t,), = [schedule.place([{"mark": "D1", "quad": door}], wall_with_gap(), [], [])]
    assert t["r"] < far((t["x"], t["y"]), door) < t["r"] + 3
    assert t["leader"] is None


def test_a_tag_keeps_off_words_and_other_tags():
    door = quad(20, 0, 29, 2.5)
    words = [quad(10, -9, 40, -0.5)]  # everything on one side is taken
    (t,), = [schedule.place([{"mark": "D1", "quad": door}], wall_with_gap(), [], words)]
    assert t["y"] > 2.5
    two = [{"mark": "D1", "quad": quad(20, 0, 24, 2.5)}, {"mark": "D2", "quad": quad(25, 0, 29, 2.5)}]
    a, b = schedule.place(two, wall_with_gap(), [], [])
    assert math.dist((a["x"], a["y"]), (b["x"], b["y"])) > a["r"] + b["r"]


def test_a_tag_is_never_nearer_another_opening_without_a_leader():
    openings = [{"mark": f"W{i}", "quad": quad(6 * i, 0, 6 * i + 5, 2.5)} for i in range(6)]
    for i, t in enumerate(schedule.place(openings, [], [], [])):
        own = far((t["x"], t["y"]), openings[i]["quad"])
        assert t["leader"] or all(own < far((t["x"], t["y"]), o["quad"]) for j, o in enumerate(openings) if j != i)


def test_a_tag_covers_a_dimension_line_rather_than_a_door_swing():
    """Below the door is its swing, above it dimension lines everywhere: a covered swing can't be read, a line can."""
    door, swing = quad(20, 0, 29, 2.5), [((float(x), -12.0), (float(x), -0.5)) for x in range(8, 42, 2)]
    lines = [((-9.0, 2.5 + 1.5 * i), (60.0, 2.5 + 1.5 * i)) for i in range(1, 14)]
    t, = schedule.place([{"mark": "D1", "quad": door}], wall_with_gap(), lines, [], swing)
    assert all(schedule._off(np.array([[t["x"], t["y"]]]), *schedule._pieces(swing))[0] > t["r"] + 1.9)


def test_no_place_at_all_gives_no_tag():
    assert schedule.place([{"mark": "D1", "quad": quad(20, 0, 29, 2.5)}], [], [], [quad(-90, -90, 90, 90)]) == [None]


# ---- the table

def many(n):
    return schedule.rows([item(f"d{i}", width=600 + 10 * i) for i in range(n)] + [item("w", "window", sill=900)])


def test_a_short_schedule_is_one_page():
    (page,) = schedule.pages(many(3), 130)
    assert [ln["what"] for ln in page] == ["heading", "head", "row", "row", "row", "gap", "heading", "head", "row"]


def test_a_long_schedule_runs_on_with_its_headings():
    pages = schedule.pages(many(40), 130)
    assert len(pages) > 1 and all(sum(ln["h"] for ln in p) <= 130 for p in pages)
    assert all([ln["what"] for ln in p[:2]] == ["heading", "head"] for p in pages)
    assert sum(ln["what"] == "row" for p in pages for ln in p) == 41
    assert all(p[-1]["what"] == "row" for p in pages)  # no heading left alone at the foot


def test_a_column_with_nothing_in_it_is_left_out():
    rows = schedule.rows([item("a", words="Double door"), item("w", "window", sill=900)])
    doc = minidom.parseString("<svg/>")
    said = sc.printed([schedule.table(doc, schedule.pages(rows, 400)[0], 0, 0)])
    assert "words" in said[0][1] and "words" not in said[1][1]


# ---- the checker reads what was drawn

def sheet(rows):
    doc = minidom.parseString("<svg/>")
    for page in schedule.pages(rows, 400):
        doc.documentElement.appendChild(schedule.table(doc, page, 0, 0))
    outer = doc.createElement("g")
    for n in list(doc.documentElement.childNodes):
        outer.appendChild(n)
    return outer


def measured(**changes):
    out = {"a": {"kind": "door", "sizes": [(900, 2100)], "sill": 0, "storey": "Ground"},
           "b": {"kind": "door", "sizes": [(900, 2100)], "sill": 0, "storey": "Ground"},
           "w": {"kind": "window", "sizes": [(1200, 1200)], "sill": 900, "storey": "Ground"}}
    out.update(changes)
    return out


ROWS = schedule.rows([item("a"), item("b"), item("w", "window", 1200, 1200, sill=900)])


def test_a_true_schedule_passes(tmp_path):
    schedule.write_csv(tmp_path / "schedule.csv", ROWS)
    listed = sc.read_csv(tmp_path / "schedule.csv")
    assert sc.schedule_problems(sc.printed([sheet(ROWS)]), listed, measured()) == []


@pytest.mark.parametrize("change,word", [
    ({"a": {"kind": "door", "sizes": [(1000, 2100)], "sill": 0, "storey": "Ground"}}, "1000"),
    ({"w": {"kind": "window", "sizes": [(1200, 1200)], "sill": 1100, "storey": "Ground"}}, "sill"),
    ({"b": {"kind": "door", "sizes": [(900, 2100)], "sill": 0, "storey": "Upper"}}, "Upper"),
    ({"x": {"kind": "door", "sizes": [(900, 2100)], "sill": 0, "storey": "Ground"}}, "not in the schedule")])
def test_a_schedule_that_disagrees_with_the_model(tmp_path, change, word):
    schedule.write_csv(tmp_path / "schedule.csv", ROWS)
    listed = sc.read_csv(tmp_path / "schedule.csv")
    assert word in " ".join(sc.schedule_problems(sc.printed([sheet(ROWS)]), listed, measured(**change)))


def test_a_printed_number_that_was_changed(tmp_path):
    schedule.write_csv(tmp_path / "schedule.csv", ROWS)
    listed, page = sc.read_csv(tmp_path / "schedule.csv"), sheet(ROWS)
    cell = next(t for t in page.getElementsByTagName("text") if t.getAttribute("data-col") == "quantity" and t.firstChild.data == "2")
    cell.firstChild.data = "3"
    assert "D1" in " ".join(sc.schedule_problems(sc.printed([page]), listed, measured()))


def tagged(mark, quad_, others=(), words=()):
    doc = minidom.parseString("<svg/>")
    placed = schedule.place([{"mark": mark, "quad": quad_}, *others], wall_with_gap(), [], words)
    doc.documentElement.appendChild(schedule.tags(doc, [{**t, "mark": o["mark"], "kind": "door", "high": False}
                                                        for t, o in zip(placed, [{"mark": mark}, *others])]))
    return doc.documentElement


def test_tags_are_matched_to_the_opening_beside_them():
    d1, d2 = quad(20, 0, 24, 2.5), quad(25, 0, 29, 2.5)
    root = tagged("D1", d1, [{"mark": "D2", "quad": d2}])
    spots = {"a": ("D1", np.array(d1)), "b": ("D2", np.array(d2))}
    assert sc.tag_problems(sc.tags(root), spots, []) == ([], {"a", "b"})
    swapped = {"a": ("D2", np.array(d1)), "b": ("D1", np.array(d2))}
    assert len(sc.tag_problems(sc.tags(root), swapped, [])[0]) == 2


def test_a_missing_tag_and_one_over_a_number():
    d1, d2 = quad(20, 0, 24, 2.5), quad(40, 0, 49, 2.5)
    root = tagged("D1", d1)
    tag, = sc.tags(root)
    problems, seen = sc.tag_problems([tag], {"a": ("D1", np.array(d1)), "b": ("D2", np.array(d2))},
                                     [(np.array(tag["at"]), 2.0, 0.8, np.array([1.0, 0.0]))])
    assert seen == {"a"} and any("D2" in p for p in problems) and any("over" in p for p in problems)


def test_a_tag_fits_between_a_wall_and_the_first_row_of_numbers():
    import dimensions
    assert dimensions.FIRST - 0.7 - dimensions.TEXT >= 2 * schedule.radius("D10") + 0.5
