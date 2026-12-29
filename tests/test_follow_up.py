import contextlib
import json
import subprocess
from argparse import Namespace

import pytest

from benchkit import accept, blind, cli, config, driver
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
        (folder / "benchmark.json").write_text(json.dumps({"id": ident, "version": "1.0.0", "workspace_files": files, "acceptance": {"requires": ["docker"]}, "analysis": {"profile": "dotnet"}, **extra}))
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


def test_the_upgrade_runs_the_old_version_first_and_the_earlier_features_are_checked_too(world, tmp_path, monkeypatch):
    from benchkit import accept as a
    acceptance = {"start": ["run"], "url": "http://localhost:1", "suite": "s.js", "start_timeout_seconds": 1}
    for ident, extra in (("first", {}), ("second", {"upgrade": "u.js"})):
        file = config.BENCHMARKS / ident / "benchmark.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), "acceptance": {**acceptance, **extra}}))
    seen = []

    @contextlib.contextmanager
    def application(_config, folder, _out):
        seen.append((folder / "version").read_text())
        yield

    def suite(script, arguments, _out):
        seen.append(f"{script.parent.name}/{script.name} {arguments[0]}")
        return {"passed": 1, "total": 1, "checks": [{"id": script.name, "passed": True}], "page_errors": []}

    monkeypatch.setattr(a, "_application", application)
    monkeypatch.setattr(a, "_run_suite", suite)
    monkeypatch.setattr(a, "aspire_cleanup", contextlib.nullcontext)
    for name in ("old", "new"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "version").write_text(name)
    result = a.accept(Benchmark.load("second"), tmp_path / "new", tmp_path / "out", tmp_path / "old")
    assert seen == ["old", "second/u.js before", "new", "second/u.js after", "new", "first/s.js http://localhost:1", "second/s.js http://localhost:1"]
    assert (result["passed"], result["total"]) == (3, 3)


def test_the_reviewers_get_the_changes_without_the_origin(world, tmp_path):
    for name, text in (("old", "class App; // by claude"), ("new", "class App { } // by claude")):
        (tmp_path / name / "Migrations").mkdir(parents=True)
        (tmp_path / name / "App.cs").write_text(text + "\n")
        (tmp_path / name / "Migrations" / "One.Designer.cs").write_text(name + "\n")
        (tmp_path / name / "CODING_STANDARDS.md").write_text(name)
    hidden = blind.hidden_words()
    blind.copy_submission(tmp_path / "new", tmp_path / "copy", hidden)
    diff = blind._changes(tmp_path / "old", tmp_path / "copy", hidden, frozenset())
    assert "+class App { } // by [removed]" in diff and "claude" not in diff and "CODING_STANDARDS" not in diff
    assert "(generated, not shown)" in diff and "-old" not in diff


def test_two_runs_cannot_disturb_each_other(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LOCK", tmp_path / "lock")
    with cli.alone():
        with pytest.raises(BenchError):
            with cli.alone():
                pass
    with cli.alone():
        pass


def test_nothing_is_tested_without_docker(world, monkeypatch, tmp_path):
    """An application that cannot start its database must not count as a broken application."""
    monkeypatch.setenv("DOCKER_HOST", f"unix://{tmp_path}/nobody")
    with pytest.raises(BenchError, match="Docker does not answer"):
        cli.cmd_evaluate(Namespace(benchmark="first", run=[], force=False))


def test_a_test_case_without_docker_leaves_the_containers_of_others_alone(monkeypatch):
    monkeypatch.setattr(accept, "_docker", lambda *a: pytest.fail(f"docker {a}"))
    with accept.aspire_cleanup(Benchmark.load("web-component-table")):
        pass
