"""The verifier's own measuring of columns and beams, from their mesh: size across, length, which way they are turned and
the area of their cross-section against the published one; and what a beam's ends rest on. Shares nothing with the builder."""
import math
import re

import numpy as np

PUBLISHED = {  # name: (depth, width, flange thickness in mm, cross-section in cm2), as the section tables give them
    "IPE80": (80, 46, 5.2, 7.64), "IPE100": (100, 55, 5.7, 10.3), "IPE120": (120, 64, 6.3, 13.2), "IPE140": (140, 73, 6.9, 16.4),
    "IPE160": (160, 82, 7.4, 20.1), "IPE180": (180, 91, 8, 23.9), "IPE200": (200, 100, 8.5, 28.5),
    "IPE220": (220, 110, 9.2, 33.4), "IPE240": (240, 120, 9.8, 39.1), "IPE270": (270, 135, 10.2, 45.9),
    "IPE300": (300, 150, 10.7, 53.8), "IPE330": (330, 160, 11.5, 62.6), "IPE360": (360, 170, 12.7, 72.7),
    "IPE400": (400, 180, 13.5, 84.5), "IPE450": (450, 190, 14.6, 98.8), "IPE500": (500, 200, 16, 116),
    "IPE550": (550, 210, 17.2, 134), "IPE600": (600, 220, 19, 156), "HEA100": (96, 100, 8, 21.2), "HEA120": (114, 120, 8, 25.3),
    "HEA140": (133, 140, 8.5, 31.4), "HEA160": (152, 160, 9, 38.8), "HEA180": (171, 180, 9.5, 45.3),
    "HEA200": (190, 200, 10, 53.8), "HEA220": (210, 220, 11, 64.3), "HEA240": (230, 240, 12, 76.8),
    "HEA260": (250, 260, 12.5, 86.8), "HEA280": (270, 280, 13, 97.3), "HEA300": (290, 300, 14, 112.5),
    "HEA320": (310, 300, 15.5, 124.4), "HEA340": (330, 300, 16.5, 133.5), "HEA360": (350, 300, 17.5, 142.8),
    "HEA400": (390, 300, 19, 159), "HEA450": (440, 300, 21, 178), "HEA500": (490, 300, 23, 197.5),
    "HEA550": (540, 300, 24, 211.8), "HEA600": (590, 300, 25, 226.5), "HEA650": (640, 300, 26, 241.6),
    "HEA700": (690, 300, 27, 260.5), "HEA800": (790, 300, 28, 285.8), "HEA900": (890, 300, 30, 320.5),
    "HEA1000": (990, 300, 31, 346.8), "HEB100": (100, 100, 10, 26), "HEB120": (120, 120, 11, 34), "HEB140": (140, 140, 12, 43),
    "HEB160": (160, 160, 13, 54.3), "HEB180": (180, 180, 14, 65.3), "HEB200": (200, 200, 15, 78.1), "HEB220": (220, 220, 16, 91),
    "HEB240": (240, 240, 17, 106), "HEB260": (260, 260, 17.5, 118.4), "HEB280": (280, 280, 18, 131.4),
    "HEB300": (300, 300, 19, 149.1), "HEB320": (320, 300, 20.5, 161.3), "HEB340": (340, 300, 21.5, 170.9),
    "HEB360": (360, 300, 22.5, 180.6), "HEB400": (400, 300, 24, 197.8), "HEB450": (450, 300, 26, 218),
    "HEB500": (500, 300, 28, 238.6), "HEB550": (550, 300, 29, 254.1), "HEB600": (600, 300, 30, 270),
    "HEB650": (650, 300, 31, 286.3), "HEB700": (700, 300, 32, 306.4), "HEB800": (800, 300, 33, 334.2),
    "HEB900": (900, 300, 35, 371.3), "HEB1000": (1000, 300, 36, 400),
}
SIZE_TOL = 1.0  # mm
AREA_TOL = 0.015  # tables round, and a mesh makes curves of straight pieces
HELD = 10.0  # mm: an end this close to something rests on it


def expected(profile):
    """(width, depth, cross-section in mm2, flange thickness or None, is it round?) that a job's profile should give."""
    if isinstance(profile, str):
        plain = re.sub(r"[^A-Z0-9]", "", profile.upper())
        plain = re.sub(r"^HE(\d+)([AB])$", r"HE\2\1", plain)
        depth, width, flange, cm2 = PUBLISHED[plain]
        return width, depth, cm2 * 100.0, flange, False
    p, shape = profile, profile["shape"]
    if shape in ("circle", "pipe"):
        d = p["diameter"]
        return d, d, math.pi / 4 * (d ** 2 - ((d - 2 * p["wall"]) ** 2 if shape == "pipe" else 0)), None, True
    w, d = p["width"], p["depth"]
    if shape == "i":
        return w, d, w * d - (w - p["web"]) * (d - 2 * p["flange"]) + (4 - math.pi) * p.get("radius", 0) ** 2, p["flange"], False
    return w, d, w * d - ((w - 2 * p["wall"]) * (d - 2 * p["wall"]) if shape == "box" else 0), None, False


