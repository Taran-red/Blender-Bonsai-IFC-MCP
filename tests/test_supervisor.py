"""Supervisor state machine with fake Blender workers (no Blender needed)."""
import json
from pathlib import Path

import pytest

from blender_mcp import state, supervisor
from test_schema import minimal

PASS_HOST = {"status": "PASS", "blender": "test", "bonsai_version": "0", "ifcopenshell": "0"}


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(supervisor.time, "sleep", lambda s: None)
    return tmp_path / "runs"


class FakeBlender:
    """Replaces supervisor.bounded. `worker`/`verify` are callables (folder) -> (code, timed_out)."""

    def __init__(self, worker=None, verify=None):
        self.calls = []
        self.worker = worker or self.good_worker
        self.verify = verify or self.good_verify

    @staticmethod
    def good_worker(folder):
        job = json.loads((folder / "job.json").read_text())
        (folder / job["outputs"]["model"]).write_text("ISO-10303-21;")
        (folder / "native.json").write_text(json.dumps({"status": "PASS", "stage": "complete", "aliases": {}}))
        return 0, False

    @staticmethod
    def good_verify(folder):
        (folder / "preview.png").write_bytes(b"png")
        (folder / "evidence.json").write_text(json.dumps({"status": "PASS", "failed": [], "checks": {"schema_valid": {"ok": True}}}))
        return 0, False

    def __call__(self, cmd, log, timeout, progress):
        folder = Path(cmd[-1])
        log.write_text("")
        kind = "worker" if log.name == "worker.log" else "verify"
        self.calls.append(kind)
        progress(stage=kind)
        return (self.worker if kind == "worker" else self.verify)(folder)


def run(job, fake, monkeypatch, host=PASS_HOST):
    monkeypatch.setattr(supervisor, "bounded", fake)
    return supervisor.run_job(job, probe=lambda: dict(host))


def test_verified_then_cache_hit(runs, monkeypatch):
    fake = FakeBlender()
    out = run(minimal(), fake, monkeypatch)
    assert out["status"] == "verified" and fake.calls == ["worker", "verify"]
    verified = runs / "t-wall-r1" / "verified"
    assert {"job.json", "native.json", "evidence.json", "t.ifc", "preview.png"} <= {p.name for p in verified.iterdir()}
    st = json.loads((runs / "t-wall-r1" / "job_state.json").read_text())
    assert [t["status"] for t in st["transitions"]][-3:] == ["running", "checkpointed", "verified"]
    again = run(minimal(), fake, monkeypatch)
    assert again["status"] == "verified" and again.get("cache_hit") and fake.calls == ["worker", "verify"]


def test_reused_job_id_with_different_content_is_rejected(runs, monkeypatch):
    run(minimal(), FakeBlender(), monkeypatch)
    job = minimal()
    job["parameters"]["h"] = 2800
    out = run(job, FakeBlender(), monkeypatch)
    assert out["status"] == "rejected" and "new job_id" in out["problems"][0]


def test_verification_failure_is_final_for_the_same_job(runs, monkeypatch):
    def bad_verify(folder):
        (folder / "evidence.json").write_text(json.dumps({"status": "FAIL", "failed": ["clash"],
                                                          "checks": {"clash": {"ok": False, "rows": []}}}))
        return 0, False
    fake = FakeBlender(verify=bad_verify)
    out = run(minimal(), fake, monkeypatch)
    assert out["status"] == "failed" and out["reason"] == "verification" and "clash" in out["checks_failed"]
    again = run(minimal(), fake, monkeypatch)
    assert again["status"] == "failed" and "new job_id" in again["hint"] and fake.calls == ["worker", "verify"]
    assert not (runs / "t-wall-r1" / "verified").exists()


def test_engine_change_allows_rerun_of_failed_job(runs, monkeypatch):
    def bad_verify(folder):
        (folder / "evidence.json").write_text(json.dumps({"status": "FAIL", "failed": ["x"], "checks": {}}))
        return 0, False
    run(minimal(), FakeBlender(verify=bad_verify), monkeypatch)
    path = runs / "t-wall-r1" / "job_state.json"
    st = json.loads(path.read_text())
    st["engine"] = {"blender/verifier.py": "old"}
    path.write_text(json.dumps(st))
    out = run(minimal(), FakeBlender(), monkeypatch)
    assert out["status"] == "verified" and out["attempt"] == 2


def test_worker_model_error_is_not_retried(runs, monkeypatch):
    def broken(folder):
        (folder / "native.json").write_text(json.dumps({"status": "FAIL", "stage": "features[2] api", "error": "TypeError: bad arg"}))
        return 1, False
    fake = FakeBlender(worker=broken)
    out = run(minimal(), fake, monkeypatch)
    assert out["status"] == "failed" and out["reason"] == "model_or_api"
    assert out["worker_error"]["stage"] == "features[2] api" and fake.calls == ["worker"]


def test_timeouts_trip_the_circuit_breaker(runs, monkeypatch):
    fake = FakeBlender(worker=lambda folder: (1, True))
    out = run(minimal(), fake, monkeypatch)
    assert out["status"] == "blocked" and out["stage"] == "budget_or_circuit_breaker"
    assert fake.calls == ["worker", "worker"]


def test_crash_then_success_retries_once(runs, monkeypatch):
    seq = iter([(0xC0000005, False)])
    fake = FakeBlender(worker=lambda folder: next(seq, None) or FakeBlender.good_worker(folder))
    out = run(minimal(), fake, monkeypatch)
    assert out["status"] == "verified" and out["attempt"] == 2 and fake.calls == ["worker", "worker", "verify"]


