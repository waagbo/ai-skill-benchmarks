from benchkit.metrics import categorise_tool, compute, time_breakdown

MODEL = {"reading_wpm": 60, "typing_wpm": 60, "decision_seconds": {"default_accepted": 5, "alternative_chosen": 10, "corrected": 20, "open_question": 20, "delegated": 5, "approval": 15, "pause": 5, "instruction": 5, "contradiction": 20}}


def question(outcome, answer="one two three", decisions=("d",)):
    return {"text": "?", "options": [], "decision_ids": list(decisions), "outcome": outcome, "answer": answer}


def tool(ident, start, end, category="build", name="Bash"):
    return [{"t": start, "type": "tool_start", "id": ident, "name": name, "category": category, "parent": None}, {"t": end, "type": "tool_end", "id": ident, "is_error": False}]


def events(*extra, end=100.0):
    return sorted([{"t": 0.0, "type": "prompt_sent", "words": 5}, *extra, {"t": end, "type": "run_end", "status": "completed"}], key=lambda e: e["t"])


def test_parts_add_up_to_agent_time():
    time = time_breakdown(events(*tool("a", 10, 30), *tool("b", 20, 40, "test")))
    assert time["by_activity"] == {"model": 70.0, "build": 15.0, "test": 15.0}
    assert time["agent_seconds"] == time["wall_seconds"] == 100.0


def test_waiting_for_the_human_is_not_agent_time():
    asked = [{"t": 20.0, "type": "interruption", "id": "i1", "channel": "form", "words_read": 60},
             {"t": 50.0, "type": "interruption_answered", "id": "i1", "kind": "question", "questions": [question("corrected")]}]
    time = time_breakdown(events(*asked))
    assert time["agent_seconds"] == 70.0
    assert time["waiting_seconds_harness"] == 30.0


def test_work_inside_a_subagent_is_attributed_to_the_activity():
    time = time_breakdown(events(*tool("agent", 10, 90, "delegation", "Agent"), *tool("nested", 20, 50, "edit", "Edit")))
    assert time["by_activity"] == {"model": 70.0, "edit": 30.0}
    assert (time["subagents"], time["subagent_seconds"]) == (1, 80.0)


def test_a_tool_that_never_ended_counts_until_the_end():
    time = time_breakdown(events({"t": 60.0, "type": "tool_start", "id": "x", "name": "Bash", "category": "run_app", "parent": None}))
    assert time["by_activity"] == {"model": 60.0, "run_app": 40.0}


def test_interaction_and_developer_time():
    log = events(
        {"t": 10.0, "type": "interruption", "id": "i1", "channel": "form", "words_read": 60},
        {"t": 11.0, "type": "interruption_answered", "id": "i1", "kind": "question", "questions": [question("default_accepted"), question("corrected"), question("delegated", decisions=())]},
        {"t": 20.0, "type": "interruption", "id": "i2", "channel": "message", "words_read": 30},
        {"t": 21.0, "type": "interruption_answered", "id": "i2", "kind": "approval", "questions": [question("approval")]},
        {"t": 90.0, "type": "final_message", "words_read": 30},
        {"t": 90.0, "type": "turn_end", "cost_usd": 1.25, "num_turns": 4, "model_usage": {"m": {"inputTokens": 1, "outputTokens": 2, "costUSD": 1.25}}},
        {"t": 5.0, "type": "model_seen", "model": "served", "subagent": False},
        {"t": 5.0, "type": "effort_seen", "level": "high", "subagent": False},
        {"t": 5.0, "type": "effort_seen", "level": "medium", "subagent": True},
    )
    m = compute(log, MODEL)
    i = m["interaction"]
    assert (i["interruptions"], i["questions"], i["unmatched_questions"]) == (2, 3, 1)
    assert i["question_accuracy"] == 0.5  # delegated questions and approvals do not count
    assert i["developer_breakdown"] == {"reading": 120.0, "deciding": 45, "typing": 3.0}
    assert m["cost"]["cost_usd"] == 1.25
    assert m["observed"] == {"models": {"served": 1}, "subagent_models": {}, "efforts": {"high": 1}, "subagent_efforts": {"medium": 1}}


def test_no_question_means_no_accuracy():
    assert compute(events(), MODEL)["interaction"]["question_accuracy"] is None


def test_shell_commands_are_categorised():
    expected = {"dotnet test --no-build": "test", "cd src && dotnet build": "build", "dotnet ef migrations add Init": "database", "dotnet add package X": "install",
                "dotnet run --project src/App": "run_app", "git commit -m 'fix tests'": "version_control", "ls -la": "explore", "mkdir x": "shell_other"}
    assert {c: categorise_tool("Bash", {"command": c}) for c in expected} == expected
    assert categorise_tool("Agent", {}) == "delegation"


def test_the_cost_of_several_sessions_adds_up():
    end = lambda t, usd: {"t": t, "type": "turn_end", "cost_usd": usd, "num_turns": 1, "model_usage": {"m": {"inputTokens": 1, "costUSD": usd}}}
    c = compute(events({"t": 0.0, "type": "session_start"}, end(10.0, 1.0), end(20.0, 1.5), {"t": 30.0, "type": "session_start"}, end(40.0, 2.0)), MODEL)["cost"]
    assert (c["cost_usd"], c["by_model"], c["tokens"]["inputTokens"], c["model_turns"]) == (3.5, {"m": 3.5}, 2, 3)


def test_the_next_command_is_an_interruption_but_not_a_question():
    i = compute(events({"t": 10.0, "type": "interruption", "id": "i1", "channel": "command", "words_read": 60},
                       {"t": 20.0, "type": "interruption_answered", "id": "i1", "kind": "instruction", "questions": [question("instruction", "/x:build", ())]}), MODEL)["interaction"]
    assert (i["interruptions"], i["questions"], i["question_accuracy"], i["interruptions_by_kind"]) == (1, 0, None, {"instruction": 1})
    assert i["developer_breakdown"] == {"reading": 60.0, "deciding": 5, "typing": 1.0}
