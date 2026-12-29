"""Independent blind reviews and Olympic scoring."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, HookMatcher, ResultMessage, query

from .blind import unanswered
from .config import MAX_MESSAGE_BYTES, ROOT, SKILLS, BenchError, Benchmark
from .scoring import olympic

READ_ONLY = ["Read", "Grep", "Glob"]
ATTEMPTS = 2
TASKS = {"run": "Review the submission in this folder.", "candidate": "Compare the solutions in this folder and rate their repeatability."}


def review_schema(scope: str, book: dict[str, Any]) -> dict[str, Any]:
    score = {"type": "object", "additionalProperties": False, "required": ["score", "reason", "evidence"], "properties": {
        "score": {"type": "number", "minimum": 1, "maximum": 10},
        "reason": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}, "description": "file:line, finding id or check id"}}}
    ids = [c["id"] for c in book["criteria"] if c["scope"] == scope]
    verdicts = lambda *options: {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "verdict", "note"], "properties": {
        "id": {"type": "string"}, "verdict": {"enum": list(options)}, "note": {"type": "string"}}}}
    properties: dict[str, Any] = {
        "summary": {"type": "string", "description": "Two or three sentences"},
        "scores": {"type": "object", "additionalProperties": False, "required": ids, "properties": {i: score for i in ids}},
        "origin_guess": {"type": "string", "description": "The skill, tool or model you believe made this, or \"unknown\""},
    }
    if scope == "run":
        properties |= {
            "requirements": verdicts("met", "partial", "missing"),
            "instructions": verdicts("followed", "reported_deviation", "unreported_deviation"),
            "findings": verdicts("confirmed", "false_positive", "not_relevant"),
        }
    else:
        properties |= {"same": {"type": "array", "items": {"type": "string"}}, "different": {"type": "array", "items": {"type": "string"}}}
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def reviewer_prompt(scope: str, book: dict[str, Any]) -> str:
    """The review skill is the single source for how to review. The judge only delivers it."""
    skill = re.sub(r"\A---\n.*?\n---\n", "", (SKILLS / "benchmark-review" / "SKILL.md").read_text(encoding="utf-8"), flags=re.S)
    chosen = {"scale": book["scale"], "criteria": [c for c in book["criteria"] if c["scope"] == scope]}
    return f"{skill.strip()}\n\n# Criteria for this review\n\n```json\n{json.dumps(chosen, indent=2, ensure_ascii=False)}\n```\n"


async def review(bundle: Path, scope: str, number: int, config: dict[str, Any], book: dict[str, Any]) -> dict[str, Any]:
    efforts: Counter[str] = Counter()

    async def guard(data: dict[str, Any], _id: str | None, _context: Any) -> dict[str, Any]:
        if level := (data.get("effort") or {}).get("level"):
            efforts[level] += 1
        path = str(data.get("tool_input", {}).get("path") or data.get("tool_input", {}).get("file_path") or "")
        inside = not path or (bundle / path).resolve().is_relative_to(bundle.resolve())
        if inside and str(ROOT) not in json.dumps(data.get("tool_input", {})) and ".." not in str(data.get("tool_input", {}).get("pattern", "")):
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "Only the files in this folder belong to the review."}}

    options = ClaudeAgentOptions(
        model=config["model"], effort=config["effort"], cwd=str(bundle), system_prompt=reviewer_prompt(scope, book),
        tools=READ_ONLY, allowed_tools=READ_ONLY, setting_sources=[], strict_mcp_config=True, max_buffer_size=MAX_MESSAGE_BYTES, max_budget_usd=config["max_budget_usd"],
        output_format={"type": "json_schema", "schema": review_schema(scope, book)}, hooks={"PreToolUse": [HookMatcher(hooks=[guard])]})
    models: Counter[str] = Counter()
    problem = ""
    for _ in range(ATTEMPTS):
        async for message in query(prompt=TASKS[scope], options=options):
            if isinstance(message, AssistantMessage):
                models[message.model] += 1
            elif isinstance(message, ResultMessage):
                if message.structured_output and not (problem := _invalid(message.structured_output) or unanswered(bundle / "evidence", message.structured_output)):
                    return {"reviewer": number, "requested_model": config["model"], "requested_effort": config["effort"],
                            "observed": {"models": dict(models), "efforts": dict(efforts)}, "cost_usd": message.total_cost_usd,
                            "seconds": round(message.duration_ms / 1000), **message.structured_output}
                problem = problem or str(message.result or message.subtype)
    raise BenchError(f"Reviewer {number} gave no valid review: {problem[:300]}")


def _invalid(result: dict[str, Any]) -> str:
    outside = [k for k, s in result["scores"].items() if not 1 <= s["score"] <= 10]
    return f"scores outside 1 to 10: {outside}" if outside else ""


async def panel(bundle: Path, scope: str, reviewers: list[dict[str, Any]], book: dict[str, Any], kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The reviewers work at the same time, each in its own session, so none can see or anchor on another.

    A review in 'kept' is used again, if it has the model and the effort of a seat on the panel. A seat that belongs to
    another service stays empty until its review has been made elsewhere (packages.py)."""
    seats = _seated(reviewers, kept)

    async def seat(number: int, config: dict[str, Any], known: dict[str, Any] | None) -> dict[str, Any]:
        return {**known, "reviewer": number} if known else await review(bundle, scope, number, config, book)

    try:
        return list(await asyncio.gather(*[seat(n, c, known) for n, c, known in seats if known or not c.get("service")]))
    finally:
        shutil.rmtree(bundle, ignore_errors=True)


