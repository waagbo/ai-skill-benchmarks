"""Turns the event log of a run into metrics. Pure functions: no clock, no network, no model."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Iterable

SHELL_CATEGORIES: list[tuple[str, str]] = [
    # First match wins, so the most expensive and specific activities come first.
    ("test", r"\bdotnet\s+(watch\s+)?test\b|\bvstest\b|\bplaywright\s+test\b|\bnpm\s+(run\s+)?test\b|\bpytest\b"),
    ("database", r"\bdotnet[\s-]ef\b|\bpsql\b|\bpg_\w+"),
    ("install", r"\bdotnet\s+(restore|add|tool|workload|new\s+install)\b|\b(npm|pnpm|yarn)\s+(i|ci|install|add)\b|\bapt(-get)?\b|\bpip3?\s+install\b|\buv\s+(sync|add|pip)\b|\bdocker\s+pull\b"),
    ("build", r"\bdotnet\s+(build|publish|msbuild|format|clean)\b|\bnpm\s+run\s+build\b|\bmake\b"),
    ("run_app", r"\bdotnet\s+(run|watch)\b|\baspire\b|\bdocker\b|\bcurl\b|\bplaywright\b|\bnode\b"),
    ("version_control", r"\bgit\b"),
    ("explore", r"^\s*(cd\s+\S+\s*(&&|;)\s*)?(ls|cat|head|tail|grep|rg|find|tree|wc|sed\s+-n|pwd|which)\b"),
]

TOOL_CATEGORIES = {
    "Read": "explore", "Grep": "explore", "Glob": "explore", "LS": "explore",
    "Edit": "edit", "Write": "edit", "MultiEdit": "edit", "NotebookEdit": "edit",
    "WebFetch": "web", "WebSearch": "web",
    "Skill": "skills_and_planning", "ToolSearch": "skills_and_planning", "TodoWrite": "skills_and_planning",
    "TaskCreate": "skills_and_planning", "TaskUpdate": "skills_and_planning", "TaskList": "skills_and_planning",
    "TaskGet": "skills_and_planning", "EnterPlanMode": "skills_and_planning", "ExitPlanMode": "skills_and_planning",
    "TaskOutput": "waiting_on_background", "BashOutput": "waiting_on_background", "Monitor": "waiting_on_background",
}
DELEGATION_TOOLS = {"Agent", "Task"}
SCORED_OUTCOMES = ("default_accepted", "alternative_chosen", "corrected")
OUTCOMES = (*SCORED_OUTCOMES, "open_question", "delegated")

Interval = tuple[float, float]


def categorise_tool(name: str, tool_input: dict[str, Any]) -> str:
    if name in DELEGATION_TOOLS:
        return "delegation"
    if name == "Bash":
        command = str(tool_input.get("command", ""))
        return next((c for c, pattern in SHELL_CATEGORIES if re.search(pattern, command, re.M)), "shell_other")
    if name in TOOL_CATEGORIES:
        return TOOL_CATEGORIES[name]
    return "browser" if re.search(r"playwright|browser|chrome", name, re.I) else "other_tools"


def count_words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def union(intervals: Iterable[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(i for i in intervals if i[1] > i[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _covers(intervals: list[Interval], t: float) -> bool:
    return any(s <= t < e for s, e in intervals)


def _waiting_intervals(events: list[dict[str, Any]], end: float) -> list[Interval]:
    """Time when the agent was blocked on the human: from the question until the answer was sent."""
    waiting, opened = [], {}
    for e in events:
        if e["type"] == "interruption":
            opened[e["id"]] = e["t"]
        elif e["type"] == "interruption_answered":
            waiting.append((opened.pop(e["id"]), e["t"]))
    return union([*waiting, *((t, end) for t in opened.values())])


def time_breakdown(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Attributes every second of agent time to exactly one activity, so the parts add up to the total.

    Tools that run in parallel share the time equally. Time with no tool running is the model
    thinking or writing, in the main agent or in a subagent.
    """
    end = next((e["t"] for e in reversed(events) if e["type"] == "run_end"), events[-1]["t"])
    start = next((e["t"] for e in events if e["type"] == "prompt_sent"), end)  # a run can fail before the agent starts
    waiting = _waiting_intervals(events, end)

    tools, opened = [], {}
    for e in events:
        if e["type"] == "tool_start":
            opened[e["id"]] = e
        elif e["type"] == "tool_end" and e["id"] in opened:
            s = opened.pop(e["id"])
            tools.append((s["t"], e["t"], s["category"], s["name"]))
    tools += [(s["t"], end, s["category"], s["name"]) for s in opened.values()]

    edges = sorted({start, end, *(t for w in waiting for t in w), *(t for x in tools for t in x[:2])})
    seconds: dict[str, float] = defaultdict(float)
    for a, b in zip(edges, edges[1:]):
        if a < start or b > end or _covers(waiting, a):
            continue
        active = [c for s, e, c, _ in tools if s <= a and e >= b and c != "delegation"]
        for category in active or ["model"]:
            seconds[category] += (b - a) / (len(active) or 1)

    delegated = union((s, e) for s, e, c, _ in tools if c == "delegation")
    return {
        "wall_seconds": round(end - start, 1),
        "agent_seconds": round(sum(seconds.values()), 1),
        "waiting_seconds_harness": round(sum(e - s for s, e in waiting), 1),
        "by_activity": {k: round(v, 1) for k, v in sorted(seconds.items(), key=lambda x: -x[1])},
        "subagent_seconds": round(sum(e - s for s, e in delegated), 1),
        "subagents": sum(1 for x in tools if x[2] == "delegation"),
        "tool_calls": dict(Counter(x[3] for x in tools).most_common()),
    }


