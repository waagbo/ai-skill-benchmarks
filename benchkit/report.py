"""Collects the results of a benchmark into datasets and fills the report page with them."""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import RESULTS, SKILLS, BenchError, Benchmark, criteria, identified, model_name, read_json, scoring_config, served_model, write_json
from .judge import reviewers_of
from .scoring import leaderboard, measured_scores, overall

EFFORT = {"xhigh": "Extra"}  # the name that people see in the app

ASSETS = SKILLS / "benchmark-report" / "assets"
EXPECTED_RUNS = 3
MEASURED = {"agent_time": "Agent time", "developer_time": "Developer time", "interruptions": "Interruptions", "question_accuracy": "Question accuracy", "cost": "Cost"}
# Every table of the report, with the title and the description that readers of the data artifact see.
DATASETS = {
    "leaderboard": ("Leaderboard", "Total, quality, efficiency and score per criterion for every combination of skill, model and effort."),
    "measured": ("Time, questions and cost", "Averages per run, measured by the harness."),
    "activity": ("Agent time by activity", "Average minutes per run and activity, from the event log."),
    "reviews": ("Individual reviews", "Every score from every blind reviewer, and whether it counted."),
    "requirements": ("Unmet requirements", "Requirements that most reviewers judged partial or missing."),
    "deviations": ("Deviations from instructions", "Explicit instructions that most reviewers judged not followed."),
    "similarity": ("Similarity between runs", "Measured overlap between repeated runs, in percent."),
    "runs": ("Runs", "Every run with its total, acceptance checks, and the model and effort that served it."),
    "excluded": ("Runs left out", "Runs that are not comparable, with the reason."),
}
# Eight groups at most, in a fixed order, so that a colour always means the same activity.
ACTIVITY_GROUPS = {
    "model": "Thinking and writing", "edit": "Editing files", "build": "Building", "test": "Testing", "run_app": "Running the app", "browser": "Running the app",
    "explore": "Reading code", "install": "Packages and database", "database": "Packages and database",
}


def group_dir(benchmark_id: str, key: str) -> Path:
    return RESULTS / benchmark_id / "candidates" / re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")


