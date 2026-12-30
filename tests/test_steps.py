import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

from benchkit.answers import Reply
from benchkit.config import Candidate, Step
from benchkit.driver import EventLog, LimitReached, Run


def question(*ids):
    return Reply("question", "answer", [{"text": "Q", "options": [], "decision_ids": list(ids), "outcome": "open_question", "answer": "answer"}])


@pytest.mark.parametrize("asked, last, report, checked", [
    (question("git"), True, False, False),  # "Shall I commit this?" after the work is done
    (question("git"), False, True, False),
    (question("git"), False, False, True),  # in the middle of a workflow, where the message can hold a plan
    (question("roles"), True, False, True),
    (question("git", "roles"), True, False, True),
])
def test_finished_work_is_not_corrected(tmp_path, asked, last, report, checked):
    """The human corrects suggestions, not results."""
    replies, corrected = [asked, Reply("finished")], []

    async def answer_message(_messages):
        return replies.pop(0)

    async def correct(reply, text, finished_step=False):
        corrected.append(finished_step)
        return reply

    async def receive(_client):
        return ["Everything is done."], SimpleNamespace(is_error=False)

    async def query(_prompt):
        pass

    run = object.__new__(Run)
    run.owner = SimpleNamespace(answer_message=answer_message, correct=correct, instruct=lambda text: Reply("instruction", text, []))
    run.log, run.out, run.limits = EventLog(tmp_path / "events.jsonl"), tmp_path, {"consecutive_pauses": 3, "interruptions": 40}
    run.next_command, run.background, run.reported, run.interruptions, run.documents_read, run.workspace = None, {}, [], 0, set(), Path(tmp_path)
    run._receive, run._unlanded = receive, lambda: False
    asyncio.run(run._take_step(SimpleNamespace(query=query), Step("Do it", "/x", "done", None if last else "/y", report=report)))
    assert (False in corrected) == checked  # True stands for the check at the end of a step


@pytest.mark.parametrize("asks, ends", [(True, True), (False, False)])
def test_a_question_in_a_form_ends_a_series_of_pauses(tmp_path, asks, ends):
    """An agent that asks in a form and then stops each time is slow, but it is not stuck."""
    turns = []

    async def answer_message(_messages):
        return Reply("finished") if len(turns) == 5 else Reply("paused", "Please go on.", [{"decision_ids": [], "outcome": "pause"}])

    async def answer_tool(_questions):
        return Reply("question", "", [{"decision_ids": [], "outcome": "delegated"}], ["No preference."])

    async def correct(reply, _text, finished_step=False):
        return reply

    async def query(_prompt):
        turns.append(1)

    async def receive(_client):
        if asks:
            await run._gate("AskUserQuestion", {"questions": [{"question": "Which one?"}]}, None)
        return ["I stop here."], SimpleNamespace(is_error=False)

    run = object.__new__(Run)
    run.owner = SimpleNamespace(answer_message=answer_message, answer_tool=answer_tool, correct=correct)
    run.log, run.out, run.limits = EventLog(tmp_path / "events.jsonl"), tmp_path, {"consecutive_pauses": 3, "interruptions": 40}
    run.next_command, run.background, run.reported, run.interruptions, run.documents_read, run.workspace = None, {}, [], 0, set(), Path(tmp_path)
    run._receive, run._unlanded = receive, lambda: False
    step = run._take_step(SimpleNamespace(query=query), Step("Do it", "/x", "done", None))
    if ends:
        asyncio.run(step)
    else:
        with pytest.raises(LimitReached, match="paused 4 times"):
            asyncio.run(step)


def test_work_during_a_planning_step_is_noticed(tmp_path):
    git = lambda *a: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.test", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init")
    (tmp_path / "Old.cs").write_text("class Old;")
    git("add", "-A")
    git("commit", "-m", "start")
    run = object.__new__(Run)
    run.workspace, run.first_commit = tmp_path, git("rev-parse", "HEAD")
    (tmp_path / "spec.md").write_text("The plan")
    assert run._changed_source() == []
    (tmp_path / "Old.cs").write_text("class Changed;")
    (tmp_path / "New.razor").write_text("<p />")
    git("add", "New.razor")
    git("commit", "-m", "work")
    (tmp_path / "Newer.cs").write_text("class Newer;")
    assert sorted(run._changed_source()) == ["New.razor", "Newer.cs", "Old.cs"]