@pytest.mark.parametrize("step", ["worker.log", "verify.log"])
def test_a_pc_without_free_memory_is_said_and_the_job_can_run_again(runs, monkeypatch, step):
    """Windows refuses to start a program then: no fault of the job, nor of Blender."""
    def refuse(cmd, log, stream):
        tries.append(log.name)
        raise OSError(22, "The paging file is too small for this operation to complete")
    tries, real, fake = [], supervisor.bounded, FakeBlender()
    monkeypatch.setattr(supervisor.warm, "launch", refuse)
    monkeypatch.setattr(supervisor, "bounded", lambda cmd, log, *rest: (real if log.name == step else fake)(cmd, log, *rest))
    for _ in range(4):  # however often
        out = supervisor.run_job(minimal(), probe=lambda: dict(PASS_HOST))
        assert out["status"] == "blocked" and out["reason"] == "not_started"
        assert "paging file is too small" in out["failure"] and "memory" in out["failure"] and "run the same job again" in out["failure"]
    assert len(tries) == 4 * 3  # it waits a little and tries again before giving up
    assert run(minimal(), FakeBlender(), monkeypatch)["status"] == "verified"


def test_blocked_host_runs_nothing(runs, monkeypatch):
    fake = FakeBlender()
    out = run(minimal(), fake, monkeypatch, host={"status": "BLOCKED", "error": "no Blender"})
    assert out["status"] == "blocked" and fake.calls == []


def test_tampered_verified_output_is_rejected(runs, monkeypatch):
    run(minimal(), FakeBlender(), monkeypatch)
    (runs / "t-wall-r1" / "verified" / "t.ifc").write_text("changed")
    out = run(minimal(), FakeBlender(), monkeypatch)
    assert out["status"] == "rejected" and "changed on disk" in out["problems"][0]


def edit_job(base_path, sha=None):
    job = minimal()
    job.update(job_id="t-edit-r1", document_type="ifc_edit")
    dep = {"kind": "ifc", "path": str(base_path)}
    if sha:
        dep["sha256"] = sha
    job["dependencies"] = {"base": dep}
    job["features"] = [{"op": "open_model", "dependency": "base"}]
    job["validation"] = {}
    return job


def test_dependency_is_pinned_and_copied_not_touched(runs, tmp_path, monkeypatch):
    base = tmp_path / "user.ifc"
    base.write_text("ORIGINAL")
    out = run(edit_job(base), FakeBlender(), monkeypatch)
    assert out["status"] == "verified" and base.read_text() == "ORIGINAL"
    staged = json.loads((runs / "t-edit-r1" / "verified" / "job.json").read_text())
    assert staged["dependencies"]["base"]["sha256"] == state.sha(base)


def test_dependency_hash_mismatch_and_missing_file(runs, tmp_path, monkeypatch):
    base = tmp_path / "user.ifc"
    base.write_text("ORIGINAL")
    out = run(edit_job(base, sha="0" * 64), FakeBlender(), monkeypatch)
    assert out["status"] == "rejected" and "sha256 does not match" in out["problems"][0]
    out = run(edit_job(tmp_path / "missing.ifc"), FakeBlender(), monkeypatch)
    assert out["status"] == "rejected" and "file not found" in out["problems"][0]


def test_job_dependency_needs_a_verified_job(runs, monkeypatch):
    job = edit_job("C:/unused.ifc")
    job["dependencies"]["base"] = {"kind": "ifc", "job": "never-ran"}
    out = run(job, FakeBlender(), monkeypatch)
    assert out["status"] == "rejected" and "no verified result" in out["problems"][0]


def test_paths_outside_runs_are_refused(runs):
    runs.mkdir()
    with pytest.raises(ValueError):
        state.safe(runs.parent / "elsewhere.json")
    with pytest.raises(ValueError):
        state.safe(runs / ".." / "x")


def test_loops_are_expanded_before_hashing(runs, monkeypatch):
    def walls(features):
        job = minimal()
        job["job_id"] = "t-loop-r1"
        job["features"] = job["features"][:1] + features
        job["validation"] = {"expect_counts": {"IfcWall": 3}}
        return job

    wall = {"op": "wall", "name": "W{i}", "container": "$g", "start_mm": [{"expr": "i*6000"}, 0],
            "end_mm": [{"expr": "i*6000 + 5000"}, 0], "height_mm": {"param": "h"}, "thickness_mm": 200, "as": "w_{i}"}
    fake = FakeBlender()
    out = run(walls([{"op": "repeat", "for": {"i": [0, 3]}, "features": [wall]}]), fake, monkeypatch)
    assert out["status"] == "verified"
    built = json.loads((runs / "t-loop-r1" / "verified" / "job.json").read_text())
    assert [f["op"] for f in built["features"]] == ["new_project", "wall", "wall", "wall"]  # the worker sees no loop
    assert built["features"][3]["start_mm"] == [12000, 0] and built["features"][3]["as"] == "w_2"
    by_hand = walls([{**wall, "name": f"W{i}", "start_mm": [i * 6000, 0], "end_mm": [i * 6000 + 5000, 0], "as": f"w_{i}"}
                     for i in range(3)])
    again = run(by_hand, fake, monkeypatch)  # the same features written out: the same hash, so a cache hit
    assert again["status"] == "verified" and again.get("cache_hit") and fake.calls == ["worker", "verify"]


def test_a_loop_error_rejects_before_anything_runs(runs, monkeypatch):
    job = minimal()
    job["features"].append({"op": "repeat", "for": {"i": [0, 2]}, "features": [
        {"op": "pset", "element": "$w", "name": "P", "properties": {"n": {"expr": "i / 0"}}}]})
    fake = FakeBlender()
    out = run(job, fake, monkeypatch)
    assert out["status"] == "rejected" and "division by zero" in out["problems"][0] and fake.calls == []
