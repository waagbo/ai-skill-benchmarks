import asyncio
import json
import shutil

import pytest

from benchkit.answers import ProductOwner
from benchkit import config
from benchkit.config import BENCHMARKS, BenchError, Benchmark, Candidate


@pytest.fixture
def benchmark(tmp_path):
    folder = tmp_path / "csharp-task-board"
    shutil.copytree(BENCHMARKS / "csharp-task-board", folder, ignore=shutil.ignore_patterns("question-cache.json"))
    return Benchmark("csharp-task-board", folder, json.loads((folder / "benchmark.json").read_text()))


def owner(benchmark, *verdicts):
    queue = list(verdicts)
    calls = []

    async def fake(system, prompt, schema):
        calls.append(prompt)
        return queue.pop(0)

    return ProductOwner(benchmark, fake), calls


def item(ids, agreement="default", kind="product", question="Q"):
    return {"question": question, "kind": kind, "decision_ids": ids, "agreement": agreement}


FORM = [{"question": "Delete or archive?", "options": [{"label": "Delete (Recommended)", "description": ""}, {"label": "Archive", "description": ""}]}]


def test_answer_is_verbatim_from_the_bank(benchmark):
    po, _ = owner(benchmark, {"state": "question", "items": [item(["remove-card"], "other_option")]})
    q = asyncio.run(po.answer_tool(FORM)).questions[0]
    assert q["answer"] == po.decisions["remove-card"]["answer"]
    assert q["outcome"] == "alternative_chosen"


def test_order_of_decisions_does_not_change_the_text(benchmark):
    a, _ = owner(benchmark, {"state": "question", "items": [item(["roles", "remove-card"])]})
    first = asyncio.run(a.answer_message(["x"])).text
    a.cache.clear()
    b, _ = owner(benchmark, {"state": "question", "items": [item(["remove-card", "roles"])]})
    b.cache.clear()
    assert asyncio.run(b.answer_message(["x"])).text == first


def test_the_same_question_is_classified_once(benchmark):
    po, calls = owner(benchmark, {"state": "question", "items": [item(["remove-card"])]})
    first, second = asyncio.run(po.answer_tool(FORM)), asyncio.run(po.answer_tool(FORM))
    assert first == second and len(calls) == 1
    later, calls = owner(benchmark)  # a new run reads the stored classification
    assert asyncio.run(later.answer_tool(FORM)) == first and not calls


def test_unknown_question_gets_the_fallback_and_is_not_scored(benchmark):
    po, _ = owner(benchmark, {"state": "question", "items": [item(["made-up-id"], "none")]})
    q = asyncio.run(po.answer_tool(FORM)).questions[0]
    assert (q["answer"], q["outcome"], q["decision_ids"]) == (po.bank["fallback"], "delegated", [])


def test_approval_finished_and_pause(benchmark):
    po, _ = owner(benchmark, {"state": "question", "items": [item([], kind="approval")]}, {"state": "finished", "items": []}, {"state": "paused", "items": []}, {"state": "question", "items": []})
    approval = asyncio.run(po.answer_message(["Does the design look right?"]))
    assert (approval.text, approval.questions[0]["outcome"]) == (po.decisions["approval"]["answer"], "approval")
    assert asyncio.run(po.answer_message(["All done."])).state == "finished"
    assert asyncio.run(po.answer_message(["Phase 1 done."])).text == po.bank["pause"]
    assert asyncio.run(po.answer_message(["Hm?"])).state == "paused"  # a question without content must not end the run


def test_several_questions_are_answered_in_order(benchmark):
    po, _ = owner(benchmark, {"state": "question", "items": [item(["theme"]), item(["tests"], "no_default_given")]})
    reply = asyncio.run(po.answer_message(["1. Theme? 2. Tests?"]))
    assert reply.text == f"1. {po.decisions['theme']['answer']}\n2. {po.decisions['tests']['answer']}"
    assert [q["outcome"] for q in reply.questions] == ["default_accepted", "open_question"]


STEPS = [{"prompt": "/x:setup"}, {"prompt": "/x:plan {task}", "done": "the plan is saved"}, {"prompt": "/x:build", "fresh_session": True}]


def test_steps_are_grouped_by_session():
    (setup, plan), (build,) = Candidate({"id": "x", "steps": STEPS}, "m", None).sessions("Do it")
    assert (plan.prompt, plan.command, setup.next_command, plan.next_command, build.last) == ("/x:plan Do it", "/x:plan", "/x:plan", "/x:build", True)
    ((only,),) = Candidate({"id": "y", "prompt_prefix": "/y "}, "m", None).sessions("Do it")
    assert only.prompt == "/y Do it" and only.last


def test_a_pause_between_steps_does_not_ask_for_the_whole_application(benchmark):
    (_, plan), (build,) = Candidate({"id": "x", "steps": STEPS}, "m", None).sessions("Do it")
    po, calls = owner(benchmark, {"state": "paused", "items": []}, {"state": "paused", "items": []})
    assert "TASK.md" not in asyncio.run(po.answer_message(["Half done."], plan)).text and "the plan is saved" in calls[0]
    assert asyncio.run(po.answer_message(["Half done."], build)).text == po.bank["pause"]


def test_a_snapshot_must_be_taken_where_the_other_candidate_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CANDIDATES", tmp_path)
    save = lambda name, steps: (tmp_path / f"{name}.json").write_text(json.dumps({"id": name, "name": name, "source": None, "steps": steps}))
    save("short", STEPS)
    save("long", [*STEPS[:2], {**STEPS[2], "snapshot": "short"}, {"prompt": "/x:extra"}])
    assert Candidate.load("long", "m", None).sessions("Do it")[1][0].snapshot == "short"
    save("wrong", [STEPS[0], {**STEPS[1], "snapshot": "short"}, STEPS[2]])
    with pytest.raises(BenchError):
        Candidate.load("wrong", "m", None)