def load_runs(benchmark: Benchmark) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The comparable runs, and the others with the reason why they are left out."""
    curves = benchmark.manifest["curves"]
    runs, excluded = [], []
    for file in sorted((RESULTS / benchmark.id).glob("*/run.json")):
        folder, run = file.parent, read_json(file)
        run["candidate"] = identified(run["candidate"])
        reason = None
        if run["benchmark"]["fingerprint"] != benchmark.fingerprint():
            reason = f"Made with another version of the test case ({run['benchmark']['version']})"
        elif run["status"] == "error":
            reason = f"The run failed: {run['error']}"
        elif not (folder / "judgement.json").exists():
            reason = "Not reviewed yet"
        else:
            judged = read_json(folder / "judgement.json")
            if judged.get("basis") != benchmark.review_basis():
                reason = "Reviewed with other criteria, checks or reviewer settings, or not by every reviewer yet"
        if reason:
            excluded.append({"run_id": run["run_id"], "candidate": run["candidate"]["key"], "reason": reason})
            continue
        metrics = read_json(folder / "metrics.json")
        scores: dict[str, float | None] = {k: s["score"] for k, s in judged["scores"].items()}
        scores |= measured_scores(metrics, curves)
        i = metrics["interaction"]
        runs.append({
            **run, "folder": folder, "metrics": metrics, "judgement": judged, "scores": scores,
            "raw": {"agent_minutes": metrics["time"]["agent_seconds"] / 60, "developer_minutes": i["developer_seconds"] / 60, "interruptions": i["interruptions"], "questions": i["questions"], "contradictions": i.get("contradictions", 0),
                    "question_accuracy": None if i["question_accuracy"] is None else i["question_accuracy"] * 100, "cost_usd": metrics["cost"]["cost_usd"]},
        })
    return runs, excluded


def datasets(benchmark: Benchmark) -> dict[str, list[dict[str, Any]]]:
    runs, excluded = load_runs(benchmark)
    if not runs:
        raise BenchError("No reviewed runs to report. " + "; ".join(f"{e['run_id']}: {e['reason']}" for e in excluded))
    repeat = {r["key"]: r for f in (RESULTS / benchmark.id / "candidates").glob("*/repeatability.json") if _covers(r := read_json(f), runs, benchmark.review_basis())}
    board = leaderboard(runs, {k: r["scores"]["repeatability"] for k, r in repeat.items()}, scoring_config()["weights"], EXPECTED_RUNS)
    by_config = {(b["candidate"]["skill"], b["candidate"]["model"], b["candidate"]["requested_effort"]): b for b in board}

    rows: dict[str, list[dict[str, Any]]] = {n: [] for n in DATASETS}
    rows["excluded"] = excluded
    for b in board:
        c = b["candidate"]
        members = [r for r in runs if r["candidate"]["key"] == b["key"]]
        base = by_config.get(("baseline", c["model"], c["requested_effort"]))
        identity = {"key": b["key"], "skill": c["skill_name"], "model": c["model"], "effort": c["requested_effort"] or "default"}
        rows["leaderboard"].append({**identity, "rank": b["rank"], "overall": b["overall"], **parts(b["scores"]), "lowest_run": min(b["run_totals"].values()), "highest_run": max(b["run_totals"].values()), "runs": b["runs"],
                                    "status": "Provisional" if b["provisional"] else "Complete",
                                    "lift": round(b["overall"] - base["overall"], 1) if base and base is not b else None, **{n: b["scores"].get(n) for n in scoring_config()["weights"]}})
        rows["measured"].append({**identity, **{k: None if v is None else round(v, 2) for k, v in b["raw"].items()}})
        minutes: Counter[str] = Counter()
        for r in members:
            for activity, seconds in r["metrics"]["time"]["by_activity"].items():
                minutes[ACTIVITY_GROUPS.get(activity, "Other")] += seconds / 60 / len(members)
        rows["activity"] += [{**identity, "activity": a, "minutes": round(minutes[a], 2)} for a in dict.fromkeys([*ACTIVITY_GROUPS.values(), "Other"]) if minutes[a]]
        if b["key"] in repeat:
            rows["similarity"] += [{**identity, "aspect": a.replace("_", " "), "similarity": round(v * 100)} for a, v in repeat[b["key"]]["similarity"]["aspects"].items() if v is not None]
        for r in members:
            acceptance = read_json(r["folder"] / "acceptance.json")
            observed = r["candidate"]["observed"]
            rows["runs"].append({**identity, "run_id": r["run_id"], "overall": b["run_totals"][r["run_id"]], "ended": r["status"].replace("_", " "), "checks_passed": acceptance["passed"], "checks": acceptance["total"],
                                 "served_model": ", ".join(map(model_name, observed["models"])), "served_effort": ", ".join(observed["efforts"]) or "not reported", "reviewer": _reviewer(r["judgement"])})
            for name, s in r["judgement"]["scores"].items():
                dropped, by = Counter(s["dropped"]), [f"{_name(g, r['judgement'])} {EFFORT.get(g['effort'], g['effort'].title())}" for g in reviewers_of(r["judgement"]) for _ in range(g["count"])]
                for n, value in enumerate(s["scores"], 1):
                    counted = dropped[value] == 0
                    dropped[value] -= not counted
                    rows["reviews"].append({**identity, "run_id": r["run_id"], "criterion": name, "reviewer": n, "reviewed_by": by[n - 1], "score": value, "counted": "yes" if counted else "no"})
            texts = {i["id"]: i["text"] for i in read_json(r["folder"] / "instructions.json")}
            rows["deviations"] += [{**identity, "run_id": r["run_id"], "instruction": texts.get(i["id"], i["id"]), "verdict": "Not reported by the agent" if i["verdict"] == "unreported_deviation" else "Reported by the agent",
                                    "votes": f"{i['votes'][i['verdict']]} of {sum(i['votes'].values())}"} for i in r["judgement"]["instructions"] if i["verdict"] != "followed"]
            wanted = {q["id"]: q["text"] for q in benchmark.requirements()}
            rows["requirements"] += [{**identity, "run_id": r["run_id"], "requirement": wanted[q["id"]], "verdict": q["verdict"]} for q in r["judgement"]["requirements"] if q["id"] in wanted and q["verdict"] != "met"]
    return rows


def parts(scores: dict[str, float | None]) -> dict[str, float | None]:
    """How good the result is and what it took, each out of 100. A skill can be strong in one and weak in the other. Repeatability is in neither."""
    part = lambda names: overall({n: scores.get(n) for n in names}, scoring_config()["weights"])
    return {"quality": part([n for n in scores if n not in MEASURED and n != "repeatability"]), "efficiency": part(MEASURED)}


def _reviewer(judged: dict[str, Any]) -> str:
    *others, last = [f"{g['count']} × {_name(g, judged)} at {g['effort']} effort" for g in reviewers_of(judged)]
    return f"{', '.join(others)} and {last}" if others else last


def _name(group: dict[str, Any], judged: dict[str, Any]) -> str:
    return served_model(group["model"], judged["observed"]["models"])


def _covers(repeatability: dict[str, Any], runs: list[dict[str, Any]], basis: str) -> bool:
    """A repeatability score is valid only for exactly the runs that it compared."""
    return repeatability.get("basis") == basis and set(repeatability["run_ids"]) == {r["run_id"] for r in runs if r["candidate"]["key"] == repeatability["key"]}


def draft_summary(rows: dict[str, list[dict[str, Any]]]) -> str:
    """Used until someone writes a summary. States only what follows directly from the numbers."""
    board = rows["leaderboard"]
    first = board[0]
    name = lambda r: f"{r['skill']} with {r['model']} at {r['effort']} effort"
    parts = [f"**{name(first)} {'leads with' if len(board) > 1 else 'scored'} {first['overall']} of 100.**"]
    if len(board) > 1:
        gap = round(first["overall"] - board[1]["overall"], 1)
        overlap = board[1]["highest_run"] >= first["lowest_run"]
        parts.append(f"{name(board[1])} follows {gap} points behind." + (" Their individual runs overlap, so the order of these two is not settled." if overlap else ""))
    if any(r["status"] == "Provisional" for r in board):
        parts.append(f"Rows marked provisional have fewer than {EXPECTED_RUNS} runs or no repeatability score.")
    if len(reviewers := {r["reviewer"] for r in rows["runs"]}) > 1:
        parts.append(f"The runs had different reviewers ({', '.join(sorted(reviewers))}), so their scores are not fully comparable.")
    if n := sum(d["verdict"].startswith("Not") for d in rows["deviations"]):
        parts.append(f"Reviewers found {n} deviation{'s' if n > 1 else ''} from explicit instructions that the agent did not report.")
    return "\n\n".join(parts)


def markdown(text: str) -> str:
    """The few constructs a summary needs: paragraphs, bullet lists, bold and code."""
    blocks = []
    for block in re.split(r"\n\s*\n", text.strip()):
        inline = lambda s: re.sub(r"`([^`]+)`", r"<code>\1</code>", re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(s.strip(), quote=False)))
        lines = block.splitlines()
        if all(re.match(r"\s*[-*] ", line) for line in lines):
            blocks.append("<ul>" + "".join(f"<li>{inline(re.sub(r'^\s*[-*] ', '', line))}</li>" for line in lines) + "</ul>")
        else:
            blocks.append(f"<p>{inline(' '.join(lines))}</p>")
    return "\n".join(blocks)


def build(benchmark: Benchmark, summary: Path | None = None, sample: bool = False) -> tuple[Path, Path]:
    rows = datasets(benchmark)
    return write_report(benchmark, rows, summary.read_text(encoding="utf-8") if summary else draft_summary(rows), RESULTS / benchmark.id / "report", sample)


def write_report(benchmark: Benchmark, rows: dict[str, list[dict[str, Any]]], summary: str, out: Path, sample: bool = False) -> tuple[Path, Path]:
    weights = scoring_config()["weights"]
    names = {c["id"]: c["name"] for c in criteria(benchmark)["criteria"]} | MEASURED
    curves = benchmark.manifest["curves"]
    values = {
        "TITLE": f"{benchmark.manifest['name']}: skill benchmark",
        "BENCHMARK": html.escape(f"{benchmark.manifest['summary']} Test case version {benchmark.version}."),
        "SAMPLE": '<p class="sb-sample">Sample data. The skills and all numbers on this page are invented to show the layout.</p>' if sample else "",
        "SUMMARY": markdown(summary),
        "REVIEWER": " or ".join(sorted({r["reviewer"] for r in rows["runs"]})),
        "WEIGHTS": "".join(f"<li>{names[k]} {v:g}%</li>" for k, v in weights.items() if k in names),
        "CURVES": "".join(f"<li>{names[k]}: 10 at {curves[k]['target']:g} {u} or less, 1 at {curves[k]['ceiling']:g} {u} or more</li>" for k, u in {"agent_time": "minutes", "developer_time": "minutes", "interruptions": "interruptions", "cost": "US dollars"}.items()),
        "DATE": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
    page = _fill((ASSETS / "page.html").read_text(encoding="utf-8"), values)
    for name, data in rows.items():
        write_json(out / "data" / f"{name}.json", {"rows": data, "meta": [{"label": "Made by", "value": "bench report"}, {"label": "Input", "value": f"results/{benchmark.id}"}]})
    # The documents of the data artifact. Only the address of each uploaded file and the time are still open.
    label = "Sample: " if sample else ""
    write_json(out / "artifact.json", {
        "title": values["TITLE"],
        "datasets": {n: {"title": label + title, "description": text, "source": {"kind": "file", "url": "", "name": f"{n}.json", "format": "json"}, "fixed": True} for n, (title, text) in DATASETS.items()},
    })
    write_json(out / "page.json", {"text": page})
    embedded = json.dumps(rows, ensure_ascii=False).replace("<", "\\u003c")
    (out / "report.html").write_text(_fill((ASSETS / "standalone.html").read_text(encoding="utf-8"), {"TITLE": values["TITLE"], "PAGE": page, "DATA": embedded}), encoding="utf-8")
    return out / "data", out / "report.html"


def fill_documents(folder: Path, urls: list[str]) -> list[tuple[str, Path]]:
    """Writes one file per document of the data artifact. Returns the path in the artifact and the file."""
    artifact = read_json(folder / "artifact.json")
    if len(urls) != len(DATASETS) or not all(u.startswith("/_blob/") for u in urls):
        raise BenchError(f"Expected {len(DATASETS)} addresses that start with /_blob/")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    documents = {"dash/meta": {"title": artifact["title"]}}
    for (name, document), url in zip(artifact["datasets"].items(), urls):
        documents[f"datasets/{name}"] = {**document, "source": {**document["source"], "url": url}, "updated": {"at": now, "by": "Claude"}}
    documents["files/index.html"] = read_json(folder / "page.json")
    written = []
    for path, document in documents.items():
        file = folder / "documents" / f"{path.replace('/', '-').removesuffix('.html')}.json"
        write_json(file, document)
        written.append((path, file))
    return written


def _fill(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], template)
