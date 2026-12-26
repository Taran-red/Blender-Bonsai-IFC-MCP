"""The plan of a large building: what stands far away changes nothing beside a door, and isn't looked at for every door again."""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "blender"))
import drawcheck  # noqa: E402
import rooms  # noqa: E402
import schedule  # noqa: E402
import schedulecheck  # noqa: E402

SIDE = 5000.0  # mm: every room is this wide and deep


def box(x0, y0, x1, y1):
    c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [(*a, *b) for a, b in zip(c, c[1:] + c[:1])]


def block(wide, deep):
    """A block of square rooms, every one with a door in its south wall: (walls, holes)."""
    walls, holes = [], []
    for j in range(deep + 1):
        walls.append(box(0, j * SIDE, wide * SIDE + 100, j * SIDE + 100))
        for i in range(wide if j < deep else 0):
            holes.append({"edges": box((i + 0.4) * SIDE, j * SIDE, (i + 0.4) * SIDE + 900, j * SIDE + 100), "true": True})
    for j in range(deep):
        walls += [box(i * SIDE, j * SIDE + 100, i * SIDE + 100, (j + 1) * SIDE) for i in range(wide + 1)]
    return walls, holes


def tagging(wide, deep):
    """What schedule.place is given for that block, on paper at 1:100."""
    walls, holes = block(wide, deep)
    quad = lambda e: [(p[0] / 100, p[1] / 100) for p in e]  # noqa: E731
    pieces = lambda e: [((p[0] / 100, p[1] / 100), (p[2] / 100, p[3] / 100)) for p in e]  # noqa: E731
    words = [[(x, y), (x + 8, y), (x + 8, y + 2), (x, y + 2)] for i in range(wide) for j in range(deep) for x, y in [(i * 50 + 20, j * 50 + 25)]]
    return [{"mark": f"D{n % 7 + 1}", "quad": quad(h["edges"])} for n, h in enumerate(holes)], [pieces(w) for w in walls], words


def test_tags_dont_depend_on_what_stands_far_away():
    openings, walls, words = tagging(3, 2)
    here = schedule.place(openings, walls, [], words)
    more, others, texts = tagging(3, 2)
    move = lambda e: [tuple(np.array(p) + 1000) for p in e]  # noqa: E731
    far = [{**o, "quad": move(o["quad"])} for o in more]
    lines = [tuple(np.array(p) + 1000 for p in piece) for w in others for piece in w]
    there = schedule.place(openings + far, [*walls, [(a, b) for a, b in lines]], lines, words + [move(t) for t in texts], [lines])
    assert here == there[:len(here)] and None not in there


def test_a_large_plan_is_tagged_and_dimensioned_in_seconds():
    openings, walls, words = tagging(25, 12)
    start = time.perf_counter()
    placed = schedule.place(openings, walls, [p for w in walls for p in w] * 3, words)
    tagged = time.perf_counter()
    walls, holes = block(25, 12)
    found = rooms.dimension(walls, holes, texts=[(x * 100, y * 100, x * 100 + 800, y * 100 + 200) for t in words for x, y in t[:1]], lines=[e for w in walls for e in w])
    done = time.perf_counter()
    assert None not in placed and len(found) >= 25 * 12 * 2
    assert tagged - start < 30 and done - tagged < 30, (tagged - start, done - tagged)


def test_tags_and_dimensions_of_a_large_plan_are_checked_in_seconds():
    n = 500
    openings = {f"g{i}": (f"D{i}", np.array([[i % 25 * 50, i // 25 * 50], [i % 25 * 50 + 9, i // 25 * 50], [i % 25 * 50 + 9, i // 25 * 50 + 1], [i % 25 * 50, i // 25 * 50 + 1]], float)) for i in range(n)}
    tags = [{"mark": f"D{i}", "at": np.array([i % 25 * 50 + 4.0, i // 25 * 50 + 4.0]), "r": 2.2, "points_at": None} for i in range(n)]
    line = lambda i: {"mm": 1000.0, "a": np.array([i * 20.0, 0.0]), "b": np.array([i * 20.0 + 10, 0.0]), "box": (np.array([i * 20.0 + 5, 1.0]), 1.0, 0.8, np.array([1.0, 0.0]))}  # noqa: E731
    places = {(1.0, 0.0): {i * 20.0 + k for i in range(n) for k in np.linspace(0, 10, 21)}}
    start = time.perf_counter()
    assert schedulecheck.tag_problems(tags, openings, []) == ([], set(openings))
    assert drawcheck.dim_problems([line(i) for i in range(n)], 100, places) == []
    assert time.perf_counter() - start < 12
    wrong = [*tags[1:], {**tags[0], "mark": "D9"}]
    assert schedulecheck.tag_problems(wrong, openings, [])[0] == ["the tag D9 stands beside D0"]
    off = {**line(3), "a": np.array([60.3, 0.0]), "b": np.array([70.3, 0.0])}
    assert drawcheck.dim_problems([off], 100, places) == ["the dimension 1000 ends 30 mm from any edge in the model"]
