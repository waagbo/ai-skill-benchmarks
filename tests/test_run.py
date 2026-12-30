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


def test_a_model_of_another_service_goes_through_the_gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(driver.tempfile, "tempdir", str(tmp_path))
    model = next(r["model"] for r in driver.harness_config()["reviewers"] if r.get("service"))
    made = driver.Run(Benchmark.load("smoke"), Candidate.load("baseline", model, "high"), "one")

    async def converse():
        made.log.add("session_start")
        options = made._options()
        assert options.env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:") and options.max_budget_usd is None
        refused = await made._guard({"tool_name": "Bash", "tool_input": {"command": f"curl https://{driver.HOST}/v1/models"}}, None, None)
        assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"
        made.gateway.calls.append({"model": model, "tokens": {"inputTokens": 5}, "cost_usd": 3.0, "seconds": 1})
        made._within_budget()

    monkeypatch.setattr(made, "_converse", converse)
    monkeypatch.setattr("benchkit.mistral._call", lambda path, body=None: {"data": [{"id": model, "name": model}]})
    record = asyncio.run(made.execute())
    assert (record["status"], record["error"]) == ("limit_reached", "more than $2")
    assert read_json(made.out / "metrics.json")["cost"] == {"cost_usd": 3.0, "tokens": {"inputTokens": 5, "outputTokens": 0, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}, "by_model": {model: 3.0}, "model_turns": 0}
