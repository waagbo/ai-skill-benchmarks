import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchkit.answers import Reply
from benchkit.config import Step
from benchkit.driver import EventLog, Run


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

    async def answer_message(_messages, _step):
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
