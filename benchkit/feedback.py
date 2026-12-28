"""Finds weaknesses in the test case itself, from how the runs went. Facts only. The orchestrator skill adds the judgement."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .config import RESULTS, Benchmark, read_json


def collect(benchmark: Benchmark) -> dict[str, Any]:
    folders = sorted(p.parent for p in (RESULTS / benchmark.id).glob("*/run.json"))
    runs = [(f, read_json(f / "run.json")) for f in folders]
    runs = [(f, r) for f, r in runs if r["benchmark"]["fingerprint"] == benchmark.fingerprint()]
    asked: Counter[str] = Counter()
    unmatched: list[dict[str, str]] = []
    contradictions: list[dict[str, str]] = []
    pauses, limits, violations = [], [], []
    checks: dict[str, list[bool]] = defaultdict(list)
    verdicts: dict[str, Counter[str]] = defaultdict(Counter)
    wide: list[dict[str, Any]] = []
    for folder, run in runs:
        questions = [q for e in _events(folder) if e["type"] == "interruption_answered" for q in e["questions"]]
        asked.update({d for q in questions for d in q["decision_ids"]})
        unmatched += [{"run": run["run_id"], "question": q["text"]} for q in questions if q["outcome"] == "delegated"]
        contradictions += [{"run": run["run_id"], "suggestion": q["text"], "statement": q["rule"]} for q in questions if q["outcome"] == "contradiction"]
        pauses += [run["run_id"] for q in questions if q["outcome"] == "pause"]
        if run["status"] != "completed":
            limits.append({"run": run["run_id"], "status": run["status"], "error": run["error"]})
        if (folder / "metrics.json").exists() and (n := read_json(folder / "metrics.json")["isolation_violations"]):
            violations.append({"run": run["run_id"], "attempts": n})
        if (folder / "acceptance.json").exists():
            for c in read_json(folder / "acceptance.json")["checks"]:
                checks[c["id"]].append(c["passed"])
        if (folder / "judgement.json").exists():
            j = read_json(folder / "judgement.json")
            for r in j["requirements"]:
                verdicts[r["id"]][r["verdict"]] += 1
            wide += [{"run": run["run_id"], "criterion": k, "scores": s["scores"]} for k, s in j["scores"].items() if s["counted_spread"] >= 2]
    n = len(runs)
    bank = benchmark.answers()["decisions"]
    return {
        "benchmark": benchmark.id, "version": benchmark.version, "runs": n,
        "answer_bank_gaps": unmatched,
        "contradictions": contradictions,
        "asked_in_most_runs": {d: c for d, c in asked.most_common() if n > 1 and c / n > 0.5},
        "deliberate_gaps_never_asked": [d["id"] for d in bank if d.get("deliberate_gap") and not asked[d["id"]]],
        "checks_that_always_fail": [c for c, r in checks.items() if len(r) > 1 and not any(r)],
        "checks_that_always_pass": [c for c, r in checks.items() if len(r) > 1 and all(r)],
        "requirements_never_met": [i for i, c in verdicts.items() if n > 1 and not c["met"]],
        "reviewers_disagree": wide,
        "pauses": dict(Counter(pauses)), "stopped_runs": limits, "isolation_violations": violations,
    }


def _events(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()]