def test_a_skill_that_builds_in_every_step_never_hears_that_it_should_not_build_yet():
    sessions = Candidate.load("nib-minimal-steps", "x", None).sessions("TASK")
    assert [len(s) for s in sessions] == [1] * 5, "every step has a session of its own"
    assert not any(step.planning for s in sessions for step in s)
    assert [step.last for s in sessions for step in s] == [False] * 4 + [True]


@pytest.mark.parametrize("remains, commits, commands", [
    ([True, True, False], [1, 2, 2, 3, 3, 4], 3),
    ([True, True], [1, 2, 2, 2], 2),  # the second round added nothing
])
def test_a_command_is_repeated_until_nothing_remains(tmp_path, monkeypatch, remains, commits, commands):
    sent, sessions = [], []

    class Client:
        def __init__(self, _options):
            sessions.append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def query(self, prompt):
            sent.append(prompt)

    async def answer_message(_messages):
        return Reply("finished")

    async def still_open(_messages):
        return remains.pop(0)

    async def receive(_client):
        return [f"Slice {len(sent)} is built."], SimpleNamespace(is_error=False)

    monkeypatch.setattr("benchkit.driver.ClaudeSDKClient", Client)
    (tmp_path / "prompt.md").write_text("The task")
    run = object.__new__(Run)
    run.owner = SimpleNamespace(answer_message=answer_message, remains=still_open, instruct=lambda text: Reply("instruction", text, [{"outcome": "instruction"}]))
    run.log, run.out, run.limits = EventLog(tmp_path / "events.jsonl"), tmp_path, {"consecutive_pauses": 3, "interruptions": 40}
    run.next_command, run.background, run.reported, run.interruptions, run.start = None, {}, [], 0, None
    run.benchmark, run.candidate = SimpleNamespace(dir=tmp_path), SimpleNamespace(sessions=lambda task, follow_up: [[Step("/x:next", "/x:next", "done", None, repeat="work remains")]])
    run._options, run._receive, run._unlanded, run._commits = lambda: None, receive, lambda: False, lambda: commits.pop(0)
    asyncio.run(run._converse())
    assert sent == ["/x:next"] * commands and len(sessions) == commands and run.interruptions == commands - 1
    assert (tmp_path / "final-message.md").read_text().count("is built") == commands  # the reviewers see every report


@pytest.mark.parametrize("messages, finished, waited", [
    ([("toolu_1", 0), (None, 0.2)], True, False),  # the agent goes on by itself, and what follows is work
    ([("toolu_1", 0.06)] * 4, True, True),  # a subagent works for longer than the limit
    ([("toolu_1", 0.2)], False, True),  # nothing happens
])
def test_the_human_waits_as_long_as_somebody_works(tmp_path, monkeypatch, messages, finished, waited):
    async def stream():
        for parent, silence in messages:
            yield AssistantMessage(content=[TextBlock(text="At work")], model="m", parent_tool_use_id=parent)
            await asyncio.sleep(silence)
        yield AssistantMessage(content=[TextBlock(text="All tests pass.")], model="m")
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="s")

    monkeypatch.setattr("benchkit.driver.BACKGROUND_WAIT_SECONDS", {"local_bash": 0.12})
    run = object.__new__(Run)
    run.background, run.log, run.transcript = {"1": "local_bash"}, EventLog(tmp_path / "events.jsonl"), (tmp_path / "transcript.jsonl").open("w")
    received = asyncio.run(run._until_background_task(SimpleNamespace(receive_response=stream)))
    assert bool(received) == finished
    start, end = (next(e["t"] for e in run.log.events if e["type"] == kind) for kind in ("tool_start", "tool_end"))
    assert (end - start > 0.1) == waited and sum(e["type"] == "tool_end" for e in run.log.events) == 1
