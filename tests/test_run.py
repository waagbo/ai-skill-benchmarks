"""A whole run, from the empty project to the record, with a stand-in for the agent."""

import asyncio

import pytest

from benchkit import accept, driver
from benchkit.config import Benchmark, Candidate, read_json


@pytest.fixture(params=["csharp-task-board", "web-component-table"])
def run(request, tmp_path, monkeypatch):
    removed = []
    monkeypatch.setattr(driver, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(driver.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(accept.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(accept, "_docker", lambda *a: removed.append(a) or [])
    made = driver.Run(Benchmark.load(request.param), Candidate.load("baseline", "sonnet", "low"), "one")
    made.docker = removed
    return made


def test_a_finished_run_is_recorded(run, monkeypatch):
    async def converse():
        run.log.add("prompt_sent")
        (run.workspace / "app.txt").write_text("done")

    monkeypatch.setattr(run, "_converse", converse)
    record = asyncio.run(run.execute())
    assert (record["status"], record["error"]) == ("completed", None)
    assert read_json(run.out / "run.json") == record and (run.out / "submission.tar.gz").exists() and (run.out / "workspace.tar.gz").exists()
    assert bool(run.docker) == ("docker" in run.benchmark.manifest["acceptance"].get("requires", []))


def test_a_run_that_fails_before_the_agent_starts_says_why(run, monkeypatch):
    def client(_options):
        raise ConnectionError("no service")

    monkeypatch.setattr(driver, "ClaudeSDKClient", client)
    record = asyncio.run(run.execute())
    assert (record["status"], record["error"]) == ("error", "ConnectionError: no service")
    assert read_json(run.out / "metrics.json")["time"]["agent_seconds"] == 0
