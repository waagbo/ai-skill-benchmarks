"""Olympic aggregation of reviews, metric curves, overall score and leaderboard. Pure functions."""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean
from typing import Any


def olympic(scores: list[float]) -> dict[str, Any]:
    """Drops one highest and one lowest score and averages the rest."""
    if len(scores) < 3:
        raise ValueError("Olympic scoring needs at least three scores")
    ordered = sorted(scores)
    counted = ordered[1:-1]
    return {
        "score": round(mean(counted), 2),
        "scores": scores,
        "dropped": [ordered[0], ordered[-1]],
        "spread": round(ordered[-1] - ordered[0], 2),
        "counted_spread": round(counted[-1] - counted[0], 2),
    }


def curve(value: float, target: float, ceiling: float) -> float:
    """10 at or below the target, 1 at or above the ceiling, logarithmic in between.

    Logarithmic because halving 40 minutes matters as much as halving 20. The end points are fixed per
    benchmark, so a score does not change when another candidate is added.
    """
    if not 0 < target < ceiling:
        raise ValueError("Need 0 < target < ceiling")
    if value <= target:
        return 10.0
    return round(max(1.0, 1 + 9 * math.log(ceiling / value) / math.log(ceiling / target)), 2)


def measured_scores(metrics: dict[str, Any], curves: dict[str, dict[str, float]]) -> dict[str, float | None]:
    raw = {
        "agent_time": metrics["time"]["agent_seconds"] / 60,
        "developer_time": metrics["interaction"]["developer_seconds"] / 60,
        "interruptions": metrics["interaction"]["interruptions"],
        "cost": metrics["cost"]["cost_usd"],
    }
    scores: dict[str, float | None] = {
        k: None if v is None else curve(v, curves[k]["target"], curves[k]["ceiling"]) for k, v in raw.items()
    }
    accuracy = metrics["interaction"]["question_accuracy"]
    scores["question_accuracy"] = None if accuracy is None else round(1 + 9 * accuracy, 2)
    return scores


def overall(scores: dict[str, float | None], weights: dict[str, float]) -> float | None:
    """Weighted mean, times ten. A metric without a value gives its weight to the others."""
    known = {k: s for k, s in scores.items() if s is not None and k in weights}
    total = sum(weights[k] for k in known)
    return round(sum(known[k] * weights[k] for k in known) / total * 10, 1) if total else None


def leaderboard(runs: list[dict[str, Any]], repeatability: dict[str, dict[str, Any]], weights: dict[str, float], expected_runs: int) -> list[dict[str, Any]]:
    """One row per candidate (skill x model x effort): the mean of its runs, plus its repeatability score."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in runs:
        groups[run["candidate"]["key"]].append(run)
    rows = []
    for key, members in groups.items():
        names = dict.fromkeys(n for m in members for n in m["scores"])
        scores = {n: _mean([m["scores"].get(n) for m in members]) for n in names}
        scores["repeatability"] = repeatability.get(key, {}).get("score")
        # The candidate's repeatability score counts in each of its runs. Otherwise the total could lie outside their range.
        totals = {m["run_id"]: overall(m["scores"] | {"repeatability": scores["repeatability"]}, weights) for m in members}
        rows.append({
            "key": key,
            "candidate": members[0]["candidate"],
            "runs": len(members),
            "run_ids": [m["run_id"] for m in members],
            "provisional": len(members) < expected_runs or scores["repeatability"] is None,
            "scores": scores,
            "overall": round(mean(totals.values()), 1),
            "run_totals": totals,
            "raw": {n: _mean([m["raw"].get(n) for m in members]) for n in members[0]["raw"]},
        })
    rows.sort(key=lambda r: (-r["overall"], r["key"]))
    for i, row in enumerate(rows):
        row["rank"] = i + 1
    return rows


def _mean(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return round(mean(known), 2) if known else None
