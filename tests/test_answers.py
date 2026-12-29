import asyncio
import json
import shutil

import pytest

from benchkit.answers import CHECK_SYSTEM, STOP, ProductOwner, Reply
from benchkit import config
from benchkit.config import BENCHMARKS, BenchError, Benchmark, Candidate


@pytest.fixture
def benchmark(tmp_path):
    folder = tmp_path / "csharp-task-board"
    shutil.copytree(BENCHMARKS / "csharp-task-board", folder, ignore=shutil.ignore_patterns("question-cache.json"))
    return Benchmark("csharp-task-board", folder, json.loads((folder / "benchmark.json").read_text()))


def owner(benchmark, *verdicts, contradictions=()):
    queue = list(verdicts)
    calls = []

    async def fake(system, prompt, schema):
        if system == CHECK_SYSTEM:
            return {"contradictions": list(contradictions)}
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
    po.step = plan
    assert "TASK.md" not in asyncio.run(po.answer_message(["Half done."])).text and "the plan is saved" in calls[0]
    po.step = build
    assert asyncio.run(po.answer_message(["Half done."])).text == po.bank["pause"]


def test_a_snapshot_must_be_taken_where_the_other_candidate_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CANDIDATES", tmp_path)
    save = lambda name, steps: (tmp_path / f"{name}.json").write_text(json.dumps({"id": name, "name": name, "source": None, "steps": steps}))
    save("short", STEPS)
    save("long", [*STEPS[:2], {**STEPS[2], "snapshot": "short"}, {"prompt": "/x:extra"}])
    assert Candidate.load("long", "m", None).sessions("Do it")[1][0].snapshot == "short"
    save("wrong", [STEPS[0], {**STEPS[1], "snapshot": "short"}, STEPS[2]])
    with pytest.raises(BenchError):
        Candidate.load("wrong", "m", None)


def contradiction(quote, statement, question=""):
    return {"quote": quote, "statement": statement, "why": "It does.", "question": question}


def statement(po, words):
    return next(i for i, (_, text) in po.statements.items() if words in text)


def test_an_approval_becomes_an_approval_with_a_correction_in_the_words_of_the_task(benchmark):
    po, _ = owner(benchmark, contradictions=[])
    database = statement(po, "PostgreSQL")
    po, _ = owner(benchmark, contradictions=[contradiction("We use SQLite for now.", database)])
    approval = Reply("question", "Looks good.", [{"text": "Q", "options": [], "decision_ids": ["approval"], "outcome": "approval", "answer": "Looks good."}])
    reply = asyncio.run(po.correct(approval, "The plan: we use **SQLite** for now. OK?"))
    assert "Looks good." not in reply.text and po.statements[database][1] in reply.text
    assert [q["outcome"] for q in reply.questions] == ["approval", "contradiction"]
    assert asyncio.run(po.correct(Reply("finished", ""), "We use SQLite for now.", finished_step=True)).state == "question"


def test_a_correction_needs_a_real_quote_a_known_statement_and_comes_twice_at_most(benchmark):
    po, _ = owner(benchmark)
    database = statement(po, "PostgreSQL")
    text = "We use SQLite."
    for found in (contradiction("We use MySQL.", database), contradiction("We use SQLite.", "T999"), contradiction("", database)):
        po, _ = owner(benchmark, contradictions=[found])
        assert asyncio.run(po.corrections(text)) == []
    po, _ = owner(benchmark, contradictions=[contradiction("We use SQLite.", database)])
    assert [len(asyncio.run(po.corrections(f"{text} Version {n}."))) for n in range(3)] == [1, 1, 0]


def test_a_decision_that_was_just_answered_is_not_corrected_as_well(benchmark):
    po, _ = owner(benchmark, {"state": "question", "items": [item(["remove-card"], "other_option")]}, contradictions=[contradiction("Delete (Recommended)", "remove-card")])
    reply = asyncio.run(po.answer_tool(FORM))
    assert reply.fields == [po.decisions["remove-card"]["answer"]] and len(reply.questions) == 1


