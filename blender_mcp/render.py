"""Render a job's drawing-*.svg files with headless Edge (or Chrome): drawings.png, every view on one sheet for the agent
to look at, and drawings.pdf, one true-scale page per view for people.

msedge.exe hands the work to another process and returns at once, so the output file is awaited, not the process.
Each call gets its own throwaway profile, so it never attaches to the user's open browser.
"""
import html
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import host as hostmod

PX_PER_MM = 3.0
SHEET_MAX_W = 1840  # px: two A4 sheets side by side
PICTURE_MAX = 7000  # px, either way: what headless browsers draw reliably
GAP = 16  # px


def browser_exe() -> Path | None:
    candidates = [os.environ.get("BLENDER_MCP_BROWSER", "")]
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("LOCALAPPDATA", "")):
        candidates += [rf"{base}\Microsoft\Edge\Application\msedge.exe", rf"{base}\Google\Chrome\Application\chrome.exe"]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


def _headless(args: list[str], out: Path, timeout: float) -> None:
    exe = browser_exe()
    if exe is None:
        raise FileNotFoundError("no Edge or Chrome found to render drawings (set BLENDER_MCP_BROWSER)")
    out.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="blender-mcp-browser-", ignore_cleanup_errors=True) as profile:
        proc = subprocess.Popen([str(exe), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                        "--disable-extensions", "--hide-scrollbars", f"--user-data-dir={profile}", *args],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=hostmod.NO_WINDOW)
        deadline = time.monotonic() + timeout
        try:
            while not _whole(out):
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{exe.name} wrote no whole {out.name} within {timeout:.0f}s")
                time.sleep(0.2)
            try:
                proc.wait(5)  # it exits by itself, nearly always
            except subprocess.TimeoutExpired:
                pass
        finally:
            if proc.poll() is None:
                _stop(proc)
            time.sleep(0.5)  # let go of its profile before that is removed


def _whole(out: Path) -> bool:
    """Is the picture or document written to its end?"""
    try:
        with out.open("rb") as f:
            f.seek(max(0, out.stat().st_size - 1024))
            end = f.read()
    except OSError:
        return False
    return b"%%EOF" in end if out.suffix == ".pdf" else end.endswith(b"IEND\xaeB`\x82")


def _stop(proc: subprocess.Popen) -> None:
    """The browser this module started, with the processes it started itself."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=hostmod.NO_WINDOW)
    else:
        proc.kill()
    proc.wait(10)


def svg_size_mm(path: Path) -> tuple[float, float]:
    import re
    head = path.read_text(encoding="utf-8")[:2000]
    w = re.search(r'width="([\d.]+)mm"', head)
    h = re.search(r'height="([\d.]+)mm"', head)
    return float(w.group(1)), float(h.group(1))


def _shelves(sizes, px, max_w):
    boxes, x, y, row_h, width = [], GAP, GAP, 0, 0
    for w_mm, h_mm in sizes:
        w, h = round(w_mm * px), round(h_mm * px)
        if x > GAP and x + w + GAP > max_w:
            x, y, row_h = GAP, y + row_h + GAP, 0
        boxes.append((x, y, w, h))
        x += w + GAP
        row_h = max(row_h, h)
        width = max(width, x)
    return boxes, max(width, 200), y + row_h + GAP


def sheet_layout(sizes: list[tuple[float, float]]) -> tuple[list[tuple[int, int, int, int]], int, int]:
    """Shelf packing at PX_PER_MM: (left, top, width, height) per view, and the picture's width and height. Large sheets get
    a wider picture rather than one long column, and fewer pixels if it would outgrow PICTURE_MAX."""
    px = PX_PER_MM
    while True:
        max_w = SHEET_MAX_W
        boxes, w, h = _shelves(sizes, px, max_w)
        while h > 1.8 * max(w, max_w) and max_w < PICTURE_MAX:
            max_w = min(PICTURE_MAX, round(max_w * 1.2))
            boxes, w, h = _shelves(sizes, px, max_w)
        if max(w, h) <= PICTURE_MAX or px < 0.3:
            return boxes, w, h
        px *= 0.9


def render(folder: Path, timeout: float = 90) -> dict:
    """drawings.png and drawings.pdf from folder/drawing-*.svg (in native.json's order when it lists them)."""
    files = []
    native = folder / "native.json"
    if native.is_file():
        files = [v["file"] for v in (json.loads(native.read_text(encoding="utf-8")).get("drawings") or {}).get("views", [])]
    files = [f for f in files if (folder / f).is_file()] or sorted(p.name for p in folder.glob("drawing-*.svg"))
    if not files:
        raise FileNotFoundError("no drawing-*.svg to render")
    sizes = [svg_size_mm(folder / f) for f in files]
    boxes, sheet_w, sheet_h = sheet_layout(sizes)
    imgs = "".join(f'<img src="{html.escape(f)}" style="position:absolute;left:{l}px;top:{t}px;width:{w}px;height:{h}px;'
                   f'outline:1px solid #bbb">' for f, (l, t, w, h) in zip(files, boxes))
    sheet = folder / "_sheet.html"
    sheet.write_text(f'<!DOCTYPE html><html><body style="margin:0;background:#fff;width:{sheet_w}px;height:{sheet_h}px">'
                     f"{imgs}</body></html>", encoding="utf-8")
    pages = "".join(f'<div style="page:v{i};break-after:page"><img src="{html.escape(f)}" '
                    f'style="display:block;width:{w:.3f}mm;height:{h:.3f}mm"></div>' for i, (f, (w, h)) in enumerate(zip(files, sizes)))
    rules = "".join(f"@page v{i} {{ size: {w:.3f}mm {h:.3f}mm; margin: 0 }}" for i, (w, h) in enumerate(sizes))
    book = folder / "_pages.html"
    book.write_text(f"<!DOCTYPE html><html><head><style>@page {{ margin: 0 }} body {{ margin: 0 }} {rules}</style></head>"
                    f"<body>{pages}</body></html>", encoding="utf-8")
    try:
        _headless([f"--window-size={sheet_w},{sheet_h}", f"--screenshot={folder / 'drawings.png'}", sheet.as_uri()],
                  folder / "drawings.png", timeout)
        _headless(["--no-pdf-header-footer", f"--print-to-pdf={folder / 'drawings.pdf'}", book.as_uri()],
                  folder / "drawings.pdf", timeout)
    finally:
        sheet.unlink(missing_ok=True)
        book.unlink(missing_ok=True)
    # where each view sits on the sheet, so the verifier can look at the rendered pixels of one view
    (folder / "sheet_layout.json").write_text(json.dumps({"sheet_px": [sheet_w, sheet_h], "views": dict(zip(files, boxes))}),
                                              encoding="utf-8")
    return {"views": len(files), "sheet_px": [sheet_w, sheet_h]}