def _seated(reviewers: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any], dict[str, Any] | None]]:
    """The number, the settings and, if there is one, the review of every seat on the panel."""
    free, seats = sorted(reviews, key=lambda r: r["reviewer"]), []
    for number, config in enumerate((r for r in reviewers for _ in range(r["count"])), 1):
        found = next((r for r in free if (r["requested_model"], r["requested_effort"]) == (config["model"], config["effort"])), None)
        if found:
            free.remove(found)
        seats.append((number, config, found))
    return seats


def missing_seats(reviewers: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"reviewer": n, **{k: v for k, v in c.items() if k not in ("count", "comment")}} for n, c, known in _seated(reviewers, reviews) if not known]


def reviewers_of(judged: dict[str, Any]) -> list[dict[str, Any]]:
    """Who made a judgement. Older ones know only one kind of reviewer."""
    return judged.get("reviewers") or [judged["reviewer"]]


def reusable(judged: dict[str, Any], reviews: list[dict[str, Any]], benchmark: Benchmark) -> list[dict[str, Any]]:
    """Reviews made with the present criteria and checks. Another panel is no reason to throw them away."""
    return reviews if judged["basis"] == benchmark.review_basis(reviewers_of(judged)) else []


def served_by_others(reviews: list[dict[str, Any]]) -> list[str]:
    """A service can fall back to another model, and then the review is not what was asked for."""
    return [f"Reviewer {r['reviewer']} was asked for {r['requested_model']}, but {', '.join(others)} answered too"
            for r in reviews if (others := [m for m in r["observed"]["models"] if r["requested_model"].removesuffix("-latest") not in m])]


def judgement(reviews: list[dict[str, Any]], scope: str, book: dict[str, Any], facts: dict[str, bool] | None = None) -> dict[str, Any]:
    scores = {}
    for criterion in (c for c in book["criteria"] if c["scope"] == scope):
        result = olympic([r["scores"][criterion["id"]]["score"] for r in reviews])
        for cap in book["caps"]:
            if cap["criterion"] == criterion["id"] and (facts or {}).get(cap["when"]) and result["score"] > cap["maximum"]:
                result |= {"score": float(cap["maximum"]), "capped_by": cap["when"], "score_before_cap": result["score"]}
        result["reasons"] = [r["scores"][criterion["id"]]["reason"] for r in reviews]
        scores[criterion["id"]] = result
    combined = {
        "criteria_version": book["version"],
        "reviewers": [{"model": m, "effort": e, "count": n} for (m, e), n in Counter((r["requested_model"], r["requested_effort"]) for r in reviews).items()],
        "observed": {"models": dict(sum((Counter(r["observed"]["models"]) for r in reviews), Counter())), "efforts": dict(sum((Counter(r["observed"]["efforts"]) for r in reviews), Counter()))},
        "cost_usd": round(sum(r["cost_usd"] or 0 for r in reviews), 4),
        "scores": scores,
        "origin_guesses": [r["origin_guess"] for r in reviews],
    }
    for name in ("requirements", "instructions", "findings"):
        if name in reviews[0]:
            combined[name] = _majority(reviews, name)
    if scope == "candidate":
        combined |= {"same": [s for r in reviews for s in r["same"]], "different": [s for r in reviews for s in r["different"]]}
    return combined


def _majority(reviews: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    votes: dict[str, Counter[str]] = {}
    for r in reviews:
        for v in r[name]:
            votes.setdefault(v["id"], Counter())[v["verdict"]] += 1
    return [{"id": i, "verdict": c.most_common(1)[0][0], "votes": dict(c)} for i, c in sorted(votes.items())]