def test_a_form_field_carries_its_correction(benchmark):
    po, _ = owner(benchmark)
    database = statement(po, "PostgreSQL")
    po, _ = owner(benchmark, {"state": "question", "items": [item([], "none")]}, contradictions=[contradiction("Delete (Recommended)", database)])
    reply = asyncio.run(po.answer_tool(FORM))
    assert len(reply.fields) == 1 and po.statements[database][1] in reply.fields[0] and po.bank["fallback"] in reply.fields[0]
    assert reply.questions[-1]["outcome"] == "contradiction"


def test_a_correction_takes_the_place_of_no_preference(benchmark):
    po, _ = owner(benchmark)
    database = statement(po, "PostgreSQL")
    asked = {"state": "question", "items": [item(["roles"], question="Who may invite?"), item([], "none", question="Is SQLite fine?")]}
    text = "1. Who may invite? 2. Is SQLite fine? I recommend SQLite."
    po, _ = owner(benchmark, asked, contradictions=[contradiction("I recommend SQLite.", database, "Q2")])
    reply = asyncio.run(po.correct(asyncio.run(po.answer_message([text])), text))
    first, second = reply.text.split("\n")
    assert first == "1. " + po.decisions["roles"]["answer"] and second.startswith("2. You suggest") and po.bank["fallback"] not in reply.text
    assert [q["outcome"] for q in reply.questions] == ["default_accepted", "contradiction"]
    po, _ = owner(benchmark, {"state": "question", "items": [item([], "none")]}, contradictions=[contradiction("Delete (Recommended)", database, "Q1")])
    assert po.bank["fallback"] not in asyncio.run(po.answer_tool(FORM)).fields[0]


def test_the_matcher_knows_that_the_agent_sets_up_its_tools(benchmark):
    po, calls = owner(benchmark, {"state": "question", "items": [item([])]}, {"state": "question", "items": [item(["remove-card"])]})
    po.step, plan = Candidate.load("matt-pocock-retro", "m", None).sessions("T")[0][:2]
    assert asyncio.run(po.answer_message(["Where do issues live?"])).text == po.bank["fallback"] and "sets up the tools" in calls[0]
    po.step = plan
    assert asyncio.run(po.answer_message(["Delete or archive?"])).text == po.decisions["remove-card"]["answer"] and not any("sets up the tools" in c for c in calls[1:])


def test_the_setup_ends_with_the_task():
    steps = [s for session in Candidate.load("matt-pocock-retro", "m", None).sessions("T") for s in session]
    assert [s.setup for s in steps] == [True] + [False] * 6
    assert [s.planning for s in steps] == [True] * 4 + [False] * 3  # the build is the fifth. The code that is there during the retrospective is no sign of an early start


@pytest.mark.parametrize("asked", [item([], kind="approval"), item(["remove-card"])])
def test_an_answer_in_a_planning_step_is_not_the_order_to_build(benchmark, asked):
    po, _ = owner(benchmark, *[{"state": "question", "items": [asked]}] * 4)
    spec, build = (Candidate.load("matt-pocock", "m", None).sessions("T")[i][j] for i, j in ((0, 1), (1, 0)))
    po.step = spec
    fields = asyncio.run(po.answer_tool([*FORM, {**FORM[0], "question": "And lists?"}])).fields
    assert [STOP in f for f in fields] == [False, True]  # once is enough for a form
    po.step = build
    assert STOP not in asyncio.run(po.answer_tool([{**FORM[0], "question": "Another?"}])).fields[0]


def test_a_repeated_step_is_judged_on_its_own(benchmark):
    po, calls = owner(benchmark, {"state": "paused", "items": []}, {"remains": True})
    *_, (build,) = Candidate.load("nib-agentic", "m", None).sessions("T")
    assert build.last and not build.planning
    po.step = build
    assert "TASK.md" not in asyncio.run(po.answer_message(["Slice 1 is built."])).text and build.done in calls[0]
    assert asyncio.run(po.remains(["Slice 1 is built.", "Slice 2 is next."])) and build.repeat in calls[1] and "Slice 2 is next." in calls[1]