def member(verts, faces, profile, length, lean=0.0):
    """Measure a member in its own axes (mm): x across its width, y along its depth, z along it from 0 to its length. lean: how far its end
    cuts move along it per mm of depth, from its top edge; pushing the solid straight by that much makes them square and keeps its volume."""
    width, depth, area, flange, is_round = expected(profile)
    whole = float(np.ptp(verts[:, 2]))
    verts = verts - np.outer((verts[:, 1] - depth / 2) * lean, [0, 0, 1])
    lo, hi = verts.min(0), verts.max(0)
    a, b, c = (verts[faces[:, i]] for i in range(3))
    long = hi[2] - lo[2]
    got = abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6 / long
    problems, tol = [], SIZE_TOL + (0.005 * width if is_round else 0)
    if abs(hi[0] - lo[0] - width) > tol or abs(hi[1] - lo[1] - depth) > tol:
        problems.append(f"measures {hi[0] - lo[0]:.0f} x {hi[1] - lo[1]:.0f} mm across, expected {width:g} x {depth:g} (width x depth)")
    elif np.abs((lo + hi)[:2]).max() / 2 > SIZE_TOL:
        problems.append(f"is {np.linalg.norm((lo + hi)[:2]) / 2:.0f} mm off its line")
    elif flange:  # the inner corners of the flange tips tell a square section from the same one turned a quarter
        tips = [(sx * width / 2, sy * (depth / 2 - flange)) for sx in (-1, 1) for sy in (-1, 1)]
        if any(np.linalg.norm(verts[:, :2] - t, axis=1).min() > SIZE_TOL for t in tips):
            problems.append("is turned: its flanges aren't where they should be")
    if abs(lo[2]) > SIZE_TOL:
        problems.append(f"starts {lo[2]:.0f} mm from where it should")
    if abs(long - length) > SIZE_TOL:
        problems.append(f"is {long:.0f} mm long, expected {length:.0f}")
    if abs(got / area - 1) > (0.03 if is_round else AREA_TOL):
        problems.append(f"has a cross-section of {got / 100:.1f} cm2, expected {area / 100:.1f}")
    return {"size_mm": [round(float(v), 1) for v in (hi - lo)[:2]], "length_mm": round(whole, 1), "section_cm2": round(got / 100, 1), "problems": problems}


def _distance(p, a, b, c):
    """Distance from a point to each triangle."""
    n = np.cross(b - a, c - a)
    size = np.linalg.norm(n, axis=1)
    keep = size > 1e-9
    a, b, c, n = a[keep], b[keep], c[keep], n[keep] / size[keep][:, None]
    best, inside = np.full(len(a), np.inf), np.ones(len(a), bool)
    for s, e in ((a, b), (b, c), (c, a)):
        d = e - s
        t = np.clip(((p - s) * d).sum(1) / np.maximum((d ** 2).sum(1), 1e-12), 0, 1)
        best = np.minimum(best, np.linalg.norm(p - s - t[:, None] * d, axis=1))
        inside &= (np.cross(d, p - s) * n).sum(1) >= 0
    return np.where(inside, np.abs(((p - a) * n).sum(1)), best)


def _within(p, a, b, c):
    """Is a point inside a closed mesh (the solid angle its faces take up is a full one)?"""
    a, b, c = a - p, b - p, c - p
    la, lb, lc = (np.linalg.norm(v, axis=1) for v in (a, b, c))
    top = np.einsum("ij,ij->i", a, np.cross(b, c))
    low = la * lb * lc + (a * b).sum(1) * lc + (b * c).sum(1) * la + (c * a).sum(1) * lb
    return abs(float(np.arctan2(top, low).sum())) > math.pi


def ends(beam, others):
    """What holds the start and the end of a beam: a name for each, or None. beam: {"start": the middle of its top at one end,
    "along": unit vector, "length", "width", "depth", "down": from there to the bottom, straight down when left out}; others: {name: (verts, faces)}, everything in world mm."""
    side, out = np.array([-beam["along"][1], beam["along"][0], 0.0]) / np.hypot(*beam["along"][:2]), []
    down = beam.get("down", np.array([0.0, 0.0, -beam["depth"]]))
    for at in (beam["start"], beam["start"] + beam["along"] * beam["length"]):
        points = [at + side * x + down * z for x in (0, -beam["width"] / 2, beam["width"] / 2) for z in (0, 0.5, 1)]
        lo, hi = np.min(points, axis=0) - HELD, np.max(points, axis=0) + HELD
        found, nearest = None, HELD
        for name, (verts, faces) in others.items():
            if np.any(verts.min(0) > hi) or np.any(verts.max(0) < lo):
                continue
            a, b, c = (verts[faces[:, i]] for i in range(3))
            away = min(0.0 if _within(p, a, b, c) else float(_distance(p, a, b, c).min()) for p in points)
            if away < nearest or (found is None and away <= HELD):
                found, nearest = name, away
        out.append(found)
    return out
