import json
import subprocess

import pytest

from benchkit import config, driver
from benchkit.config import BenchError, Benchmark, Candidate, archive, finished_runs


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two small test cases, the second of which goes on from the first, and one candidate."""
    for name in ("BENCHMARKS", "CANDIDATES", "RESULTS"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    for ident, files, extra in (("first", ["TASK.md"], {}), ("second", ["FOLLOW-UP.md"], {"continues": "first"})):
        folder = config.BENCHMARKS / ident
        folder.mkdir()
        (folder / "benchmark.json").write_text(json.dumps({"id": ident, "version": "1.0.0", "workspace_files": files, **extra}))
        (folder / files[0]).write_text(f"- The {ident} rule.\n")
        (folder / "prompt.md").write_text(f"Do the {ident} task")
        (folder / "answers.json").write_text(json.dumps({"persona": ident, "decisions": [{"id": "colour", "about": "Colour", "answer": ident}, {"id": f"only-{ident}", "about": "x", "answer": "x"}]}))
        (folder / "instructions.json").write_text(json.dumps({"instructions": [{"id": "I01", "text": ident}]}))
    steps = [{"prompt": "/x:setup", "once": True}, {"prompt": "/x:build {task}"}, {"prompt": "/x:retro", "once": True}]
    (config.CANDIDATES / "x.json").write_text(json.dumps({"id": "x", "name": "x", "source": None, "steps": steps}))
    return Candidate.load("x", "m", "high")


def test_a_follow_up_inherits_and_replaces(world):
    second = Benchmark.load("second")
    assert {d["id"]: d["answer"] for d in second.answers()["decisions"]} == {"colour": "second", "only-first": "x", "only-second": "x"}
    assert [i["text"] for i in second.instructions()] == ["second"]
    assert [d.name for d in second.documents()] == ["FOLLOW-UP.md", "TASK.md"]
    before = second.fingerprint()
    (config.BENCHMARKS / "first" / "TASK.md").write_text("- Another rule.\n")
    assert Benchmark.load("second").fingerprint() != before


def test_a_follow_up_leaves_out_what_belongs_in_a_new_project(world):
    commands = lambda follow_up: [s.command for session in world.sessions("T", follow_up) for s in session]
    assert commands(False) == ["/x:setup", "/x:build", "/x:retro"]
    assert commands(True) == ["/x:build"]


def test_a_follow_up_goes_on_from_the_finished_run_with_its_history_and_hooks(world, tmp_path):
    first, second = Benchmark.load("first"), Benchmark.load("second")
    with pytest.raises(BenchError):
        finished_runs(second, world)
    built = driver.prepare_workspace(first, world)
    (built / "app.cs").write_text("class App;")
    hook = built / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (built / "bin").mkdir()
    (built / "bin" / "app.dll").write_text("x")
    result = config.RESULTS / "first" / "run-1"
    result.mkdir(parents=True)
    archive(built, result)
    (result / "run.json").write_text(json.dumps({"status": "completed", "benchmark": {"fingerprint": first.fingerprint()}, "candidate": {"key": world.key}}))
    assert finished_runs(second, world) == [result]
    workspace = driver.prepare_workspace(second, world, result)
    assert workspace != built and (workspace / "app.cs").exists() and (workspace / "FOLLOW-UP.md").exists() and not (workspace / "bin").exists()
    assert (workspace / ".git" / "hooks" / "pre-commit").stat().st_mode & 0o100
    log = subprocess.run(["git", "log", "--format=%s"], cwd=workspace, capture_output=True, text=True).stdout.split("\n")
    assert log[:2] == ["Follow-up task", "Task description"]
