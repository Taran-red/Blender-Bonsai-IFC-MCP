"""Standard paper for the drawings: the smallest ISO A size that holds every view of a set, or the finest usual scale that
fits a size the job names. One size and one way up for the whole set, as a set is printed. Pure Python."""

SIZES = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}  # landscape, mm
SCALES = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)  # ISO 5455
BORDER = 10.0  # mm of paper outside the frame
PAD = 5.0  # mm between the frame and a drawing


def choose(needs, paper, title_h):
    """(size, width, height) of the sheet that holds every view, or None. needs: (width, height) of each view on paper with
    what is drawn around it; paper: a size's name or "auto". Landscape unless only an upright sheet of that size will do."""
    for name in SIZES if paper == "auto" else (paper,):
        long, short = SIZES[name]
        for w, h in ((long, short), (short, long)):
            if all(nw <= w - 2 * (BORDER + PAD) + 1e-6 and nh <= h - 2 * (BORDER + PAD) - title_h + 1e-6 for nw, nh in needs):
                return name, w, h
    return None


def at_scale(views, scale):
    return [(w / scale + ax, h / scale + ay) for (w, h), (ax, ay) in views]


def scales(views, paper, title_h):
    """The usual scales at which every view should fit that paper, finest first. views: ((width, height) in the model, mm;
    (width, height) of the paper that dimensions and marks take around it)."""
    return [s for s in SCALES if choose(at_scale(views, s), paper, title_h)]


def too_big(views, needs, paper, scale, title_h):
    """What to tell someone whose drawings don't fit the paper and scale they asked for."""
    largest = max(needs, key=lambda n: n[0] * n[1])
    ways = []
    bigger = choose(needs, "auto", title_h)
    if bigger:
        ways.append(f"paper {bigger[0]} at this scale")
    coarser = [s for s in scales(views, paper, title_h) if s > scale]
    if coarser:
        ways.append(f"scale 1:{coarser[0]} on {paper}")
    return (f"the drawings don't fit {paper} at 1:{scale} (the largest needs {largest[0]:.0f} x {largest[1]:.0f} mm with its dimensions). "
            + ("Use " + " or ".join(ways) + ", or leave the scale out and it is chosen." if ways else 'Use "paper": "fit".'))
