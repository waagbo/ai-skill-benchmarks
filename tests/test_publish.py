"""Publishes invented runs into a repository in a temporary folder."""

import gzip
import io
import json
import subprocess
import tarfile

import pytest

from benchkit import config, publish, report
from benchkit.config import BenchError, Benchmark, write_json

CASE = "csharp-task-board"


def add_run(root, stamp, skill="baseline", code=b"var model = 1;\n", outcome="corrected"):
    folder, benchmark = root / CASE / f"{stamp}-{skill}-sonnet-high", Benchmark.load(CASE)
    write_json(folder / "run.json", {"run_id": folder.name, "started": "2026-01-02T03:04:05+00:00", "status": "completed", "error": None, "workspace": "/tmp/project-x/app",
                                     "benchmark": {"id": CASE, "version": "1", "fingerprint": benchmark.fingerprint()},
                                     "candidate": {"key": f"{skill}@sonnet/high", "skill": skill, "skill_name": skill.title(), "requested_model": "sonnet", "requested_effort": "high", "observed": {"models": {"claude-sonnet-9-9": 3}, "efforts": {}}}})
    write_json(folder / "metrics.json", {"time": {"agent_seconds": 1200}, "interaction": {"developer_seconds": 60, "interruptions": 1, "questions": 1, "question_accuracy": 0.5}, "cost": {"cost_usd": 3}})
    write_json(folder / "acceptance.json", {"passed": 17, "total": 18})
    write_json(folder / "static-analysis.json", {})
    write_json(folder / "instructions.json", [])
    write_json(folder / "judgement.json", {"basis": benchmark.review_basis(), "scores": {"security": {"score": 8.0, "scores": [7, 8, 9]}}})
    write_json(folder / "reviews" / "reviewer-1.json", {"requested_model": "opus"})
    (folder / "final-message.md").write_text("Done with claude-sonnet-9-9.")
    (folder / "screenshots").mkdir()
    (folder / "screenshots" / "board.png").write_bytes(b"\x89PNG\x00\xff")
    log = [{"type": "StreamEvent", "data": "ja"}, {"type": "RateLimitEvent"}, {"type": "UserMessage", "data": "Jane Doe\nme@people.org, a@example.test, \u00e5me@people.org", "picture": "Q" * 500 + "/opus/jane/" + "Q" * 500}, {"type": "AssistantMessage", "model": "claude-sonnet-9-9"}]
    (folder / "transcript.jsonl").write_text("\n".join(map(json.dumps, log)))
    events = [{"t": 1, "type": "tool_start", "command": "ls"}, {"t": 120, "type": "interruption_answered", "kind": "question", "questions": [{"text": "Delete for good?", "options": ["Yes", "No"], "outcome": outcome, "answer": "Archive it."}]}]
    (folder / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    with tarfile.open(folder / "submission.tar.gz", "w:gz") as tar:
        for name, data in (("app/src/Program.cs", code), ("app/bin/kept.txt", b"x"), ("app/.gitignore", b"bin/\n"), ("app/.git/config", b"[core]")):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return folder


@pytest.fixture
def case(tmp_path, monkeypatch):
    for module in (config, report, publish):
        monkeypatch.setattr(module, "RESULTS", tmp_path / "results")
    clone = tmp_path / "clone"
    git = lambda *args: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.test", *args], cwd=clone, check=True, capture_output=True, text=True).stdout.strip()
    clone.mkdir()
    git("init", "-q", "-b", "main")
    git("config", "user.name", "T")
    git("config", "user.email", "t@example.test")
    git("remote", "add", "origin", "https://github.com/someone/results.git")
    return tmp_path / "results", clone, git, lambda **k: publish.publish(clone, tmp_path / "names.json", k.pop("private", []), **k)


def test_every_run_gets_a_branch_without_model_names(case):
    root, clone, git, run = case
    add_run(root, "20260102-030405")
    add_run(root, "20260102-040506", skill="helper")
    branches = [f"{CASE}/baseline/20260102-030405", f"{CASE}/helper/20260102-040506"]
    assert run(footer="By: me") == branches
    files = git("ls-tree", "-r", "--name-only", branches[1]).splitlines()
    assert {"README.md", "app/src/Program.cs", "app/bin/kept.txt", "screenshots/board.png", "reviews/reviewer-1.json", "questions.md"} <= set(files)
    assert not [f for f in files if "submission" in f or ".git/" in f]
    everything = git("grep", "-I", "-h", "", branches[1])
    assert "sonnet" not in everything and "opus" not in everything and "/tmp/project-x" not in everything
    assert "Archive it." in everything and "the suggestion was corrected" in everything and "17 of 18" in everything
    assert git("log", "-1", "--format=%B", branches[1]).endswith("By: me")
    index = (clone / "README.md").read_text()
    assert f"https://github.com/someone/results/tree/{branches[0]}" in index and index.count("17 of 18") == 2
    assert git("status", "--short") == "?? README.md", "the working tree and its index stay as they were"


def test_logs_are_there_without_personal_details(case):
    root, clone, _, run = case
    add_run(root, "20260102-030405")
    run(private=["jane"])
    packed = subprocess.run(["git", "show", f"{CASE}/baseline/20260102-030405:transcript.jsonl.gz"], cwd=clone, check=True, capture_output=True).stdout
    user, agent = map(json.loads, gzip.decompress(packed).splitlines())
    assert user["data"] == "[private] Doe\n[private], a@example.test, \u00e5[private]"
    assert "/opus/jane/" in user["picture"], "pictures stay whole"
    assert agent["model"].startswith("@@model-")


def test_a_key_in_a_log_stops_the_run(case):
    root, _, git, run = case
    folder = add_run(root, "20260102-030405")
    (folder / "transcript.jsonl").write_text(json.dumps({"type": "UserMessage", "data": "TOKEN=gh" + "p_" + "a1B2" * 9}))
    with pytest.raises(BenchError, match="looks like a key"):
        run()
    assert git("branch", "--list") == ""


def test_a_second_time_only_changes_are_committed(case):
    root, _, git, run = case
    first, branch = add_run(root, "20260102-030405"), f"{CASE}/baseline/20260102-030405"
    run()
    assert run() == []
    write_json(first / "acceptance.json", {"passed": 18, "total": 18})
    assert run() == [branch] and git("rev-list", "--count", branch) == "2"


def test_private_words_stop_the_run(case):
    root, _, git, run = case
    add_run(root, "20260102-030405", code=b"// made for Jane Doe")
    with pytest.raises(BenchError, match="app/src/Program.cs contains 'Jane'"):
        run(private=["jane"])
    assert git("branch", "--list") == ""


def test_the_index_tells_models_apart_without_naming_them(case):
    root, clone, git, run = case
    add_run(root, "20260102-030405")
    run()
    assert "| Model |" not in (clone / "README.md").read_text(), "one model needs no column"

    other = add_run(root, "20260102-040506", skill="helper")
    data = json.loads((other / "run.json").read_text())
    data["candidate"]["requested_model"] = "opus"
    write_json(other / "run.json", data)
    run()
    index = (clone / "README.md").read_text()
    table = [[cell.strip() for cell in line.split("|")] for line in index.splitlines() if line.startswith("|")]
    models = [row[table[0].index("Model")] for row in table[2:]]
    assert len({len(row) for row in table}) == 1 and len(set(models)) == 2 and all(m.startswith("model-") for m in models)
    assert "opus" not in index and "sonnet" not in index
    assert f'"requested_model": "@@{models[1]}@@"' in git("show", "csharp-task-board/helper/20260102-040506:run.json"), "the number is the one in the files"