def interaction(events: list[dict[str, Any]], model: dict[str, Any]) -> dict[str, Any]:
    """Interruptions, question accuracy and modelled developer time."""
    interruptions = [e for e in events if e["type"] == "interruption"]
    answered = [e for e in events if e["type"] == "interruption_answered"]
    questions = [q for e in answered for q in e["questions"]]
    outcomes = Counter(q["outcome"] for q in questions if q["outcome"] in OUTCOMES)
    scored = sum(outcomes[o] for o in SCORED_OUTCOMES)

    words_read = sum(e.get("words_read", 0) for e in events)
    words_typed = sum(count_words(q["answer"]) for q in questions if q["outcome"] in ("corrected", "open_question", "instruction", "contradiction"))
    decide = model["decision_seconds"]
    deciding = sum(decide[q["outcome"]] for q in questions)
    reading = words_read / model["reading_wpm"] * 60
    typing = words_typed / model["typing_wpm"] * 60
    return {
        "interruptions": len(interruptions),
        "interruptions_by_kind": dict(Counter(e["kind"] for e in answered)),
        "questions": sum(outcomes.values()),
        "outcomes": {o: outcomes[o] for o in OUTCOMES},
        "question_accuracy": round(outcomes["default_accepted"] / scored, 3) if scored else None,
        "questions_scored_for_accuracy": scored,
        "contradictions": sum(1 for q in questions if q["outcome"] == "contradiction"),
        "unmatched_questions": sum(1 for q in questions if q["outcome"] in OUTCOMES and not q["decision_ids"]),
        "developer_seconds": round(reading + deciding + typing, 1),
        "developer_breakdown": {"reading": round(reading, 1), "deciding": round(deciding, 1), "typing": round(typing, 1)},
        "words_read": words_read,
        "words_typed": words_typed,
    }


def cost(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The Agent SDK reports a running total per session, so the last value of each session counts."""
    sessions: list[dict[str, Any]] = [{}]
    for e in events:
        if e["type"] == "session_start":
            sessions.append({})
        elif e["type"] == "turn_end" and e.get("cost_usd") is not None:
            sessions[-1] = e
    ends = [e for e in sessions if e]
    usage: dict[str, Counter[str]] = defaultdict(Counter)
    for e in ends:
        for name, m in (e.get("model_usage") or {}).items():
            usage[name].update({k: v for k, v in m.items() if isinstance(v, (int, float))})
    keys = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
    return {
        "cost_usd": round(sum(e["cost_usd"] for e in ends), 4) if ends else None,
        "tokens": {k: sum(m.get(k, 0) for m in usage.values()) for k in keys},
        "by_model": {name: round(m.get("costUSD", 0), 4) for name, m in usage.items()},
        "model_turns": sum(e.get("num_turns") or 0 for e in events if e["type"] == "turn_end"),
    }


def observed(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Which models and effort levels actually served the run, as opposed to what was requested."""
    main = Counter(e["model"] for e in events if e["type"] == "model_seen" and not e.get("subagent"))
    sub = Counter(e["model"] for e in events if e["type"] == "model_seen" and e.get("subagent"))
    efforts = Counter(e["level"] for e in events if e["type"] == "effort_seen" and not e.get("subagent"))
    sub_efforts = Counter(e["level"] for e in events if e["type"] == "effort_seen" and e.get("subagent"))
    return {"models": dict(main.most_common()), "subagent_models": dict(sub.most_common()), "efforts": dict(efforts.most_common()), "subagent_efforts": dict(sub_efforts.most_common())}


def compute(events: list[dict[str, Any]], developer_model: dict[str, Any]) -> dict[str, Any]:
    status = next((e["status"] for e in reversed(events) if e["type"] == "run_end"), "aborted")
    return {
        "status": status,
        "time": time_breakdown(events),
        "interaction": interaction(events, developer_model),
        "cost": cost(events),
        "observed": observed(events),
        "tool_approvals": sum(1 for e in events if e["type"] == "permission_gate"),
        "api_retries": sum(1 for e in events if e["type"] == "api_retry"),
        "isolation_violations": sum(1 for e in events if e["type"] == "isolation_violation"),
    }
