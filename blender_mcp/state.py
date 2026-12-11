"""Recoverable state and file publication.

Third-party code: see THIRD_PARTY_NOTICES.md. Classification is for Blender worker processes that this supervisor
owns and may kill; paths are anchored at the runs folder.
"""
import hashlib
import json
import msvcrt
import os
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
LABEL = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
ACCESS_VIOLATION = 0xC0000005


def canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def safe(path, parent=None):
    """Refuse paths outside `parent` (default: the runs folder), with `..`, or through reparse points."""
    parent = RUNS if parent is None else parent
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or not path.is_relative_to(parent):
        raise ValueError("Path is outside the managed folder")
    for item in (path, *path.parents):
        try:
            flags = item.lstat().st_file_attributes
        except FileNotFoundError:
            continue
        if flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Reparse point in managed path")
        if item == parent:
            break
    return path


def read(path, parent=None):
    return json.loads(safe(path, parent).read_text(encoding="utf-8-sig"))


def atomic(path, data, parent=None):
    safe(path, parent)
    encoded = canonical(data) + b"\n"
    pending = safe(path.with_name(path.name + "." + uuid4().hex[:10] + ".writing"), parent)
    try:
        with pending.open("xb") as file:
            file.write(encoded)
            file.flush()
            os.fsync(file.fileno())
        if pending.read_bytes() != encoded:
            raise OSError("State verification failed")
        pending.replace(path)
    finally:
        if pending.exists():
            pending.unlink()


@contextmanager
def exclusive(path, parent=None):
    with safe(path, parent).open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError("Another supervisor holds the launch lock") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def digest(data) -> str:
    return hashlib.sha256(canonical(data)).hexdigest()


def snapshot(folder, names):
    records = {}
    for name in names:
        path = safe(folder / name, folder)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError("Missing or empty artifact: " + name)
        records[name] = {"bytes": path.stat().st_size, "sha256": sha(path)}
    return records


def refresh(state_path, state, status, stage, **extra):
    now = time.time()
    if state.get("stage") != stage or state.get("status") != status:
        state.setdefault("transitions", []).append({"status": status, "stage": stage, "utc_epoch": round(now, 3)})
    state.update(extra, status=status, stage=stage, updated_at=round(now, 3))
    atomic(state_path, state)


def classify(code, native, timed_out=False):
    """Map a finished worker to (status, reason). Only host-side trouble is retryable; a model error repeats."""
    if timed_out:
        return "retryable", "host_timeout"
    if (code & 0xFFFFFFFF) == ACCESS_VIOLATION:
        return "retryable", "host_crash"
    if not native:
        return "retryable" if code != 0 else "failed", "worker_missing_evidence"
    if native.get("stage") == "precondition":
        return "blocked", "host_precondition"
    return "failed", "model_or_api"


def shorten(value, limit=600):
    text = str(value).replace(str(ROOT), "<blender-mcp>")
    text = re.sub(r"(?i)[a-z]:\\Users\\[^\\\r\n]+", "<user-profile>", text)
    return " ".join(text.split())[:limit]
